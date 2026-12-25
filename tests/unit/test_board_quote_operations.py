"""Tests for operational diagnostics, authorization and telemetry isolation."""

import json
from datetime import datetime, timezone

import pytest

from examples import board_quote_operations as ops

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


def test_closed_calendar_never_collects(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "readiness", lambda *a, **k: {"status": "NOT_DUE"})

    def unexpected(*args, **kwargs):
        pytest.fail("closed calendar must not collect")

    monkeypatch.setattr(ops, "run_cycle", unexpected)
    result = ops.scheduled_tick(tmp_path, "fixture", live=True)
    assert result["status"] == "NOT_DUE"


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


def test_live_tick_requires_permission_and_compression(tmp_path, monkeypatch):
    path = tmp_path / "permission.json"
    path.write_text(json.dumps(authorization()))
    check = {
        "status": "READY",
        "window_end": "2099-01-01T10:00:00+00:00",
    }
    monkeypatch.setattr(ops, "readiness", lambda *a, **k: check)

    def fake(root, evidence, *, compress_reports, before_fetch):
        assert evidence == authorization()["evidence"]
        assert compress_reports is True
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
    (folder / filename).write_text(
        json.dumps(
            {
                "slot_utc": "20300105T1000Z",
                "started_at": NOW.isoformat(),
                "finished_at": NOW.isoformat(),
                "boards": {"TQOB": "synthetic market data not to export"},
            }
        )
    )
    monkeypatch.setattr(
        ops,
        "measure_cycle",
        lambda *a: {
            "cycle_duration_seconds": 1.0,
            "total_actual_bytes": 100,
            "rows": ["synthetic market data not to export"],
        },
    )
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
