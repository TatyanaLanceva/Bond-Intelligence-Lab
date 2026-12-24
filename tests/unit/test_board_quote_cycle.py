"""Offline integration of a bounded collection cycle with real Bronze storage."""

import json
from datetime import datetime, timezone

import pytest

from examples import board_quote_cycle as cycle
from examples.board_quote_pilot import run_board

NOW = datetime(2026, 1, 3, 10, 7, tzinfo=timezone.utc)


def collector(calls, *, fail=None):
    def collect(root, board, evidence):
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

        return run_board(root, board, evidence, transport_factory=Transport)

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
