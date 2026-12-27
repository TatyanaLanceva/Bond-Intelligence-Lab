"""Offline integration of a bounded collection cycle with real Bronze storage."""

import json
import sys
from datetime import datetime, timedelta, timezone
from itertools import count
from types import SimpleNamespace

import pytest

from examples import board_quote_cycle as cycle
from examples import board_quote_operations as ops
from examples import board_quote_pilot as pilot
from examples import board_quote_storage_audit as storage
from examples import bond_price_monitor as prices
from examples.board_quote_pilot import run_board
from examples.board_quote_storage_audit import measure_cycle
from examples.bond_data_collector import _read_report_bytes, _write_json_atomic

NOW = datetime(2026, 1, 3, 10, 7, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def sufficient_disk(monkeypatch):
    monkeypatch.setattr(cycle, "disk_usage", lambda _: SimpleNamespace(free=2**40))


@pytest.fixture(autouse=True)
def cycle_clock(monkeypatch):
    ticks = count(1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return (NOW + timedelta(microseconds=next(ticks))).astimezone(tz)

    monkeypatch.setattr(pilot, "datetime", Clock)
    monkeypatch.setattr(cycle, "datetime", Clock)


def collector(calls, *, fail=None):
    def collect(root, board, evidence, *, compress_report=False):
        calls.append(board)
        if board == fail:
            raise TimeoutError("synthetic transport error")

        class Transport:
            def __init__(self, endpoint, *, permission, policy):
                assert permission.endpoint == endpoint
                assert permission.evidence == "fixture"
                assert policy.max_attempts == 1

            def fetch_current(self):
                return json.dumps(
                    {
                        "securities": {
                            "columns": ["SECID", "BOARDID", "ISIN"],
                            "data": [[board + "X", board, board + "SYNTH"]],
                        },
                        "marketdata": {
                            "columns": ["SECID", "BOARDID", "LAST"],
                            "data": [[board + "X", board, 99.25]],
                        },
                    }
                ).encode()

        return run_board(
            root,
            board,
            evidence,
            transport_factory=Transport,
            compress_report=compress_report,
        )

    return collect


def test_cycle_saves_verified_pair_and_prevents_repeat(tmp_path):
    calls = []
    pauses = []
    target, journal = cycle.run_cycle(
        tmp_path, "fixture", collect=collector(calls), pause=pauses.append, now=NOW
    )
    assert calls == ["TQOB", "TQCB"]
    assert pauses == [1]
    assert journal["status"] == "OBSERVED_PAIR"
    assert journal["slot_utc"] == "20260103T1000Z"
    assert journal["summary"]["rows"] == 2
    assert journal["coverage"] == "UNKNOWN"
    assert journal["executable_price"] is False
    assert json.loads(target.read_text()) == journal
    stage = json.loads((target.parent / journal["stage"]).read_text())
    assert all(row["purchase_admitted"] is False for row in stage["rows"])
    assert not (target.parent / "collection-cycle.lock").exists()
    with pytest.raises(ValueError, match="already attempted"):
        cycle.run_cycle(
            tmp_path, "fixture", collect=collector(calls), pause=pauses.append, now=NOW
        )
    assert calls == ["TQOB", "TQCB"]


def test_price_monitor_consumes_only_verified_cycles(tmp_path, capsys):
    target, journal = cycle.run_cycle(
        tmp_path, "fixture", collect=collector([]), pause=lambda _: None, now=NOW
    )
    args = ["--root", str(tmp_path), "--journal", target.name]
    assert prices.main(args) == 0
    rows = json.loads(capsys.readouterr().out)["rows"]
    assert {row["boardid"] for row in rows} == set(pilot.BOARDS)
    assert all(row["day_low"] is None for row in rows)
    stage = target.parent / journal["stage"]
    data = json.loads(stage.read_text())
    data["rows"][0]["low_raw"] = data["rows"][0]["last_raw"]
    _write_json_atomic(stage, data)
    with pytest.raises(SystemExit):
        prices.main(args)
    assert not capsys.readouterr().out


@pytest.mark.parametrize("failed_board", ["TQOB", "TQCB"])
def test_failed_board_does_not_discard_success(tmp_path, failed_board):
    calls = []
    target, journal = cycle.run_cycle(
        tmp_path,
        "fixture",
        collect=collector(calls, fail=failed_board),
        pause=lambda _: None,
        now=NOW,
    )
    assert calls == ["TQOB", "TQCB"]
    assert journal["status"] == "PARTIAL_OR_FAILED"
    assert journal["stage"] is None
    assert journal["boards"][failed_board]["error_type"] == "TimeoutError"
    assert len(list((tmp_path / "bronze").glob("*.zip"))) == 1
    assert not list(target.parent.glob("cycle-stage-*.json"))


def test_existing_lock_blocks_requests(tmp_path):
    folder = tmp_path / "reports"
    folder.mkdir()
    lock = folder / "collection-cycle.lock"
    lock.write_text("existing lock")
    calls = []
    with pytest.raises(FileExistsError):
        cycle.run_cycle(tmp_path, "fixture", collect=collector(calls), now=NOW)
    assert lock.read_text() == "existing lock"
    assert calls == []


def test_permission_required(tmp_path):
    calls = []
    with pytest.raises(ValueError, match="permission"):
        cycle.run_cycle(tmp_path, "", collect=collector(calls), now=NOW)
    assert calls == []


def prior_cycle(root, *, status="OBSERVED_PAIR", finished=None):
    folder = root / "reports"
    folder.mkdir(exist_ok=True)
    data = {
        "schema_version": "iss-board-cycle-v1",
        "slot_utc": "20260103T0945Z",
        "status": status,
        "started_at": (NOW - timedelta(minutes=20)).isoformat(),
        "finished_at": (finished or NOW - timedelta(seconds=1)).isoformat(),
    }
    (folder / "cycle-20260103T0945Z.json").write_text(json.dumps(data))


def test_low_disk_blocks_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(cycle, "disk_usage", lambda _: SimpleNamespace(free=0))
    calls = []
    with pytest.raises(ValueError, match="free disk"):
        cycle.run_cycle(tmp_path, "fixture", collect=collector(calls), now=NOW)
    assert calls == []


@pytest.mark.parametrize("seconds", [1, 899])
def test_interval_blocks_request_across_slots(tmp_path, seconds):
    prior_cycle(tmp_path, finished=NOW - timedelta(seconds=seconds))
    calls = []
    with pytest.raises(ValueError, match="interval"):
        cycle.run_cycle(tmp_path, "fixture", collect=collector(calls), now=NOW)
    assert calls == []


def test_unfinished_cycle_blocks_requests(tmp_path):
    prior_cycle(tmp_path, status="STARTED")
    calls = []
    with pytest.raises(ValueError, match="manual recovery"):
        cycle.run_cycle(tmp_path, "fixture", collect=collector(calls), now=NOW)
    assert calls == []


def test_board_skew_preserves_archives_without_stage(tmp_path, monkeypatch):
    actual_loader = cycle.load_verified_report

    def loader(root, filename, board):
        report = actual_loader(root, filename, board)
        stamp = NOW - timedelta(seconds=121) if board == "TQOB" else NOW
        return {**report, "retrieved_at": stamp.isoformat()}

    monkeypatch.setattr(cycle, "load_verified_report", loader)
    calls = []
    target, journal = cycle.run_cycle(
        tmp_path,
        "fixture",
        collect=collector(calls),
        pause=lambda _: None,
        now=NOW - timedelta(seconds=122),
    )
    assert journal["status"] == "PARTIAL_OR_FAILED"
    assert journal["stage_error_reason"] == "BOARD_RETRIEVAL_SKEW"
    assert journal["board_retrieval_skew_seconds"] == 121
    assert journal["stage"] is None
    assert len(list((tmp_path / "bronze").glob("*.zip"))) == 2
    assert not list(target.parent.glob("cycle-stage-*.json"))


def test_storage_audit_verifies_and_never_rewrites(tmp_path):
    target, journal = cycle.run_cycle(
        tmp_path, "fixture", collect=collector([]), pause=lambda _: None, now=NOW
    )
    assert 0 < journal["board_retrieval_skew_seconds"] < 1
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = measure_cycle(tmp_path, target.name)
    assert result["status"] == "VERIFIED_MEASUREMENT"
    assert result["total_actual_bytes"] == sum(map(len, before.values()))
    assert result["bronze_actual_bytes"] > 0
    assert result["derived_gzip_candidate_bytes"] > 0
    raw_size = journal["boards"]["TQOB"]["response_bytes"]
    assert result["boards"]["TQOB"]["raw_response_bytes"] == raw_size
    assert result["coverage"] == "UNKNOWN"
    audit = ops.audit_cycle(tmp_path, target.name, at_cycle_end=True)
    assert audit["freshness"]["as_of"] == journal["finished_at"]
    assert audit["freshness"]["quote_freshness"] == "UNKNOWN"
    assert audit["freshness"]["executable_price"] is False
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_capacity_cli_uses_verified_count_only(tmp_path, monkeypatch, capsys):
    target, journal = cycle.run_cycle(
        tmp_path,
        "fixture",
        collect=collector([]),
        pause=lambda _: None,
        now=NOW,
        compress_reports=True,
    )
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "storage",
            "--root",
            str(tmp_path),
            "--journal",
            target.name,
            "--capacity",
            "250",
            "32",
            "1024",
        ],
    )
    assert storage.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "status": "CAPACITY_ESTIMATE",
        "observed_board_security_pairs": 2,
        "coverage": "UNKNOWN",
        "assumptions": {
            "collection_days": 250,
            "cycles_per_day": 32,
            "bytes_per_row": 1024,
            "includes_indexes_and_backups": False,
        },
        "daily_plus_latest": {
            "retained_rows": 502,
            "estimated_bytes": 514048,
            "row_writes_per_day": 66,
        },
        "all_cycles": {
            "retained_rows": 16000,
            "estimated_bytes": 16384000,
            "row_writes_per_day": 64,
        },
    }
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    journal["summary"]["rows"] += 1
    target.write_text(json.dumps(journal))
    with pytest.raises(ValueError, match="stage differs"):
        storage.main()
    assert not capsys.readouterr().out


@pytest.mark.parametrize("assumptions", [(0, 1, 1), (1, 0, 1), (1, 97, 1), (1, 1, -1)])
def test_capacity_rejects_invalid_assumptions(assumptions):
    with pytest.raises(ValueError):
        storage.estimate_capacity(storage.VerifiedCycle({}, {}, {}), *assumptions)


def test_storage_audit_rejects_modified_stage(tmp_path):
    target, journal = cycle.run_cycle(
        tmp_path, "fixture", collect=collector([]), pause=lambda _: None, now=NOW
    )
    stage = target.parent / journal["stage"]
    data = json.loads(stage.read_text())
    data["rows"][0]["purchase_admitted"] = True
    stage.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="stage differs"):
        measure_cycle(tmp_path, target.name)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("started_at", (NOW - timedelta(hours=1)).isoformat(), "slot"),
        ("finished_at", NOW.isoformat(), "chronology"),
        ("board_retrieval_skew_seconds", 1, "skew"),
        ("board_retrieval_skew_seconds", False, "skew"),
        ("executable_price", True, "observation flags"),
    ],
)
def test_invalid_journal_blocks_measurement_and_health(tmp_path, field, value, error):
    root = tmp_path / "private"
    dest = tmp_path / "health"
    dest.mkdir()
    target, journal = cycle.run_cycle(
        root, "fixture", collect=collector([]), pause=lambda _: None, now=NOW
    )
    target.write_text(json.dumps({**journal, field: value}))
    with pytest.raises(ValueError, match=error):
        ops.audit_cycle(root, target.name, at_cycle_end=True)
    with pytest.raises(ValueError, match=error):
        ops.export_health(root, target.name, dest)
    assert not list(dest.iterdir())


def test_board_retrieval_order_is_checked():
    finish = NOW + timedelta(seconds=1)
    with pytest.raises(ValueError, match="chronology"):
        cycle.board_skew(
            [{"retrieved_at": t.isoformat()} for t in (finish, NOW)], NOW, finish
        )


def test_compressed_cycle_is_verified_without_rewriting(tmp_path):
    target, journal = cycle.run_cycle(
        tmp_path,
        "fixture",
        collect=collector([]),
        pause=lambda _: None,
        now=NOW,
        compress_reports=True,
    )
    assert journal["status"] == "OBSERVED_PAIR"
    assert target.suffix == ".json"
    assert journal["stage"].endswith(".json.gz")
    entries = journal["boards"].values()
    assert all(entry["report"].endswith(".json.gz") for entry in entries)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = measure_cycle(tmp_path, target.name)
    assert result["status"] == "VERIFIED_MEASUREMENT"
    assert result["total_actual_bytes"] == sum(map(len, before.values()))
    assert result["stage"]["actual_bytes"] < result["stage"]["decoded_bytes"]
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    # The first v1 journals did not include this optional diagnostic.
    journal.pop("board_retrieval_skew_seconds")
    target.write_text(json.dumps(journal))
    assert measure_cycle(tmp_path, target.name)["status"] == "VERIFIED_MEASUREMENT"


def test_compressed_report_matches_plain_json(tmp_path):
    data = {"rows": ["synthetic"] * 100}
    _write_json_atomic(tmp_path / "plain.json", data)
    _write_json_atomic(tmp_path / "compressed.json.gz", data)
    assert _read_report_bytes(tmp_path, "plain.json") == _read_report_bytes(
        tmp_path, "compressed.json.gz"
    )


def test_compressed_reader_blocks_oversized_decoded_report(tmp_path, monkeypatch):
    from examples import bond_data_collector

    _write_json_atomic(tmp_path / "big.json.gz", {"rows": ["x" * 10000]})
    monkeypatch.setattr(bond_data_collector, "_MAX_REPORT_BYTES", 1000)
    with pytest.raises(ValueError, match="decoded size"):
        _read_report_bytes(tmp_path, "big.json.gz")
