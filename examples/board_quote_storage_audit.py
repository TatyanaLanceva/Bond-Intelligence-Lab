"""Measure storage for one verified cycle locally; never fetch or rewrite data."""

from __future__ import annotations

import argparse
import gzip
import json
import re
from pathlib import Path
from shutil import disk_usage
from zlib import compress

from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
)
from examples.board_quote_audit import load_verified_report
from examples.board_quote_cycle import _timestamp
from examples.board_quote_pilot import BOARDS, _private_root
from examples.board_quote_stage import build_stage

MAX_JSON_BYTES = 64 * 1024 * 1024


def _read_report(folder, name):
    if not isinstance(name, str) or Path(name).name != name:
        raise ValueError("use a local report filename")
    path = folder / name
    with path.open("rb") as stream:
        raw = stream.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("report exceeds measurement size limit")
    return raw


def _json_size(raw):
    return {
        "actual_bytes": len(raw),
        "gzip_candidate_bytes": len(gzip.compress(raw, compresslevel=6, mtime=0)),
    }


def measure_cycle(root, filename):
    """Check journal, referenced reports and stage before measuring sizes."""
    root = _private_root(Path(root))
    folder = root / "reports"
    if re.fullmatch(r"cycle-\d{8}T\d{4}Z\.json", filename) is None:
        raise ValueError("expected an exact cycle journal filename")
    journal_raw = _read_report(folder, filename)
    journal = json.loads(journal_raw)
    if journal.get("status") != "OBSERVED_PAIR":
        raise ValueError("expected an observed pair")
    if set(journal["boards"]) != set(BOARDS):
        raise ValueError("unexpected cycle boards")
    if filename != f"cycle-{journal['slot_utc']}.json":
        raise ValueError("journal slot differs from filename")
    stage_name = f"cycle-stage-{journal['slot_utc']}.json"
    if journal.get("stage") != stage_name:
        raise ValueError("unexpected stage reference")
    reports = []
    sizes = {}
    snapshots = set()
    for board in BOARDS:
        entry = journal["boards"][board]
        if entry.get("status") != "OBSERVED":
            raise ValueError("board not observed")
        name = entry["report"]
        report_raw = _read_report(folder, name)
        verified = load_verified_report(root, name, board)
        identifier = verified["snapshot_id"]
        if identifier in snapshots or identifier != entry["snapshot_id"]:
            raise ValueError("snapshot reference mismatch")
        if verified["status"] != "OBSERVED" or len(verified["rows"]) != entry["rows"]:
            raise ValueError("board report mismatch")
        snapshots.add(identifier)
        snapshot = load_quote_snapshot(root / "bronze", identifier)
        if len(snapshot.payload) != entry["response_bytes"]:
            raise ValueError("response size mismatch")
        archive = root / "bronze" / f"{identifier}.zip"
        sizes[board] = {
            "bronze_actual_bytes": archive.stat().st_size,
            "raw_response_bytes": len(snapshot.payload),
            "deflate_payload_estimate_bytes": len(compress(snapshot.payload, level=6)),
            "report": _json_size(report_raw),
        }
        reports.append(verified)
    stage_raw = _read_report(folder, stage_name)
    rebuilt = build_stage(reports)
    if json.loads(stage_raw) != rebuilt or journal["summary"] != rebuilt["summary"]:
        raise ValueError("stage differs from verified inputs")
    start = _timestamp(journal["started_at"])
    finish = _timestamp(journal["finished_at"])
    if finish < start:
        raise ValueError("invalid cycle chronology")
    stage_size = _json_size(stage_raw)
    journal_size = _json_size(journal_raw)
    bronze_bytes = sum(item["bronze_actual_bytes"] for item in sizes.values())
    derived_bytes = sum(item["report"]["actual_bytes"] for item in sizes.values())
    derived_bytes += stage_size["actual_bytes"] + journal_size["actual_bytes"]
    derived_gzip = sum(item["report"]["gzip_candidate_bytes"] for item in sizes.values())
    derived_gzip += (
        stage_size["gzip_candidate_bytes"] + journal_size["gzip_candidate_bytes"]
    )
    return {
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--journal", required=True)
    args = parser.parse_args()
    print(json.dumps(measure_cycle(args.root, args.journal), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
