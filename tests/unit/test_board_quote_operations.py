"""Tests for operational diagnostics, authorization and telemetry isolation."""

import json
import sys
from datetime import datetime, timedelta, timezone

import pytest

from examples import board_quote_operations as ops
from examples.board_quote_storage_audit import VerifiedCycle

NOW = datetime(2030, 1, 5, 10, tzinfo=timezone.utc)


def row(**overrides):
    return {
        "boardid": "TQOB",
        "source_retrieved_at": "2030-01-05T09:59:00+00:00",
        "system_time_raw": "2030-01-05 12:59:00",
        "update_time_raw": "12:44:00",
        "diagnostics": [],
        **overrides,
    }


def test_freshness_is_not_inferred_from_retrieval():
    rows = [
        row(),
        row(update_time_raw="12:00:00", diagnostics=["CROSSED_QUOTES"]),
        row(update_time_raw="23:59:00"),
        row(source_retrieved_at="2030-01-05T10:01:00+00:00"),
    ]
    report = ops.freshness_summary(rows, NOW)
    counts = report["boards"]["TQOB"]
    assert counts["retrieval_FRESH"] == 3
    assert counts["retrieval_UNKNOWN"] == 1
    assert counts["same_day_update_scenario_FRESH"] == 2
    assert counts["same_day_update_scenario_STALE"] == 1
    assert counts["same_day_update_scenario_UNKNOWN"] == 1
    assert counts["quote_event_UNKNOWN"] == 4
    assert counts["crossed_quotes"] == 1
    assert report["quote_freshness"] == "UNKNOWN"
    assert report["executable_price"] is False


def test_tick_dry_run_never_collects(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "readiness", lambda *a, **k: {"status": "READY"})

    def unexpected(*args, **kwargs):
        pytest.fail("dry run must not collect")

    monkeypatch.setattr(ops, "run_cycle", unexpected)
    assert ops.scheduled_tick(tmp_path, "fixture")["status"] == "READY"
    with pytest.raises(ValueError, match="authorization"):
        ops.scheduled_tick(tmp_path, "fixture", live=True)
    with pytest.raises(ValueError, match="offline"):
        ops.scheduled_tick(tmp_path, "fixture", live=True, now=NOW)


def test_future_system_time_cannot_confirm_update_age():
    rows = [row(system_time_raw="2030-01-05 13:01:00")]
    counts = ops.freshness_summary(rows, NOW)["boards"]["TQOB"]
    assert counts["system_clock_scenario_UNKNOWN"] == 1
    assert counts["same_day_update_scenario_UNKNOWN"] == 1


def test_closed_calendar_never_collects(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "readiness", lambda *a, **k: {"status": "NOT_DUE"})

    def unexpected(*args, **kwargs):
        pytest.fail("closed calendar must not collect")

    monkeypatch.setattr(ops, "run_cycle", unexpected)
    result = ops.scheduled_tick(tmp_path, "fixture", live=True)
    assert result["status"] == "NOT_DUE"


@pytest.mark.parametrize("layout", ["same", "inner", "outer", "git"])
def test_unsafe_destination_stops_tick_before_local_or_network_io(
    tmp_path, monkeypatch, capsys, layout
):
    root = tmp_path / "archive"
    reports = root / "reports"
    reports.mkdir(parents=True)
    dest = {
        "same": root,
        "inner": root / "health",
        "outer": tmp_path,
        "git": tmp_path / "checkout",
    }[layout]
    dest.mkdir(exist_ok=True)
    if layout == "git":
        (dest / ".git").mkdir()

    def unexpected(*args, **kwargs):
        pytest.fail("invalid storage layout should block before collection")

    monkeypatch.setattr(ops, "readiness", unexpected)
    monkeypatch.setattr(ops, "run_cycle", unexpected)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "ops",
            "tick",
            "--root",
            str(root),
            "--calendar",
            "calendar",
            "--live",
            "--record-status",
            "--health-destination",
            str(dest),
        ],
    )
    assert ops.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "BLOCKED"
    assert result["status_record_error"] == "ValueError"
    assert not list(reports.iterdir())
    assert not (root / "bronze").exists()


@pytest.mark.parametrize("subdir", ["bronze", "reports"])
def test_linked_archive_subfolder_cannot_point_into_sync(
    tmp_path, subdir, link_directory
):
    root = tmp_path / "archive"
    dest = tmp_path / "sync"
    linked = dest / "private"
    root.mkdir()
    linked.mkdir(parents=True)
    link_directory(root / subdir, linked)
    with pytest.raises(ValueError, match="separate"):
        ops.scheduled_tick(root, "unused", health_destination=dest)
    with pytest.raises(ValueError, match="separate"):
        ops.export_health(root, "unused", dest)
    assert not list(linked.iterdir())


def authorization():
    return {
        "schema_version": "iss-recurring-authorization-v1",
        "periodic_local_collection_approved": True,
        "minimum_interval_seconds": 900,
        "evidence": "synthetic permission scope",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"periodic_local_collection_approved": False},
        {"minimum_interval_seconds": 60},
        {"evidence": ""},
    ],
)
def test_authorization_rejects_unconfirmed_scope(tmp_path, change):
    path = tmp_path / "permission.json"
    path.write_text(json.dumps({**authorization(), **change}))
    with pytest.raises(ValueError, match="scope"):
        ops.load_authorization(path)


def test_duplicate_approval_must_not_enable_collection(tmp_path):
    path = tmp_path / "permission.json"
    path.write_text(
        '{"periodic_local_collection_approved":false,' + json.dumps(authorization())[1:]
    )
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        ops.load_authorization(path)


def test_authorization_from_windows_powershell_utf8(tmp_path):
    path = tmp_path / "permission.json"
    path.write_text(json.dumps(authorization()), encoding="utf-8-sig")
    assert ops.load_authorization(path) == authorization()["evidence"]


def test_live_tick_requires_permission_and_compression(tmp_path, monkeypatch):
    path = tmp_path / "permission.json"
    path.write_text(json.dumps(authorization()))
    check = {
        "status": "READY",
        "window_start": NOW.isoformat(),
        "window_end": (NOW + timedelta(minutes=5)).isoformat(),
    }
    monkeypatch.setattr(ops, "readiness", lambda *a, **k: check)

    class Clock(datetime):
        current = NOW

        @classmethod
        def now(cls, tz):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(ops, "datetime", Clock)

    def fake(root, evidence, *, compress_reports, before_fetch):
        assert evidence == authorization()["evidence"]
        assert compress_reports is True
        before_fetch()
        Clock.current = NOW - timedelta(seconds=1)
        with pytest.raises(ValueError, match="window"):
            before_fetch()
        Clock.current = NOW + timedelta(minutes=3)
        before_fetch()
        Clock.current += timedelta(microseconds=1)
        with pytest.raises(ValueError, match="window"):
            before_fetch()
        return root / "cycle.json", {
            "status": "OBSERVED_PAIR",
            "finished_at": NOW.isoformat(),
        }

    monkeypatch.setattr(ops, "run_cycle", fake)
    result = ops.scheduled_tick(tmp_path, "fixture", live=True, authorization=path)
    assert result["status"] == "OBSERVED_PAIR"


def test_health_export_is_allowlisted_and_idempotent(tmp_path, monkeypatch):
    root = tmp_path / "private"
    folder = root / "reports"
    folder.mkdir(parents=True)
    dest = tmp_path / "health"
    dest.mkdir()
    filename = "cycle-20300105T1000Z.json"
    verified = VerifiedCycle(
        journal={
            "slot_utc": "20300105T1000Z",
            "started_at": NOW.isoformat(),
            "finished_at": (NOW + timedelta(seconds=1)).isoformat(),
            "boards": {"TQOB": "private"},
        },
        stage={"rows": []},
        measurement={
            "cycle_duration_seconds": 1.0,
            "total_actual_bytes": 100,
            "rows": ["private"],
        },
    )
    # No journal or stage on disk: a second, unverified read would fail.
    monkeypatch.setattr(ops, "load_verified_cycle", lambda *a: verified)
    audit = ops.audit_cycle(root, filename, at_cycle_end=True)
    assert audit["freshness"]["as_of"] == verified.journal["finished_at"]
    assert audit["storage"] == verified.measurement
    result = ops.export_health(root, filename, dest)
    assert result["status"] == "LOCAL_HEALTH_EXPORTED"
    assert ops.export_health(root, filename, dest) == result
    assert len(list(dest.iterdir())) == 1
    health = json.loads(next(dest.iterdir()).read_text())
    assert set(health) == {
        "schema_version",
        "status",
        "started_at",
        "finished_at",
        "duration_seconds",
        "stored_bytes",
    }
    with pytest.raises(ValueError, match="separate"):
        ops.export_health(root, filename, folder)
    target = next(dest.iterdir())
    duplicate = '{"status":"extra",' + json.dumps(health)[1:]
    target.write_text(duplicate)
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        ops.export_health(root, filename, dest)
    assert target.read_text() == duplicate


def test_failed_health_export_reports_failure_without_losing_pair(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(
        ops,
        "scheduled_tick",
        lambda *a, **k: {
            "status": "OBSERVED_PAIR",
            "health_export": {"status": "ERROR", "type": "OSError"},
        },
    )
    monkeypatch.setattr(
        sys, "argv", ["ops", "tick", "--root", str(tmp_path), "--calendar", "calendar"]
    )
    assert ops.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "OBSERVED_PAIR"
    assert result["health_export"]["status"] == "ERROR"
