"""One explicitly authorized two-board collection cycle; no scheduler."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from time import sleep

from examples.board_quote_audit import load_verified_report
from examples.board_quote_pilot import BOARDS, _private_root, run_board
from examples.board_quote_stage import build_stage
from examples.bond_data_collector import _LIVE_CONFIRMATION, _write_json_atomic

EXPECTED_ERRORS = (ValueError, TypeError, OSError, KeyError)


def _slot(now):
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("cycle timestamp must be timezone aware")
    now = now.astimezone(timezone.utc)
    return now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0).strftime(
        "%Y%m%dT%H%MZ"
    )


def run_cycle(root, evidence, *, collect=run_board, pause=sleep, now=None):
    """Keep each board independently; stage only two verified observations."""
    if not isinstance(evidence, str) or not evidence.strip():
        raise ValueError("permission evidence is required")
    root = _private_root(Path(root))
    folder = root / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / "collection-cycle.lock"
    with lock.open("x", encoding="ascii") as handle:
        handle.write("collection in progress; inspect before manual recovery\n")
    try:
        started = now if now is not None else datetime.now(timezone.utc)
        slot = _slot(started)
        target = folder / f"cycle-{slot}.json"
        if target.exists():
            raise ValueError("cycle slot already attempted; no automatic retry")
        stage_path = folder / f"cycle-stage-{slot}.json"
        if stage_path.exists():
            raise ValueError("cycle stage already exists")
        journal = {
            "schema_version": "iss-board-cycle-v1",
            "slot_utc": slot,
            "started_at": started.isoformat(),
            "status": "STARTED",
            "coverage": "UNKNOWN",
            "executable_price": False,
            "boards": {},
            "stage": None,
        }
        _write_json_atomic(target, journal)
        reports = []
        for index, board in enumerate(BOARDS):
            if index:
                pause(1)
            entry = {"status": "ERROR"}
            try:
                path, observed = collect(root, board, evidence)
                entry["report"] = path.name
                entry["response_bytes"] = observed["response_bytes"]
                entry["status"] = observed["status"]
                if observed["status"] == "OBSERVED":
                    verified = load_verified_report(root, path.name, board)
                    if verified["status"] != "OBSERVED":
                        raise ValueError("board observation not verified")
                    entry["rows"] = len(verified["rows"])
                    entry["snapshot_id"] = verified["snapshot_id"]
                    reports.append(verified)
            except EXPECTED_ERRORS as exc:
                entry.update(status="ERROR", error_type=type(exc).__name__)
            journal["boards"][board] = entry
            _write_json_atomic(target, journal)
        journal["status"] = "PARTIAL_OR_FAILED"
        if len(reports) == len(BOARDS):
            try:
                dataset = build_stage(reports)
                _write_json_atomic(stage_path, dataset)
                journal["stage"] = stage_path.name
                journal["summary"] = dataset["summary"]
                journal["status"] = "OBSERVED_PAIR"
            except EXPECTED_ERRORS as exc:
                journal["stage_error_type"] = type(exc).__name__
        journal["finished_at"] = datetime.now(timezone.utc).isoformat()
        _write_json_atomic(target, journal)
        return target, journal
    finally:
        lock.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--confirm-live", action="store_true")
    args = parser.parse_args()
    evidence = os.getenv("MOEX_ISS_PERMISSION_EVIDENCE", "").strip()
    if (
        not args.confirm_live
        or not evidence
        or os.getenv("MOEX_ISS_LIVE_CONFIRM") != _LIVE_CONFIRMATION
    ):
        parser.error("live access requires explicit confirmation and evidence")
    try:
        target, journal = run_cycle(args.root, evidence)
    except EXPECTED_ERRORS as exc:
        parser.exit(1, f"cycle not completed: {type(exc).__name__}: {exc}\n")
    print(
        json.dumps(
            {
                "journal": str(target),
                "status": journal["status"],
                "summary": journal.get("summary"),
                "boards": journal["boards"],
            },
            indent=2,
        )
    )
    return 0 if journal["status"] == "OBSERVED_PAIR" else 1


if __name__ == "__main__":
    raise SystemExit(main())
