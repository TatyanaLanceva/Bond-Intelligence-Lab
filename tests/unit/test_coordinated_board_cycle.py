"""Offline end-to-end coordination with the existing synthetic Bronze cycle."""

import json
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import count
from types import SimpleNamespace

import pytest

from bond_intelligence.infrastructure.market_data.collection_client import (
    CollectionClient,
    CoordinatorError,
    CyclePermit,
)
from bond_intelligence.infrastructure.market_data.collection_service import (
    CollectionService,
)
from bond_intelligence.infrastructure.market_data.collection_state import (
    MIN_INTERVAL,
    CollectionState,
    initialize,
)
from examples import board_quote_cycle as cycle
from examples import board_quote_pilot as pilot
from examples import coordinated_board_cycle as coordinated
from tests.unit.test_board_quote_cycle import NOW, collector

TOKENS = {"windows": "1" * 64, "cloud": "2" * 64, "operator": "3" * 64}
DIGESTS = {
    role: sha256(value.encode("ascii")).hexdigest() for role, value in TOKENS.items()
}


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    ticks = count(1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return (NOW + timedelta(microseconds=next(ticks))).astimezone(tz)

    monkeypatch.setattr(cycle, "datetime", Clock)
    monkeypatch.setattr(pilot, "datetime", Clock)
    monkeypatch.setattr(cycle, "disk_usage", lambda _: SimpleNamespace(free=2**40))
    path = tmp_path / "coordinator.sqlite"
    root = tmp_path / "archive"
    initialize(path, site="windows", now=NOW - MIN_INTERVAL, evidence="a" * 64)
    state = CollectionState(path)
    settings = {"now": NOW, "lose": None}
    api = CollectionService(
        state,
        credential_digests=DIGESTS,
        window_guard=lambda now: True,
        clock=lambda: settings["now"],
    )
    operations = []
    calls = []

    def send(body):
        op = json.loads(body)["op"]
        operations.append(op)
        response = api.dispatch(f"Bearer {TOKENS['windows']}", body)
        if settings["lose"] == op:
            raise TimeoutError("synthetic response loss after commit")
        return response

    def run(*, fail=None, check_window=lambda now: True):
        return coordinated.coordinated_cycle(
            root,
            "fixture",
            client=CollectionClient(send),
            collect=collector(calls, fail=fail),
            check_window=check_window,
            clock=lambda: NOW,
            pause=lambda _: None,
        )

    return SimpleNamespace(
        run=run,
        state=state,
        root=root,
        settings=settings,
        calls=calls,
        operations=operations,
    )


def test_success_closes_only_verified_pair(scenario):
    target, journal = scenario.run()
    assert journal["status"] == "OBSERVED_PAIR"
    assert scenario.calls == ["TQOB", "TQCB"]
    assert scenario.operations == [
        "start",
        "reserve",
        "complete",
        "reserve",
        "complete",
        "finish",
    ]
    assert scenario.state.status()["active_slot"] is None
    assert len(list((scenario.root / "bronze").glob("*.zip"))) == 2
    assert target.is_file()


@pytest.mark.parametrize(
    ("op", "calls", "requests", "active"),
    [
        ("start", [], {}, True),
        ("reserve", [], {"TQOB": None}, True),
        ("complete", ["TQOB"], {"TQOB": "OBSERVED"}, True),
        ("finish", ["TQOB", "TQCB"], {}, False),
    ],
)
def test_response_loss_never_replays_or_continues(
    scenario, op, calls, requests, active
):
    scenario.settings["lose"] = op
    with pytest.raises(CoordinatorError):
        scenario.run()
    assert scenario.calls == calls
    assert scenario.operations.count(op) == 1
    status = scenario.state.status()
    assert (status["active_slot"] is not None) is active
    assert status["requests"] == requests


def test_local_and_server_slots_must_match(scenario):
    scenario.settings["now"] += timedelta(minutes=15)
    with pytest.raises(CoordinatorError, match="slots differ"):
        scenario.run()
    assert scenario.operations == ["start"]
    assert scenario.calls == []
    assert scenario.state.status()["active_slot"] is not None


def test_window_closing_after_reservation_stops_fetch(scenario):
    allowed = iter([True, False])
    with pytest.raises(CoordinatorError):
        scenario.run(check_window=lambda now: next(allowed))
    assert scenario.operations == ["start", "reserve"]
    assert scenario.calls == []
    assert scenario.state.status()["requests"] == {"TQOB": None}


def test_closed_local_window_does_not_reserve(scenario):
    with pytest.raises(CoordinatorError, match="window is closed"):
        scenario.run(check_window=lambda now: False)
    assert scenario.operations == scenario.calls == []
    assert scenario.state.status()["active_slot"] is None


def test_second_board_failure_preserves_first_archive(scenario):
    with pytest.raises(CoordinatorError):
        scenario.run(fail="TQCB")
    assert scenario.calls == ["TQOB", "TQCB"]
    assert scenario.state.status()["requests"] == {"TQOB": "OBSERVED", "TQCB": None}
    assert "finish" not in scenario.operations
    assert len(list((scenario.root / "bronze").glob("*.zip"))) == 1


def test_pair_audit_failure_never_finishes(scenario, monkeypatch):
    def fail(*args):
        raise ValueError("synthetic stage mismatch")

    monkeypatch.setattr(coordinated, "load_verified_cycle", fail)
    with pytest.raises(ValueError, match="stage mismatch"):
        scenario.run()
    assert scenario.state.status()["requests"] == {
        "TQOB": "OBSERVED",
        "TQCB": "OBSERVED",
    }
    assert "finish" not in scenario.operations


@pytest.mark.parametrize(
    "reply",
    [
        (503, {"error": "UNKNOWN"}),
        (200, {"token": "a" * 32}),
        (200, {"token": "a" * 32, "slot": "not-a-slot"}),
        (200, {"token": True, "slot": "20260103T1000Z"}),
        (200, {"token": "a" * 32, "slot": "20260103T1000Z", "extra": True}),
    ],
)
def test_client_rejects_malformed_permits_without_retry(reply):
    calls = []

    def send(body):
        calls.append(body)
        return reply

    with pytest.raises(CoordinatorError):
        CollectionClient(send).start()
    assert len(calls) == 1


@pytest.mark.parametrize("reply", [{"reserved": 1}, {"reserved": False}, {}])
def test_client_requires_exact_boolean_ack(reply):
    client = CollectionClient(lambda body: (200, reply))
    with pytest.raises(CoordinatorError):
        client.reserve(CyclePermit("a" * 32, "20260103T1000Z"), "TQOB")
