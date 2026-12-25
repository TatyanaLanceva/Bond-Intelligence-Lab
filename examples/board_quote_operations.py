"""Local operational checks and guarded scheduled collection; no trading."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from examples.board_quote_cycle import MIN_INTERVAL_SECONDS, _timestamp, run_cycle
from examples.board_quote_pilot import _outside_git, _private_root
from examples.board_quote_schedule import MIN_WINDOW_REMAINDER, readiness
from examples.board_quote_storage_audit import load_verified_cycle
from examples.bond_data_collector import (
    _json_object,
    _read_report_bytes,
    _write_json_atomic,
)

MSK = timezone(timedelta(hours=3))
FRESH_LIMIT_SECONDS = 1800


def _age(stamp, as_of):
    delta = (as_of - stamp).total_seconds()
    return delta if delta >= 0 else None


def _state(age):
    if age is None:
        return "UNKNOWN"
    return "FRESH" if age <= FRESH_LIMIT_SECONDS else "STALE"


def _system_age(raw, as_of):
    # Explicit Moscow-clock scenario, not confirmed quote-event semantics.
    try:
        stamp = datetime.fromisoformat(raw)
        if stamp.tzinfo is not None:
            return None
        return _age(stamp.replace(tzinfo=MSK), as_of)
    except (TypeError, ValueError, OverflowError):
        return None


def _same_day_update_age(row, as_of):
    try:
        stamp = datetime.fromisoformat(row["system_time_raw"])
        updated = time.fromisoformat(row["update_time_raw"])
        if stamp.tzinfo is not None or updated.tzinfo is not None:
            return None
        event = datetime.combine(stamp.date(), updated, tzinfo=MSK)
        if event > stamp.replace(tzinfo=MSK):
            return None
        return _age(event, as_of)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def freshness_summary(rows, as_of):
    """Distinguish retrieval age from indicative provider clocks."""
    as_of = _timestamp(as_of.isoformat())
    buckets = {}
    for row in rows:
        counts = buckets.setdefault(row["boardid"], Counter())
        try:
            retrieved = _age(_timestamp(row["source_retrieved_at"]), as_of)
        except (KeyError, TypeError, ValueError, OverflowError):
            retrieved = None
        system = _system_age(row.get("system_time_raw"), as_of)
        update = _same_day_update_age(row, as_of) if system is not None else None
        counts["rows"] += 1
        counts["retrieval_" + _state(retrieved)] += 1
        counts["system_clock_scenario_" + _state(system)] += 1
        counts["same_day_update_scenario_" + _state(update)] += 1
        counts["quote_event_UNKNOWN"] += 1
        counts["crossed_quotes"] += "CROSSED_QUOTES" in row["diagnostics"]
    return {
        "as_of": as_of.isoformat(),
        "threshold_seconds": FRESH_LIMIT_SECONDS,
        "clock_scenario": "MSK_assumed_same_calendar_day_not_verified",
        "quote_freshness": "UNKNOWN",
        "executable_price": False,
        "boards": {board: dict(counts) for board, counts in buckets.items()},
    }


def audit_cycle(root, filename, *, as_of=None, at_cycle_end=False):
    """Verify source and stage before reporting age; no network or writes."""
    verified = load_verified_cycle(root, filename)
    if at_cycle_end:
        if as_of is not None:
            raise ValueError("choose a single audit reference time")
        as_of = _timestamp(verified.journal["finished_at"])
    as_of = as_of if as_of is not None else datetime.now(timezone.utc)
    return {
        "storage": verified.measurement,
        "freshness": freshness_summary(verified.stage["rows"], as_of),
    }


def load_authorization(path):
    """Local non-secret evidence of permission for this recurring mode."""
    path = _outside_git(path)
    data = _json_object(_read_report_bytes(path.parent, path.name), allow_bom=True)
    if set(data) != {
        "schema_version",
        "periodic_local_collection_approved",
        "minimum_interval_seconds",
        "evidence",
    }:
        raise ValueError("invalid recurring authorization schema")
    if (
        data["schema_version"] != "iss-recurring-authorization-v1"
        or data["periodic_local_collection_approved"] is not True
        or type(data["minimum_interval_seconds"]) is not int
        or data["minimum_interval_seconds"] != MIN_INTERVAL_SECONDS
        or not isinstance(data["evidence"], str)
        or not data["evidence"].strip()
    ):
        raise ValueError("recurring scope not confirmed")
    return data["evidence"]


def _separate_health_path(root, destination):
    """Keep local writes outside the chosen sync tree, including linked folders."""
    destination = _outside_git(destination)
    for folder in (root, root / "bronze", root / "reports"):
        local = folder.resolve()
        if destination.is_relative_to(local) or local.is_relative_to(destination):
            raise ValueError("health destination must be separate from raw data")
    return destination


def scheduled_tick(
    root, calendar, *, live=False, authorization=None, now=None, health_destination=None
):
    """One tick; no catch-up, no retry and no registration of Windows tasks."""
    if live and now is not None:
        raise ValueError("a reference time is only allowed in offline mode")
    root = _private_root(Path(root))
    if health_destination is not None:
        _separate_health_path(root, health_destination)
    check = readiness(root, calendar, now=now)
    if not live or check["status"] != "READY":
        return check
    if authorization is None:
        raise ValueError("explicit recurring authorization is required")
    evidence = load_authorization(authorization)
    start = _timestamp(check["window_start"])
    deadline = _timestamp(check["window_end"])

    def before_fetch():
        if health_destination is not None:
            _separate_health_path(root, health_destination)
        current = datetime.now(timezone.utc)
        if current < start or deadline - current < MIN_WINDOW_REMAINDER:
            raise ValueError("outside the reviewed collection window")

    path, journal = run_cycle(
        root, evidence, compress_reports=True, before_fetch=before_fetch
    )
    result = {
        "status": journal["status"],
        "journal": path.name,
        "finished_at": journal["finished_at"],
        "coverage": "UNKNOWN",
    }
    if health_destination is not None and journal["status"] == "OBSERVED_PAIR":
        try:
            result["health_export"] = export_health(root, path.name, health_destination)
        except (ValueError, TypeError, OSError, KeyError) as exc:
            result["health_export"] = {"status": "ERROR", "type": type(exc).__name__}
    return result


def export_health(root, filename, destination):
    """Write only operational telemetry to an explicitly chosen folder."""
    root = _private_root(Path(root))
    destination = _separate_health_path(root, destination)
    if not destination.is_dir():
        raise ValueError("health destination must already exist")
    verified = load_verified_cycle(root, filename)
    measured = verified.measurement
    journal = verified.journal
    health = {
        "schema_version": "collector-health-v1",
        "status": "VERIFIED_MEASUREMENT",
        "started_at": _timestamp(journal["started_at"]).isoformat(),
        "finished_at": _timestamp(journal["finished_at"]).isoformat(),
        "duration_seconds": measured["cycle_duration_seconds"],
        "stored_bytes": measured["total_actual_bytes"],
    }
    target = destination / f"collector-health-{journal['slot_utc']}.json"
    if not target.exists():
        _write_json_atomic(target, health)
    saved = _json_object(_read_report_bytes(destination, target.name))
    expected = {**health, "duration_seconds": Decimal(str(health["duration_seconds"]))}
    if (
        saved != expected
        or type(saved["duration_seconds"]) not in (int, Decimal)
        or type(saved["stored_bytes"]) is not int
    ):
        raise ValueError("existing health export differs")
    return {"path": str(target), "status": "LOCAL_HEALTH_EXPORTED"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("audit")
    audit.add_argument("--root", required=True, type=Path)
    audit.add_argument("--journal", required=True)
    time_group = audit.add_mutually_exclusive_group()
    time_group.add_argument("--as-of")
    time_group.add_argument("--at-cycle-end", action="store_true")
    tick = sub.add_parser("tick")
    tick.add_argument("--root", required=True, type=Path)
    tick.add_argument("--calendar", required=True, type=Path)
    tick.add_argument("--authorization", type=Path)
    tick.add_argument("--live", action="store_true")
    tick.add_argument("--health-destination", type=Path)
    tick.add_argument("--record-status", action="store_true")
    health = sub.add_parser("health")
    health.add_argument("--root", required=True, type=Path)
    health.add_argument("--journal", required=True)
    health.add_argument("--destination", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "audit":
        at = _timestamp(args.as_of) if args.as_of else None
        result = audit_cycle(
            args.root, args.journal, as_of=at, at_cycle_end=args.at_cycle_end
        )
    elif args.command == "tick":
        try:
            result = scheduled_tick(
                args.root,
                args.calendar,
                live=args.live,
                authorization=args.authorization,
                health_destination=args.health_destination,
            )
        except (ValueError, TypeError, OSError, KeyError) as exc:
            result = {"status": "BLOCKED", "error_type": type(exc).__name__}
        if args.record_status:
            # A blocked tick must not leak its diagnostic file to the sync folder.
            try:
                root = _private_root(args.root)
                if args.health_destination is not None:
                    _separate_health_path(root, args.health_destination)
                folder = root / "reports"
                if not folder.is_dir():
                    raise ValueError("report directory missing")
                _write_json_atomic(
                    folder / "scheduler-status.json",
                    {**result, "recorded_at": datetime.now(timezone.utc).isoformat()},
                )
            except (ValueError, OSError) as exc:
                result["status_record_error"] = type(exc).__name__
    else:
        result = export_health(args.root, args.journal, args.destination)
    print(json.dumps(result, indent=2))
    if (
        "status_record_error" in result
        or result.get("health_export", {}).get("status") == "ERROR"
    ):
        return 1
    return 1 if result.get("status") in ("BLOCKED", "PARTIAL_OR_FAILED") else 0


if __name__ == "__main__":
    raise SystemExit(main())
