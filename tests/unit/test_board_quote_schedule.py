"""Synthetic tests for offline scheduling readiness."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from examples import board_quote_cycle as cycle
from examples.board_quote_schedule import load_calendar, readiness

NOW = datetime(2030, 1, 5, 10, tzinfo=timezone.utc)


@pytest.fixture
def local_setup(tmp_path, monkeypatch):
    folder = tmp_path / "reports"
    folder.mkdir()
    monkeypatch.setattr(cycle, "disk_usage", lambda _: SimpleNamespace(free=2**40))
    path = tmp_path / "calendar.json"
    data = {
        "schema_version": "iss-collection-calendar-v1",
        "source": "synthetic",
        "windows": [
            {
                "start": "2030-01-05T12:00:00+03:00",
                "end": "2030-01-05T14:00:00+03:00",
            }
        ],
    }
    path.write_text(json.dumps(data))
    return folder, path, data


def test_explicit_weekend_window_ready_without_writes(tmp_path, local_setup):
    _, path, _ = local_setup
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = readiness(tmp_path, path, now=NOW)
    assert result["status"] == "READY"
    assert result["window_start"] == "2030-01-05T09:00:00+00:00"
    assert result["window_end"] == "2030-01-05T11:00:00+00:00"
    assert result["network_requests"] == 0
    assert result["schedule_installed"] is False
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_unlisted_date_is_not_due(tmp_path, local_setup):
    _, path, _ = local_setup
    now = datetime(2030, 1, 7, 10, tzinfo=timezone.utc)
    result = readiness(tmp_path, path, now=now)
    assert result["reason"] == "OUTSIDE_REVIEWED_WINDOWS"
    assert result["next_window_start"] is None


def test_near_end_of_window(tmp_path, local_setup):
    _, path, _ = local_setup
    now = datetime(2030, 1, 5, 10, 59, tzinfo=timezone.utc)
    result = readiness(tmp_path, path, now=now)
    assert result["reason"] == "WINDOW_END_TOO_CLOSE"


def test_lock_blocks_readiness(tmp_path, local_setup):
    folder, path, _ = local_setup
    (folder / "collection-cycle.lock").write_text("active")
    assert readiness(tmp_path, path, now=NOW)["reason"] == "COLLECTION_LOCK_PRESENT"


def test_attempted_slot_not_due(tmp_path, local_setup):
    folder, path, _ = local_setup
    (folder / "cycle-20300105T1000Z.json").write_text("{}")
    assert readiness(tmp_path, path, now=NOW)["reason"] == "SLOT_ALREADY_ATTEMPTED"


def test_previous_interval_reuses_cycle_preflight(tmp_path, local_setup):
    folder, path, _ = local_setup
    previous = {
        "schema_version": "iss-board-cycle-v1",
        "slot_utc": "20300105T0945Z",
        "status": "OBSERVED_PAIR",
        "started_at": "2030-01-05T09:45:00+00:00",
        "finished_at": "2030-01-05T09:45:30+00:00",
    }
    (folder / "cycle-20300105T0945Z.json").write_text(json.dumps(previous))
    result = readiness(tmp_path, path, now=NOW)
    assert result["status"] == "BLOCKED"
    assert "minimum interval" in result["detail"]


def test_corrupt_previous_journal_blocks_readiness(tmp_path, local_setup):
    folder, path, _ = local_setup
    previous = folder / "cycle-20300105T0945Z.json"
    previous.write_text("[]")
    assert readiness(tmp_path, path, now=NOW)["status"] == "BLOCKED"
    previous.write_text(
        json.dumps(
            {
                "schema_version": "iss-board-cycle-v1",
                "slot_utc": "20300105T0945Z",
                "status": "OBSERVED_PAIR",
                "started_at": "2030-01-05T08:00:00+00:00",
                "finished_at": "2030-01-05T08:02:00+00:00",
            }
        )
    )
    result = readiness(tmp_path, path, now=NOW)
    assert result["status"] == "BLOCKED"
    assert "slot" in result["detail"]


def test_calendar_rejects_duplicate_fields_and_git_paths(tmp_path, local_setup):
    _, path, data = local_setup
    path.write_text('{"windows":[],' + json.dumps(data)[1:])
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        load_calendar(path)
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError, match="outside all Git"):
        load_calendar(path)


def test_calendar_from_windows_powershell_utf8(local_setup):
    _, path, data = local_setup
    expected = load_calendar(path)
    path.write_text(json.dumps(data), encoding="utf-8-sig")
    assert load_calendar(path) == expected


@pytest.mark.parametrize(
    "change",
    [
        {"start": "2030-01-05T12:00:00"},
        {"end": "2030-01-05T11:00:00+03:00"},
        {"end": "2030-01-07T12:00:00+03:00"},
    ],
)
def test_invalid_window_rejected(local_setup, change):
    _, path, data = local_setup
    data["windows"][0].update(change)
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_calendar(path)


def test_overlapping_windows_rejected(local_setup):
    _, path, data = local_setup
    data["windows"].append(dict(data["windows"][0]))
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="overlap"):
        load_calendar(path)


@pytest.mark.parametrize("ext", [".json", ".json.gz"])
def test_existing_stage_blocks_readiness(tmp_path, local_setup, ext):
    folder, path, _ = local_setup
    (folder / f"cycle-stage-20300105T1000Z{ext}").write_text("existing")
    result = readiness(tmp_path, path, now=NOW)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "STAGE_ALREADY_EXISTS"
