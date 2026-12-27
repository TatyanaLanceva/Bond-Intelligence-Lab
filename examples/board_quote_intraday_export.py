"""Build and verify immutable local intraday packages from verified board cycles.

This module never fetches market data and never uploads to cloud storage.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import re
import stat
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO, StringIO, TextIOWrapper
from pathlib import Path
from tempfile import TemporaryDirectory

from bond_intelligence.infrastructure.market_data.iss_parser import parse_iss_response
from examples.board_quote_audit import verify_board_report
from examples.board_quote_cycle import _slot
from examples.board_quote_pilot import BOARDS, _index, _outside_git, _private_root
from examples.board_quote_storage_audit import load_verified_cycle
from examples.bond_data_collector import _read_report_bytes

FORMAT_VERSION_V1 = "iss-board-intraday-export-v1"
FORMAT_VERSION_V2 = "iss-board-intraday-export-v2"
FORMAT_VERSION = "iss-board-intraday-export-v3"
_MANIFEST = "manifest.json"
_OBSERVATIONS_V1 = "observations.csv"
_OBSERVATIONS = "observations.csv.gz"
_MEMBERS_BY_VERSION = {
    FORMAT_VERSION_V1: (_OBSERVATIONS_V1, _MANIFEST),
    FORMAT_VERSION_V2: (_OBSERVATIONS, _MANIFEST),
    FORMAT_VERSION: (_OBSERVATIONS, _MANIFEST),
}
_MAX_OBSERVATIONS_BYTES = 16 * 1024 * 1024
_MAX_MANIFEST_BYTES = 256 * 1024
_READ_CHUNK_BYTES = 64 * 1024
_LOCK_WAIT_SECONDS = 5.0
_BUNDLE = re.compile(r"intraday-(\d{8}T\d{4}Z)-([a-f0-9]{64})")
_SLOT = re.compile(r"\d{8}T\d{4}Z")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_STATES = {"MISSING", "NULL", "VALUE"}

_RAW_FIELDS_V2 = (
    ("security", "ISIN", "isin"),
    ("security", "LOTSIZE", "lot_size"),
    ("security", "FACEVALUE", "face_value"),
    ("security", "FACEVALUEONSETTLEDATE", "settlement_face_value"),
    ("security", "SETTLEDATE", "settlement_date"),
    ("security", "MATDATE", "maturity_date"),
    ("security", "ACCRUEDINT", "accrued_interest"),
    ("security", "ACCINT", "accint"),
    ("security", "FACEUNIT", "face_currency"),
    ("security", "CURRENCYID", "settlement_currency"),
    ("security", "COUPONVALUE", "coupon_value"),
    ("security", "COUPONPERIOD", "coupon_period"),
    ("security", "COUPONPERCENT", "coupon_percent"),
    ("security", "NEXTCOUPON", "next_coupon"),
    ("security", "NEXTCOUPONDATE", "next_coupon_date"),
    ("security", "OFFERDATE", "offer_date"),
    ("security", "BUYBACKDATE", "buyback_date"),
    ("market", "BID", "bid"),
    ("market", "OFFER", "offer"),
    ("market", "LAST", "last"),
    ("market", "MARKETPRICE", "market_price"),
    ("market", "PREVPRICE", "previous_price"),
    ("market", "YIELD", "market_yield"),
    ("market", "DURATION", "market_duration"),
    ("market", "TIME", "market_time"),
    ("market", "UPDATETIME", "update_time"),
    ("market", "SYSTIME", "system_time"),
    ("market", "TRADEDATE", "trade_date"),
    ("market", "TRADINGSTATUS", "trading_status"),
    ("market", "VOLTODAY", "volume_today"),
    ("market", "VALTODAY", "value_today"),
    ("market", "NUMTRADES", "number_of_trades"),
    ("yield", "YIELD", "yield"),
    ("yield", "EFFECTIVEYIELD", "effective_yield"),
    ("yield", "DURATION", "yield_duration"),
    ("yield", "SYSTIME", "yield_system_time"),
)
_RAW_FIELDS = _RAW_FIELDS_V2 + (
    ("market", "LOW", "low"),
    ("market", "HIGH", "high"),
    ("market", "TRADINGSESSION", "trading_session"),
    ("security", "PREVDATE", "previous_date"),
)
_RAW_FIELDS_V1 = (
    ("security", "ISIN", "isin"),
    ("security", "FACEVALUE", "face_value"),
    ("security", "FACEVALUEONSETTLEDATE", "settlement_face_value"),
    ("security", "ACCRUEDINT", "accrued_interest"),
    ("security", "ACCINT", "accint"),
    ("security", "FACEUNIT", "face_currency"),
    ("security", "CURRENCYID", "settlement_currency"),
    ("market", "BID", "bid"),
    ("market", "OFFER", "offer"),
    ("market", "LAST", "last"),
    ("market", "MARKETPRICE", "market_price"),
    ("market", "PREVPRICE", "previous_price"),
    ("market", "YIELD", "market_yield"),
    ("market", "DURATION", "market_duration"),
    ("market", "TIME", "market_time"),
    ("market", "UPDATETIME", "update_time"),
    ("market", "SYSTIME", "system_time"),
    ("market", "TRADEDATE", "trade_date"),
    ("market", "TRADINGSTATUS", "trading_status"),
    ("yield", "YIELD", "yield"),
    ("yield", "EFFECTIVEYIELD", "effective_yield"),
    ("yield", "DURATION", "yield_duration"),
    ("yield", "SYSTIME", "yield_system_time"),
)


def _columns(raw_fields: tuple[tuple[str, str, str], ...]) -> tuple[str, ...]:
    return (
        "cycle_slot_utc",
        "cycle_started_at",
        "cycle_finished_at",
        "source",
        "source_snapshot_id",
        "source_raw_sha256",
        "source_retrieved_at",
        "secid",
        "boardid",
        *tuple(
            column
            for _, _, name in raw_fields
            for column in (f"{name}_state", f"{name}_value")
        ),
        "stage_diagnostics_json",
        "rub_cost_inputs_present",
        "coverage",
        "quote_freshness",
        "executable_price",
    )


_COLUMNS_V1 = _columns(_RAW_FIELDS_V1)
_COLUMNS_V2 = _columns(_RAW_FIELDS_V2)
_COLUMNS = _columns(_RAW_FIELDS)
_SCHEMAS = {
    FORMAT_VERSION_V1: (_COLUMNS_V1, _RAW_FIELDS_V1),
    FORMAT_VERSION_V2: (_COLUMNS_V2, _RAW_FIELDS_V2),
    FORMAT_VERSION: (_COLUMNS, _RAW_FIELDS),
}
_SUMMARY_FIELDS = (
    "low",
    "high",
    "trade_date",
    "previous_date",
    "trading_session",
    "number_of_trades",
)


def _is_link(path: Path) -> bool:
    """Detect symbolic links and Windows junctions without following them."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(
        attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _has_link_component(path: Path) -> bool:
    """Reject a link/junction at any existing component of an absolute path."""
    path = Path(path).absolute()
    current = path
    while True:
        if _is_link(current):
            return True
        if current == current.parent:
            return False
        current = current.parent


def _safe_directory(path: Path) -> Path:
    """Require an existing non-reparse directory and return its real path."""
    path = Path(path)
    if _has_link_component(path):
        raise ValueError("intraday directory must not be a link")
    try:
        info = os.stat(path)
    except FileNotFoundError as exc:
        raise ValueError("intraday directory is missing") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("expected an intraday package directory")
    return path.resolve(strict=True)


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("expected an ISO timestamp")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("expected a timezone-aware timestamp")
    return stamp


def _utc_timestamp(value: object) -> datetime:
    stamp = _timestamp(value)
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("expected a UTC timestamp")
    return stamp


def _utc_text(value: object) -> str:
    return _timestamp(value).astimezone(timezone.utc).isoformat()


def _json_object(raw: bytes) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate manifest field")
            result[key] = value
        return result

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("invalid intraday manifest") from exc
    if not isinstance(value, dict):
        raise ValueError("expected an intraday manifest object")
    return value


def _field_value(block: dict | None, key: str) -> tuple[str, str]:
    if block is None:
        return "MISSING", ""
    if not isinstance(block, dict):
        raise ValueError("invalid source block")
    if key not in block:
        return "MISSING", ""
    value = block[key]
    if value is None:
        return "NULL", ""
    if isinstance(value, (dict, list, tuple, bool)):
        raise ValueError("unsupported raw field type")
    return "VALUE", str(value)


def _source_report(report: dict, payload: bytes) -> dict:
    """Recover fields omitted by older board projections, keyed by board and SECID."""
    board = report["boardid"]
    # Replay the verified bytes, never rewrite the archived report or its stage.
    # Keep only fields in the export contract. Never fill gaps from another row.
    rows = {row["secid"]: dict(row) for row in report["rows"]}
    for block, group in (("marketdata", "market"), ("securities", "security")):
        source = _index(parse_iss_response(payload, block=block).table, board)
        if source.keys() != rows.keys() or len(rows) != len(report["rows"]):
            raise ValueError("board report keys differ from verified snapshot")
        allowed = {key for kind, key, _ in _RAW_FIELDS if kind == group}
        for secid, raw in source.items():
            rows[secid][block] = {k: raw[k] for k in allowed if k in raw}
    return {**report, "rows": list(rows.values())}


def _report_inputs(root: Path, journal: dict) -> dict[str, tuple[dict, bytes]]:
    """Reopen each report and exact Bronze payload after cycle-level verification."""
    result = {}
    for board in BOARDS:
        entry = journal["boards"][board]
        report, snapshot = verify_board_report(
            root,
            _read_report_bytes(root / "reports", entry["report"]),
            board,
        )
        if report["snapshot_id"] != entry["snapshot_id"]:
            raise ValueError("cycle report snapshot mismatch")
        result[board] = _source_report(report, snapshot.payload), snapshot.payload
    return result


def _rows(verified, reports: dict[str, tuple[dict, bytes]]) -> list[dict[str, str]]:
    journal = verified.journal
    stage_rows = verified.stage.get("rows")
    if not isinstance(stage_rows, list) or not stage_rows:
        raise ValueError("verified cycle has no staged observations")
    if set(reports) != set(BOARDS):
        raise ValueError("expected both verified board reports")
    by_key = {}
    report_metadata = {}
    for board, (report, payload) in reports.items():
        if report.get("boardid") != board or not report.get("rows"):
            raise ValueError("unexpected verified report input")
        report_metadata[board] = {
            "snapshot_id": report["snapshot_id"],
            "retrieved_at": _utc_text(report["retrieved_at"]),
            "raw_sha256": sha256(payload).hexdigest(),
        }
        for source_row in report.get("rows", []):
            key = source_row.get("boardid"), source_row.get("secid")
            if key in by_key or key[0] != board:
                raise ValueError("duplicate or invalid verified report row")
            by_key[key] = source_row
    result = []
    for stage in stage_rows:
        board = stage.get("boardid")
        secid = stage.get("secid")
        if board not in BOARDS or not isinstance(secid, str) or not secid:
            raise ValueError("invalid staged observation key")
        source = by_key.pop((board, secid), None)
        source_snapshot_id = report_metadata[board]["snapshot_id"]
        if source is None or stage.get("source_snapshot_id") != source_snapshot_id:
            raise ValueError("stage row does not match verified report")
        row = {
            "cycle_slot_utc": journal["slot_utc"],
            "cycle_started_at": _utc_text(journal["started_at"]),
            "cycle_finished_at": _utc_text(journal["finished_at"]),
            "source": "moex_iss",
            "source_snapshot_id": source_snapshot_id,
            "source_raw_sha256": report_metadata[board]["raw_sha256"],
            "source_retrieved_at": report_metadata[board]["retrieved_at"],
            "secid": secid,
            "boardid": board,
            "stage_diagnostics_json": json.dumps(
                stage.get("diagnostics"), ensure_ascii=False, separators=(",", ":")
            ),
            "rub_cost_inputs_present": str(
                stage.get("rub_cost_inputs_present")
            ).lower(),
            "coverage": "UNKNOWN",
            "quote_freshness": "UNKNOWN",
            "executable_price": "false",
        }
        blocks = {
            "security": source.get("securities"),
            "market": source.get("marketdata"),
            "yield": source.get("marketdata_yields"),
        }
        for block, key, name in _RAW_FIELDS:
            state, value = _field_value(blocks[block], key)
            row[f"{name}_state"] = state
            row[f"{name}_value"] = value
        result.append(row)
    if by_key:
        raise ValueError("staging/report observation coverage differs")
    return sorted(result, key=lambda row: (row["boardid"], row["secid"]))


def _csv_bytes(rows: list[dict[str, str]]) -> bytes:
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def _gzip_bytes(payload: bytes) -> bytes:
    """Compress reproducibly: empty name, Unix-independent time and fixed level."""
    stream = BytesIO()
    with gzip.GzipFile(
        filename="", mode="wb", fileobj=stream, compresslevel=9, mtime=0
    ) as compressed:
        compressed.write(payload)
    return stream.getvalue()


def build_intraday_bundle(
    verified, reports: dict[str, tuple[dict, bytes]]
) -> dict[str, bytes]:
    """Build v3 from a verified cycle and its Bronze-enriched _report_inputs."""
    journal = verified.journal
    if journal.get("status") != "OBSERVED_PAIR":
        raise ValueError("expected an observed pair")
    slot = journal.get("slot_utc")
    if not isinstance(slot, str) or _SLOT.fullmatch(slot) is None:
        raise ValueError("invalid cycle slot")
    if (
        journal.get("coverage") != "UNKNOWN"
        or journal.get("executable_price") is not False
    ):
        raise ValueError("unexpected cycle semantic flags")
    started = _timestamp(journal.get("started_at"))
    finished = _timestamp(journal.get("finished_at"))
    if finished < started or _slot(started) != slot:
        raise ValueError("invalid cycle chronology")
    rows = _rows(verified, reports)
    observations = _csv_bytes(rows)
    if len(observations) > _MAX_OBSERVATIONS_BYTES:
        raise ValueError("observations exceed export limit")
    compressed = _gzip_bytes(observations)
    if len(compressed) > _MAX_OBSERVATIONS_BYTES:
        raise ValueError("compressed observations exceed export limit")
    sources = [
        {
            "boardid": board,
            "snapshot_id": reports[board][0]["snapshot_id"],
            "raw_response_sha256": sha256(reports[board][1]).hexdigest(),
            "raw_response_bytes": len(reports[board][1]),
            "retrieved_at": _utc_text(reports[board][0]["retrieved_at"]),
        }
        for board in BOARDS
    ]
    manifest = {
        "format_version": FORMAT_VERSION,
        "status": "complete",
        "cycle_slot_utc": slot,
        "cycle_started_at": started.astimezone(timezone.utc).isoformat(),
        "cycle_finished_at": finished.astimezone(timezone.utc).isoformat(),
        "coverage": "UNKNOWN",
        "quote_freshness": "UNKNOWN",
        "executable_price": False,
        "observation_count": len(rows),
        "columns": list(_COLUMNS),
        "sources": sources,
        "files": {
            _OBSERVATIONS: {
                "sha256": sha256(compressed).hexdigest(),
                "bytes": len(compressed),
                "uncompressed_sha256": sha256(observations).hexdigest(),
                "uncompressed_bytes": len(observations),
                "rows": len(rows),
            }
        },
    }
    manifest_raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode(
        "utf-8"
    )
    return {_OBSERVATIONS: compressed, _MANIFEST: manifest_raw}


def _manifest_contract(manifest: dict) -> tuple[str, tuple[str, ...], tuple, str]:
    version = manifest.get("format_version")
    if not isinstance(version, str) or version not in _SCHEMAS:
        raise ValueError("unsupported intraday format version")
    observation_name = _MEMBERS_BY_VERSION[version][0]
    columns, raw_fields = _SCHEMAS[version]
    expected_keys = {
        "format_version",
        "status",
        "cycle_slot_utc",
        "cycle_started_at",
        "cycle_finished_at",
        "coverage",
        "quote_freshness",
        "executable_price",
        "observation_count",
        "columns",
        "sources",
        "files",
    }
    slot = manifest.get("cycle_slot_utc")
    if (
        set(manifest) != expected_keys
        or manifest.get("status") != "complete"
        or not isinstance(slot, str)
        or _SLOT.fullmatch(slot) is None
        or manifest.get("coverage") != "UNKNOWN"
        or manifest.get("quote_freshness") != "UNKNOWN"
        or manifest.get("executable_price") is not False
        or manifest.get("columns") != list(columns)
        or type(manifest.get("observation_count")) is not int
        or manifest["observation_count"] <= 0
        or not isinstance(manifest.get("files"), dict)
        or set(manifest["files"]) != {observation_name}
    ):
        raise ValueError("invalid intraday manifest contract")
    started = _utc_timestamp(manifest.get("cycle_started_at"))
    finished = _utc_timestamp(manifest.get("cycle_finished_at"))
    if finished < started or _slot(started) != slot:
        raise ValueError("invalid intraday manifest chronology")
    return observation_name, columns, raw_fields, slot


def _validate_sources(manifest: dict, started: datetime, finished: datetime) -> dict:
    sources = manifest["sources"]
    if not isinstance(sources, list) or len(sources) != len(BOARDS):
        raise ValueError("invalid intraday sources")
    result = {}
    for board, source in zip(BOARDS, sources, strict=True):
        if not isinstance(source, dict) or set(source) != {
            "boardid",
            "snapshot_id",
            "raw_response_sha256",
            "raw_response_bytes",
            "retrieved_at",
        }:
            raise ValueError("invalid intraday source fields")
        retrieved = _utc_timestamp(source["retrieved_at"])
        if (
            source["boardid"] != board
            or not isinstance(source["snapshot_id"], str)
            or _SHA256.fullmatch(source["snapshot_id"]) is None
            or not isinstance(source["raw_response_sha256"], str)
            or _SHA256.fullmatch(source["raw_response_sha256"]) is None
            or type(source["raw_response_bytes"]) is not int
            or source["raw_response_bytes"] < 0
            or not started <= retrieved <= finished
        ):
            raise ValueError("invalid intraday source provenance")
        result[board] = source
    return result


def _decompress_limited(payload: bytes, expected: dict) -> bytes:
    expected_keys = {
        "sha256",
        "bytes",
        "uncompressed_sha256",
        "uncompressed_bytes",
        "rows",
    }
    if (
        set(expected) != expected_keys
        or expected.get("sha256") != sha256(payload).hexdigest()
        or expected.get("bytes") != len(payload)
        or type(expected.get("uncompressed_bytes")) is not int
        or not 1 <= expected["uncompressed_bytes"] <= _MAX_OBSERVATIONS_BYTES
        or not isinstance(expected.get("uncompressed_sha256"), str)
        or _SHA256.fullmatch(expected["uncompressed_sha256"]) is None
    ):
        raise ValueError("compressed observations differ from manifest")
    output = bytearray()
    try:
        with gzip.GzipFile(fileobj=BytesIO(payload), mode="rb") as stream:
            while True:
                chunk = stream.read(_READ_CHUNK_BYTES)
                if not chunk:
                    break
                if len(output) + len(chunk) > _MAX_OBSERVATIONS_BYTES:
                    raise ValueError("decompressed observations exceed limit")
                output.extend(chunk)
    except (EOFError, OSError) as exc:
        raise ValueError("invalid compressed observations") from exc
    observations = bytes(output)
    if (
        len(observations) != expected["uncompressed_bytes"]
        or sha256(observations).hexdigest() != expected["uncompressed_sha256"]
    ):
        raise ValueError("decompressed observations differ from manifest")
    return observations


def _v1_observations(payload: bytes, expected: dict) -> bytes:
    if (
        set(expected) != {"sha256", "bytes", "rows"}
        or expected.get("sha256") != sha256(payload).hexdigest()
        or expected.get("bytes") != len(payload)
    ):
        raise ValueError("observations differ from manifest")
    return payload


def _validate_csv(
    observations: bytes,
    *,
    columns: tuple[str, ...],
    raw_fields: tuple[tuple[str, str, str], ...],
    manifest: dict,
    slot: str,
    sources: dict,
) -> dict:
    try:
        stream = TextIOWrapper(BytesIO(observations), encoding="utf-8", newline="")
        reader = csv.reader(stream, strict=True)
        header = next(reader)
    except (StopIteration, UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("invalid observations CSV") from exc
    if tuple(header) != columns:
        raise ValueError("unexpected observation column order")
    started = manifest["cycle_started_at"]
    finished = manifest["cycle_finished_at"]
    expected_rows = manifest["observation_count"]
    keys = set()
    counts = {board: Counter() for board in BOARDS}
    try:
        for values in reader:
            if len(values) != len(columns):
                raise ValueError("incomplete observation row")
            row = dict(zip(columns, values, strict=True))
            board = row["boardid"]
            key = board, row["secid"]
            if (
                board not in BOARDS
                or not row["secid"]
                or key in keys
                or row["cycle_slot_utc"] != slot
                or row["cycle_started_at"] != started
                or row["cycle_finished_at"] != finished
                or row["source"] != "moex_iss"
            ):
                raise ValueError("invalid observation identity")
            source = sources[board]
            if (
                row["source_snapshot_id"] != source["snapshot_id"]
                or row["source_raw_sha256"] != source["raw_response_sha256"]
                or row["source_retrieved_at"] != source["retrieved_at"]
            ):
                raise ValueError("observation source provenance differs")
            _utc_timestamp(row["source_retrieved_at"])
            if (
                row["coverage"] != "UNKNOWN"
                or row["quote_freshness"] != "UNKNOWN"
                or row["executable_price"] != "false"
                or row["rub_cost_inputs_present"] not in {"true", "false"}
            ):
                raise ValueError("unexpected observation semantic flags")
            diagnostics = json.loads(row["stage_diagnostics_json"])
            if not isinstance(diagnostics, list):
                raise ValueError("invalid stage diagnostics")
            for _, _, name in raw_fields:
                state = row[f"{name}_state"]
                value = row[f"{name}_value"]
                if state not in _STATES:
                    raise ValueError("invalid raw field state")
                if state != "VALUE" and value:
                    raise ValueError("non-value state has a serialized value")
            keys.add(key)
            counts[board]["rows"] += 1
            for name in _SUMMARY_FIELDS:
                state = row.get(f"{name}_state", "NOT_EXPORTED")
                counts[board][name, state] += 1
    except (UnicodeDecodeError, csv.Error, json.JSONDecodeError) as exc:
        raise ValueError("invalid observations CSV") from exc
    if len(keys) != expected_rows:
        raise ValueError("observation count differs")
    if any(not values["rows"] for values in counts.values()):
        raise ValueError("observations missing for a board")
    return {
        board: {
            "rows": values["rows"],
            "fields": {
                name: {
                    state: values[name, state]
                    for state in ("VALUE", "NULL", "MISSING", "NOT_EXPORTED")
                }
                for name in _SUMMARY_FIELDS
            },
        }
        for board, values in counts.items()
    }


def _validate(
    payloads: dict[str, bytes], *, summary: dict | None = None
) -> tuple[str, str]:
    if _MANIFEST not in payloads:
        raise ValueError("intraday manifest is missing")
    manifest_raw = payloads[_MANIFEST]
    if not 1 <= len(manifest_raw) <= _MAX_MANIFEST_BYTES:
        raise ValueError("invalid manifest size")
    manifest = _json_object(manifest_raw)
    observation_name, columns, raw_fields, slot = _manifest_contract(manifest)
    if set(payloads) != set(_MEMBERS_BY_VERSION[manifest["format_version"]]):
        raise ValueError("unexpected intraday export members")
    observations_payload = payloads[observation_name]
    if not 1 <= len(observations_payload) <= _MAX_OBSERVATIONS_BYTES:
        raise ValueError("invalid observations size")
    expected = manifest["files"][observation_name]
    if (
        not isinstance(expected, dict)
        or type(expected.get("rows")) is not int
        or expected["rows"] <= 0
    ):
        raise ValueError("invalid observations row count")
    if expected["rows"] != manifest["observation_count"]:
        raise ValueError("manifest observation count differs")
    if manifest["format_version"] == FORMAT_VERSION_V1:
        observations = _v1_observations(observations_payload, expected)
    else:
        observations = _decompress_limited(observations_payload, expected)
    started = _utc_timestamp(manifest["cycle_started_at"])
    finished = _utc_timestamp(manifest["cycle_finished_at"])
    sources = _validate_sources(manifest, started, finished)
    boards = _validate_csv(
        observations,
        columns=columns,
        raw_fields=raw_fields,
        manifest=manifest,
        slot=slot,
        sources=sources,
    )
    if summary is not None:
        summary.update(
            format_version=manifest["format_version"],
            cycle_slot_utc=slot,
            observation_count=manifest["observation_count"],
            boards=boards,
        )
    return slot, f"intraday-{slot}-{sha256(manifest_raw).hexdigest()}"


def _read_regular_file_limited(directory: Path, name: str, limit: int) -> bytes:
    """Check lstat/fstat limits before allocating and read only through a handle."""
    path = directory / name
    try:
        before = os.lstat(path)
    except FileNotFoundError as exc:
        raise ValueError("intraday package member is missing") from exc
    if _has_link_component(path) or not stat.S_ISREG(before.st_mode):
        raise ValueError("expected regular intraday package files")
    if not 1 <= before.st_size <= limit:
        raise ValueError("intraday package member exceeds limit")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_size != before.st_size
            or opened.st_dev != before.st_dev
            or opened.st_ino != before.st_ino
            or not 1 <= opened.st_size <= limit
        ):
            raise ValueError("intraday package member changed before reading")
        payload = bytearray(opened.st_size)
        view = memoryview(payload)
        offset = 0
        remaining = opened.st_size
        while remaining:
            chunk = os.read(descriptor, min(_READ_CHUNK_BYTES, remaining))
            if not chunk:
                raise ValueError("intraday package member changed while reading")
            view[offset : offset + len(chunk)] = chunk
            offset += len(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise ValueError("intraday package member changed while reading")
        return bytes(payload)
    finally:
        os.close(descriptor)


def _package_entries(path: Path) -> set[str]:
    try:
        with os.scandir(path) as entries:
            return {entry.name for entry in entries}
    except OSError as exc:
        raise ValueError("cannot enumerate intraday package") from exc


def _read_intraday_bundle(
    path: Path, *, summary: dict | None = None
) -> dict[str, bytes]:
    """Read a package while its caller already holds the cycle-slot lock."""
    path = Path(path)
    if _BUNDLE.fullmatch(path.name) is None:
        raise ValueError("invalid intraday package directory")
    directory = _safe_directory(path)
    manifest_raw = _read_regular_file_limited(directory, _MANIFEST, _MAX_MANIFEST_BYTES)
    manifest = _json_object(manifest_raw)
    observation_name, _, _, _ = _manifest_contract(manifest)
    expected_members = set(_MEMBERS_BY_VERSION[manifest["format_version"]])
    if _package_entries(directory) != expected_members:
        raise ValueError("unexpected intraday package contents")
    payloads = {
        _MANIFEST: manifest_raw,
        observation_name: _read_regular_file_limited(
            directory, observation_name, _MAX_OBSERVATIONS_BYTES
        ),
    }
    pending = {} if summary is not None else None
    _, expected = _validate(payloads, summary=pending)
    if path.name != expected:
        raise ValueError("intraday package digest differs")
    if summary is not None:
        summary.update(pending)
    return payloads


def read_intraday_bundle(
    path: Path, *, summary: dict | None = None
) -> dict[str, bytes]:
    """Read a v1, v2 or v3 package under the corresponding cycle-slot lock."""
    path = Path(path)
    match = _BUNDLE.fullmatch(path.name)
    if match is None:
        raise ValueError("invalid intraday package directory")
    with _slot_lock(path.parent, match.group(1)):
        return _read_intraday_bundle(path, summary=summary)


def _separate_output(root: Path, output_root: Path) -> Path:
    if _has_link_component(output_root):
        raise ValueError("intraday output root must not contain links")
    output_root = _outside_git(output_root)
    for folder in (root, root / "bronze", root / "reports"):
        local = folder.resolve()
        if output_root.is_relative_to(local) or local.is_relative_to(output_root):
            raise ValueError("intraday output must be separate from local archive data")
    return output_root


def _manifest_slot(payloads: dict[str, bytes]) -> str:
    raw = payloads.get(_MANIFEST)
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= _MAX_MANIFEST_BYTES:
        raise ValueError("intraday manifest is missing or exceeds limit")
    slot = _json_object(raw).get("cycle_slot_utc")
    if not isinstance(slot, str) or _SLOT.fullmatch(slot) is None:
        raise ValueError("invalid cycle slot")
    return slot


@contextmanager
def _slot_lock(output_root: Path, slot: str):
    """Serialize validation, conflict detection and publication for one cycle slot."""
    output_root = _safe_directory(output_root)
    lock = output_root / f".intraday-slot-{slot}.lock"
    deadline = time.monotonic() + _LOCK_WAIT_SECONDS
    descriptor = None
    while descriptor is None:
        if _is_link(lock):
            raise ValueError("intraday slot lock must not be a link")
        try:
            descriptor = os.open(
                lock,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
                0o600,
            )
        except FileExistsError as exc:
            if time.monotonic() >= deadline:
                raise ValueError("intraday cycle slot is busy") from exc
            time.sleep(0.01)
    try:
        os.write(descriptor, f"pid={os.getpid()}\n".encode("ascii"))
        yield
    finally:
        os.close(descriptor)
        try:
            if _is_link(lock):
                raise ValueError("intraday slot lock changed into a link")
            lock.unlink()
        except FileNotFoundError:
            pass


def _write_package(destination: Path, payloads: dict[str, bytes]) -> None:
    with TemporaryDirectory(dir=destination.parent, prefix=".intraday-") as temporary:
        staged = Path(temporary) / destination.name
        staged.mkdir(mode=0o700)
        manifest = _json_object(payloads[_MANIFEST])
        for filename in _MEMBERS_BY_VERSION[manifest["format_version"]]:
            with (staged / filename).open("xb") as stream:
                stream.write(payloads[filename])
                stream.flush()
                os.fsync(stream.fileno())
        try:
            staged.rename(destination)
        except OSError as exc:
            if not destination.exists() or _is_link(destination):
                raise
            if _read_intraday_bundle(destination) != payloads:
                raise ValueError("concurrent intraday package differs") from exc


def save_intraday_bundle(output_root: Path, payloads: dict[str, bytes]) -> Path:
    """Publish one package under a slot lock; reject conflicting payloads."""
    output_root = Path(output_root)
    if _is_link(output_root):
        raise ValueError("intraday output root must not be a link")
    output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    output_root = _safe_directory(output_root)
    preliminary_slot = _manifest_slot(payloads)
    with _slot_lock(output_root, preliminary_slot):
        slot, name = _validate(payloads)
        if slot != preliminary_slot:
            raise ValueError("cycle slot changed during validation")
        existing = [
            path
            for path in output_root.iterdir()
            if (match := _BUNDLE.fullmatch(path.name)) is not None
            and match.group(1) == slot
        ]
        destination = output_root / name
        if existing:
            if existing != [destination] or _is_link(destination):
                raise ValueError("conflicting intraday package for cycle slot")
            if _read_intraday_bundle(destination) != payloads:
                raise ValueError("existing intraday package differs")
            return destination
        _write_package(destination, payloads)
        return destination


def export_cycle(root: Path, journal: str, output_root: Path) -> Path:
    """Export only a pre-existing, verified local cycle; no source requests."""
    root = _private_root(Path(root))
    output_root = _separate_output(root, Path(output_root))
    verified = load_verified_cycle(root, journal)
    reports = _report_inputs(root, verified.journal)
    return save_intraday_bundle(output_root, build_intraday_bundle(verified, reports))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--root", required=True, type=Path)
    build.add_argument("--journal", required=True)
    build.add_argument("--output-root", required=True, type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("package", type=Path)
    for subcommand in (build, verify):
        subcommand.add_argument(
            "--summary",
            action="store_true",
            help="Verify on disk and show only field counts and cycle metadata",
        )
    args = parser.parse_args()
    try:
        if args.command == "build":
            package = export_cycle(args.root, args.journal, args.output_root)
        else:
            package = args.package
        if args.summary:
            result = {"status": "VERIFIED"}
            read_intraday_bundle(package, summary=result)
        elif args.command == "build":
            result = {"package": str(package)}
        else:
            read_intraday_bundle(package)
            result = {"package": str(package), "status": "VERIFIED"}
    except (OSError, ValueError, TypeError, csv.Error) as exc:
        parser.error(f"Cannot process local intraday package: {type(exc).__name__}")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
