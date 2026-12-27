"""Measure storage for one verified cycle locally; never fetch or rewrite data."""

from __future__ import annotations

import argparse
import gzip
import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from shutil import disk_usage
from zlib import compress

from examples.board_quote_audit import _same_json, verify_board_report
from examples.board_quote_cycle import (
    MAX_BOARD_SKEW_SECONDS,
    MIN_INTERVAL_SECONDS,
    board_skew,
    cycle_times,
)
from examples.board_quote_pilot import BOARDS, _private_root
from examples.board_quote_stage import build_stage
from examples.bond_data_collector import _json_object, _read_report_bytes


@dataclass(frozen=True)
class VerifiedCycle:
    """Keep the exact inputs used for the measurement together in memory."""

    journal: dict
    stage: dict
    measurement: dict


def _json_size(folder, name, raw):
    return {
        "actual_bytes": (folder / name).stat().st_size,
        "decoded_bytes": len(raw),
        "gzip_candidate_bytes": len(gzip.compress(raw, compresslevel=6, mtime=0)),
    }


def measure_cycle(root, filename):
    """Check journal, referenced reports and stage before measuring sizes."""
    return load_verified_cycle(root, filename).measurement


def estimate_capacity(
    verified: VerifiedCycle, days: int, cycles_per_day: int, row_bytes: int
):
    """Project logical storage from one observation, without exporting any rows."""
    if any(type(n) is not int or n <= 0 for n in (days, cycles_per_day, row_bytes)):
        raise ValueError("capacity assumptions must be positive integers")
    if cycles_per_day > 86400 // MIN_INTERVAL_SECONDS:
        raise ValueError("cycle count exceeds the daily interval limit")
    rows = len(verified.stage["rows"])
    daily_and_latest = rows * (days + 1)
    all_cycles = rows * days * cycles_per_day
    return {
        "status": "CAPACITY_ESTIMATE",
        "observed_board_security_pairs": rows,
        "coverage": "UNKNOWN",
        "assumptions": {
            "collection_days": days,
            "cycles_per_day": cycles_per_day,
            "bytes_per_row": row_bytes,
            "includes_indexes_and_backups": False,
        },
        "daily_plus_latest": {
            "retained_rows": daily_and_latest,
            "estimated_bytes": daily_and_latest * row_bytes,
            "row_writes_per_day": rows * (cycles_per_day + 1),
        },
        "all_cycles": {
            "retained_rows": all_cycles,
            "estimated_bytes": all_cycles * row_bytes,
            "row_writes_per_day": rows * cycles_per_day,
        },
    }


def load_verified_cycle(root, filename):
    """Verify once so downstream reports never reopen unchecked files."""
    root = _private_root(Path(root))
    folder = root / "reports"
    if re.fullmatch(r"cycle-\d{8}T\d{4}Z\.json", filename) is None:
        raise ValueError("expected an exact cycle journal filename")
    journal_raw = _read_report_bytes(folder, filename)
    journal = _json_object(journal_raw)
    if journal.get("status") != "OBSERVED_PAIR":
        raise ValueError("expected an observed pair")
    if not isinstance(journal.get("boards"), dict) or set(journal["boards"]) != set(
        BOARDS
    ):
        raise ValueError("unexpected cycle boards")
    start, finish = cycle_times(journal, filename)
    if (
        journal.get("coverage") != "UNKNOWN"
        or journal.get("executable_price") is not False
    ):
        raise ValueError("invalid cycle observation flags")
    plain_stage = f"cycle-stage-{journal['slot_utc']}.json"
    stage_name = journal.get("stage")
    if stage_name not in (plain_stage, plain_stage + ".gz"):
        raise ValueError("unexpected stage reference")
    reports = []
    sizes = {}
    snapshots = set()
    for board in BOARDS:
        entry = journal["boards"][board]
        if not isinstance(entry, dict) or entry.get("status") != "OBSERVED":
            raise ValueError("board not observed")
        name = entry["report"]
        report_raw = _read_report_bytes(folder, name)
        verified, snapshot = verify_board_report(root, report_raw, board)
        identifier = verified["snapshot_id"]
        if identifier in snapshots or identifier != entry["snapshot_id"]:
            raise ValueError("snapshot reference mismatch")
        if (
            verified["status"] != "OBSERVED"
            or type(entry["rows"]) is not int
            or len(verified["rows"]) != entry["rows"]
        ):
            raise ValueError("board report mismatch")
        snapshots.add(identifier)
        if len(snapshot.payload) != entry["response_bytes"]:
            raise ValueError("response size mismatch")
        archive = root / "bronze" / f"{identifier}.zip"
        sizes[board] = {
            "bronze_actual_bytes": archive.stat().st_size,
            "raw_response_bytes": len(snapshot.payload),
            "deflate_payload_estimate_bytes": len(compress(snapshot.payload, level=6)),
            "report": _json_size(folder, name, report_raw),
        }
        reports.append(verified)
    skew = board_skew(reports, start, finish)
    if skew > MAX_BOARD_SKEW_SECONDS:
        raise ValueError("board retrieval skew exceeds limit")
    # Early v1 journals did not record skew. Always recompute it from Bronze.
    if "board_retrieval_skew_seconds" in journal:
        stored = journal["board_retrieval_skew_seconds"]
        if type(stored) not in (int, Decimal) or stored != Decimal(str(skew)):
            raise ValueError("recorded board skew differs from Bronze")
    stage_raw = _read_report_bytes(folder, stage_name)
    rebuilt = build_stage(reports)
    if not _same_json(_json_object(stage_raw), rebuilt) or not _same_json(
        journal["summary"], rebuilt["summary"]
    ):
        raise ValueError("stage differs from verified inputs")
    stage_size = _json_size(folder, stage_name, stage_raw)
    journal_size = _json_size(folder, filename, journal_raw)
    bronze_bytes = sum(item["bronze_actual_bytes"] for item in sizes.values())
    derived_bytes = sum(item["report"]["actual_bytes"] for item in sizes.values())
    derived_bytes += stage_size["actual_bytes"] + journal_size["actual_bytes"]
    derived_gzip = sum(v["report"]["gzip_candidate_bytes"] for v in sizes.values())
    derived_gzip += (
        stage_size["gzip_candidate_bytes"] + journal_size["gzip_candidate_bytes"]
    )
    measurement = {
        "status": "VERIFIED_MEASUREMENT",
        "cycle_duration_seconds": (finish - start).total_seconds(),
        "boards": sizes,
        "stage": stage_size,
        "journal": journal_size,
        "bronze_actual_bytes": bronze_bytes,
        "derived_actual_bytes": derived_bytes,
        "total_actual_bytes": bronze_bytes + derived_bytes,
        "derived_gzip_candidate_bytes": derived_gzip,
        "free_bytes": disk_usage(folder).free,
        "coverage": "UNKNOWN",
    }
    return VerifiedCycle(journal, rebuilt, measurement)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--journal", required=True)
    parser.add_argument(
        "--capacity",
        nargs=3,
        type=int,
        metavar=("DAYS", "CYCLES_PER_DAY", "BYTES_PER_ROW"),
        help="Estimate database storage only, using the verified row count.",
    )
    args = parser.parse_args()
    verified = load_verified_cycle(args.root, args.journal)
    if args.capacity is not None:
        try:
            result = estimate_capacity(verified, *args.capacity)
        except ValueError as exc:
            parser.error(str(exc))
    else:
        result = verified.measurement
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
