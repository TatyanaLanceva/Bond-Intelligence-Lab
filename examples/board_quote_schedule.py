"""Read-only scheduler readiness checks for an explicitly reviewed calendar."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from examples.board_quote_cycle import _preflight, _slot, _timestamp
from examples.board_quote_pilot import _outside_git, _private_root
from examples.bond_data_collector import _json_object

MAX_CALENDAR_BYTES = 1024 * 1024
MIN_WINDOW_REMAINDER = timedelta(minutes=2)


def load_calendar(path):
    """Use explicit absolute windows; never infer weekdays or holidays."""
    with _outside_git(path).open("rb") as stream:
        raw = stream.read(MAX_CALENDAR_BYTES + 1)
    if len(raw) > MAX_CALENDAR_BYTES:
        raise ValueError("calendar exceeds size limit")
    data = _json_object(raw, allow_bom=True)
    if set(data) != {
        "schema_version",
        "source",
        "windows",
    }:
        raise ValueError("invalid calendar schema")
    if data["schema_version"] != "iss-collection-calendar-v1":
        raise ValueError("unsupported calendar schema")
    if not isinstance(data["source"], str) or not data["source"].strip():
        raise ValueError("calendar source is required")
    if not isinstance(data["windows"], list) or not data["windows"]:
        raise ValueError("explicit calendar windows are required")
    windows = []
    for row in data["windows"]:
        if not isinstance(row, dict) or set(row) != {"start", "end"}:
            raise ValueError("invalid calendar window")
        start = _timestamp(row["start"]).astimezone(timezone.utc)
        end = _timestamp(row["end"]).astimezone(timezone.utc)
        if not timedelta(0) < end - start <= timedelta(hours=24):
            raise ValueError("invalid calendar window duration")
        windows.append((start, end))
    windows.sort()
    for previous, following in zip(windows[:-1], windows[1:], strict=True):
        if previous[1] > following[0]:
            raise ValueError("calendar windows overlap")
    return windows


def readiness(root, calendar, *, now=None):
    """Check time, lock and existing preflight; do not write or fetch."""
    root = _private_root(Path(root))
    windows = load_calendar(calendar)
    now = now if now is not None else datetime.now(timezone.utc)
    now = _timestamp(now.isoformat()).astimezone(timezone.utc)
    report = {
        "checked_at": now.isoformat(),
        "slot_utc": _slot(now),
        "status": "NOT_DUE",
        "network_requests": 0,
        "schedule_installed": False,
    }
    active = next((w for w in windows if w[0] <= now < w[1]), None)
    if active is None:
        report["reason"] = "OUTSIDE_REVIEWED_WINDOWS"
        future = next((w[0] for w in windows if w[0] > now), None)
        report["next_window_start"] = future.isoformat() if future else None
        return report
    report["window_start"] = active[0].isoformat()
    report["window_end"] = active[1].isoformat()
    if active[1] - now < MIN_WINDOW_REMAINDER:
        report["reason"] = "WINDOW_END_TOO_CLOSE"
        return report
    folder = root / "reports"
    if not folder.is_dir():
        report.update(status="BLOCKED", reason="REPORT_DIRECTORY_MISSING")
        return report
    slot = report["slot_utc"]
    if (folder / "collection-cycle.lock").exists():
        report.update(status="BLOCKED", reason="COLLECTION_LOCK_PRESENT")
        return report
    if (folder / f"cycle-{slot}.json").exists():
        report["reason"] = "SLOT_ALREADY_ATTEMPTED"
        return report
    stage_names = (f"cycle-stage-{slot}.json", f"cycle-stage-{slot}.json.gz")
    if any((folder / name).exists() for name in stage_names):
        report.update(status="BLOCKED", reason="STAGE_ALREADY_EXISTS")
        return report
    try:
        _preflight(folder, now)
    except (ValueError, TypeError, OSError, KeyError) as exc:
        report.update(
            status="BLOCKED",
            reason="CYCLE_PREFLIGHT",
            detail=str(exc),
        )
        return report
    report.update(status="READY", reason="PREFLIGHT_PASSED")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--calendar", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(readiness(args.root, args.calendar), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
