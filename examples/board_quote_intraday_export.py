"""Build and verify immutable local intraday packages from verified board cycles.

This module never fetches market data and never uploads to cloud storage.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import stat
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.board_quote_audit import verify_board_report
from examples.board_quote_pilot import BOARDS, _outside_git, _private_root
from examples.board_quote_storage_audit import load_verified_cycle
from examples.bond_data_collector import _read_report_bytes

FORMAT_VERSION = "iss-board-intraday-export-v1"
_MANIFEST = "manifest.json"
_OBSERVATIONS = "observations.csv"
_MEMBERS = (_OBSERVATIONS, _MANIFEST)
_MAX_OBSERVATIONS_BYTES = 16 * 1024 * 1024
_MAX_MANIFEST_BYTES = 256 * 1024
_BUNDLE = re.compile(r"intraday-(\d{8}T\d{4}Z)-([a-f0-9]{64})")
_STATES = {"MISSING", "NULL", "VALUE"}

_RAW_FIELDS = (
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

_COLUMNS = (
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
        for _, _, name in _RAW_FIELDS
        for column in (f"{name}_state", f"{name}_value")
    ),
    "stage_diagnostics_json",
    "rub_cost_inputs_present",
    "coverage",
    "quote_freshness",
    "executable_price",
)


def _is_link(path: Path) -> bool:
    """Detect symbolic links and Windows junctions."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(
        attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("expected an ISO timestamp")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("expected a timezone-aware timestamp")
    return stamp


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
    if block is None or key not in block:
        return "MISSING", ""
    value = block[key]
    if value is None:
        return "NULL", ""
    if isinstance(value, (dict, list, tuple, bool)):
        raise ValueError("unsupported raw field type")
    return "VALUE", str(value)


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
        result[board] = report, snapshot.payload
    return result


def _rows(verified, reports: dict[str, tuple[dict, bytes]]) -> list[dict[str, str]]:
    journal = verified.journal
    stage_rows = verified.stage.get("rows")
    if not isinstance(stage_rows, list) or not stage_rows:
        raise ValueError("verified cycle has no staged observations")
    by_key = {}
    report_metadata = {}
    for board, (report, payload) in reports.items():
        if board not in BOARDS or report.get("boardid") != board:
            raise ValueError("unexpected verified report input")
        report_metadata[board] = {
            "snapshot_id": report["snapshot_id"],
            "retrieved_at": report["retrieved_at"],
            "raw_sha256": sha256(payload).hexdigest(),
        }
        for row in report.get("rows", []):
            key = row.get("boardid"), row.get("secid")
            if key in by_key or key[0] != board:
                raise ValueError("duplicate or invalid verified report row")
            by_key[key] = row
    result = []
    for stage in stage_rows:
        board = stage.get("boardid")
        secid = stage.get("secid")
        source = by_key.get((board, secid))
        source_snapshot_id = report_metadata[board]["snapshot_id"]
        if source is None or stage.get("source_snapshot_id") != source_snapshot_id:
            raise ValueError("stage row does not match verified report")
        row = {
            "cycle_slot_utc": journal["slot_utc"],
            "cycle_started_at": journal["started_at"],
            "cycle_finished_at": journal["finished_at"],
            "source": "moex_iss",
            "source_snapshot_id": report_metadata[board]["snapshot_id"],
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
    if len(result) != len(by_key):
        raise ValueError("staging/report observation coverage differs")
    return sorted(result, key=lambda row: (row["boardid"], row["secid"]))


def build_intraday_bundle(
    verified, reports: dict[str, tuple[dict, bytes]]
) -> dict[str, bytes]:
    """Build one deterministic package from an already verified two-board cycle."""
    journal = verified.journal
    if journal.get("status") != "OBSERVED_PAIR":
        raise ValueError("expected an observed pair")
    slot = journal.get("slot_utc")
    if not isinstance(slot, str) or re.fullmatch(r"\d{8}T\d{4}Z", slot) is None:
        raise ValueError("invalid cycle slot")
    if (
        journal.get("coverage") != "UNKNOWN"
        or journal.get("executable_price") is not False
    ):
        raise ValueError("unexpected cycle semantic flags")
    started = _timestamp(journal.get("started_at"))
    finished = _timestamp(journal.get("finished_at"))
    if finished < started:
        raise ValueError("invalid cycle chronology")
    rows = _rows(verified, reports)
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    observations = stream.getvalue().encode("utf-8")
    sources = [
        {
            "boardid": board,
            "snapshot_id": reports[board][0]["snapshot_id"],
            "raw_response_sha256": sha256(reports[board][1]).hexdigest(),
            "raw_response_bytes": len(reports[board][1]),
            "retrieved_at": reports[board][0]["retrieved_at"],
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
                "sha256": sha256(observations).hexdigest(),
                "bytes": len(observations),
                "rows": len(rows),
            }
        },
    }
    manifest_raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode(
        "utf-8"
    )
    return {
        _OBSERVATIONS: observations,
        _MANIFEST: manifest_raw,
    }


def _validate(payloads: dict[str, bytes]) -> tuple[str, str]:
    if set(payloads) != set(_MEMBERS):
        raise ValueError("unexpected intraday export members")
    observations = payloads[_OBSERVATIONS]
    manifest_raw = payloads[_MANIFEST]
    if not 1 <= len(observations) <= _MAX_OBSERVATIONS_BYTES:
        raise ValueError("invalid observations size")
    if not 1 <= len(manifest_raw) <= _MAX_MANIFEST_BYTES:
        raise ValueError("invalid manifest size")
    manifest = _json_object(manifest_raw)
    slot = manifest.get("cycle_slot_utc")
    if (
        manifest.get("format_version") != FORMAT_VERSION
        or manifest.get("status") != "complete"
        or not isinstance(slot, str)
        or re.fullmatch(r"\d{8}T\d{4}Z", slot) is None
        or manifest.get("coverage") != "UNKNOWN"
        or manifest.get("quote_freshness") != "UNKNOWN"
        or manifest.get("executable_price") is not False
        or manifest.get("columns") != list(_COLUMNS)
    ):
        raise ValueError("invalid intraday manifest contract")
    started = _timestamp(manifest.get("cycle_started_at"))
    finished = _timestamp(manifest.get("cycle_finished_at"))
    if (
        started.utcoffset() != timedelta(0)
        or finished.utcoffset() != timedelta(0)
        or finished < started
    ):
        raise ValueError("invalid intraday manifest chronology")
    expected = manifest.get("files", {}).get(_OBSERVATIONS)
    if (
        not isinstance(expected, dict)
        or expected.get("sha256") != sha256(observations).hexdigest()
        or expected.get("bytes") != len(observations)
        or type(expected.get("rows")) is not int
        or expected["rows"] <= 0
    ):
        raise ValueError("observations differ from manifest")
    try:
        table = list(csv.DictReader(StringIO(observations.decode("utf-8"), newline="")))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("invalid observations CSV") from exc
    if len(table) != expected["rows"] or not table:
        raise ValueError("observation row count differs")
    if set(table[0]) != set(_COLUMNS):
        raise ValueError("unexpected observation columns")
    keys = set()
    for row in table:
        key = row["boardid"], row["secid"]
        if key in keys or row["cycle_slot_utc"] != slot:
            raise ValueError("duplicate or mismatched observation")
        keys.add(key)
        if (
            row["coverage"] != "UNKNOWN"
            or row["quote_freshness"] != "UNKNOWN"
            or row["executable_price"] != "false"
        ):
            raise ValueError("unexpected observation semantic flags")
        for _, _, name in _RAW_FIELDS:
            if row[f"{name}_state"] not in _STATES:
                raise ValueError("invalid raw field state")
            if row[f"{name}_state"] != "VALUE" and row[f"{name}_value"]:
                raise ValueError("non-value state has a serialized value")
    return slot, f"intraday-{slot}-{sha256(manifest_raw).hexdigest()}"


def read_intraday_bundle(path: Path) -> dict[str, bytes]:
    path = Path(path)
    if _is_link(path) or not path.is_dir() or _BUNDLE.fullmatch(path.name) is None:
        raise ValueError("invalid intraday package directory")
    if {member.name for member in path.iterdir()} != set(_MEMBERS):
        raise ValueError("unexpected intraday package contents")
    payloads = {}
    limits = (
        (_OBSERVATIONS, _MAX_OBSERVATIONS_BYTES),
        (_MANIFEST, _MAX_MANIFEST_BYTES),
    )
    for name, limit in limits:
        member = path / name
        if _is_link(member) or not member.is_file():
            raise ValueError("expected regular intraday package files")
        payloads[name] = member.read_bytes()
        if len(payloads[name]) > limit:
            raise ValueError("intraday package member exceeds limit")
    _, expected = _validate(payloads)
    if path.name != expected:
        raise ValueError("intraday package digest differs")
    return payloads


def _separate_output(root: Path, output_root: Path) -> Path:
    output_root = _outside_git(output_root)
    for folder in (root, root / "bronze", root / "reports"):
        local = folder.resolve()
        if output_root.is_relative_to(local) or local.is_relative_to(output_root):
            raise ValueError("intraday output must be separate from local archive data")
    return output_root


def save_intraday_bundle(output_root: Path, payloads: dict[str, bytes]) -> Path:
    """Atomically publish one local package; reject a second package for its slot."""
    slot, name = _validate(payloads)
    output_root = Path(output_root)
    if _is_link(output_root):
        raise ValueError("intraday output root must not be a link")
    output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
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
        if read_intraday_bundle(destination) != payloads:
            raise ValueError("existing intraday package differs")
        return destination
    with TemporaryDirectory(dir=output_root, prefix=".intraday-") as temporary:
        staged = Path(temporary) / name
        staged.mkdir(mode=0o700)
        for filename in (_OBSERVATIONS, _MANIFEST):
            with (staged / filename).open("xb") as stream:
                stream.write(payloads[filename])
                stream.flush()
                os.fsync(stream.fileno())
        try:
            staged.rename(destination)
        except OSError as exc:
            if not destination.exists() or _is_link(destination):
                raise
            if read_intraday_bundle(destination) != payloads:
                raise ValueError("concurrent intraday package differs") from exc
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
    args = parser.parse_args()
    try:
        if args.command == "build":
            package = export_cycle(args.root, args.journal, args.output_root)
            result = {"package": str(package)}
        else:
            result = {"package": str(args.package), "status": "VERIFIED"}
            read_intraday_bundle(args.package)
    except (OSError, ValueError, TypeError, csv.Error) as exc:
        parser.error(f"Cannot process local intraday package: {type(exc).__name__}")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
