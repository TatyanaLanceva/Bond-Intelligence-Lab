"""Reopen the coordinator after a process exit, without contacting any provider."""

import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from multiprocessing import get_context

import pytest

from bond_intelligence.infrastructure.market_data.collection_state import (
    CollectionState,
    StateError,
    initialize,
)

START = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
SLOT = "20260101T1000Z"
COOLDOWN = timedelta(seconds=900)
FINISH = START + timedelta(seconds=30)
EXIT_CODE = 37


class _ExitBeforeCommit(CollectionState):
    @contextmanager
    def _transaction(self, now):
        with super()._transaction(now) as transaction:
            yield transaction
            # Both the request update and its audit event have run, without COMMIT.
            os._exit(EXIT_CODE)


def _worker(path, stop):
    state = CollectionState(path)
    token = state.start(site="cloud", now=START)
    if stop == "start":
        os._exit(EXIT_CODE)
    for board in ("TQOB", "TQCB"):
        state.reserve_request(site="cloud", token=token, board=board, now=START)
        if stop == "reserve":
            os._exit(EXIT_CODE)
        if stop == "before_commit":
            state = _ExitBeforeCommit(path)
        # A recorded failure is terminal and does not require any quote payload.
        state.complete_request(
            site="cloud",
            token=token,
            board=board,
            now=START,
            result="FAILED",
            evidence="b" * 64,
        )
        if stop == "complete":
            os._exit(EXIT_CODE)
    state.finish(site="cloud", token=token, now=FINISH, evidence="c" * 64)
    if stop == "finish":
        os._exit(EXIT_CODE)


def _run_until_exit(path, stop):
    initialize(path, site="cloud", now=START - COOLDOWN, evidence="a" * 64)
    worker = get_context("spawn").Process(target=_worker, args=(path, stop))
    worker.start()
    try:
        worker.join(timeout=30)
        assert worker.exitcode == EXIT_CODE
    finally:
        if worker.is_alive():
            worker.kill()
            worker.join(timeout=10)
        worker.close()


def _history(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        cycle = db.execute(
            "SELECT token, status FROM cycles WHERE slot=?", (SLOT,)
        ).fetchone()
        requests = db.execute(
            "SELECT board, result, completed, evidence FROM requests "
            "WHERE slot=? ORDER BY reserved, rowid",
            (SLOT,),
        ).fetchall()
        events = db.execute(
            "SELECT kind, evidence FROM events WHERE slot=? ORDER BY seq", (SLOT,)
        ).fetchall()
    return cycle, requests, events


def _restart_after_cooldown(path, closed_at, old_token):
    state = CollectionState(path)
    ready = closed_at + COOLDOWN
    with pytest.raises(StateError, match="interval"):
        state.start(site="cloud", now=ready - timedelta(microseconds=1))
    assert state.start(site="cloud", now=ready) != old_token
    with pytest.raises(StateError, match="active cycle"):
        state.reserve_request(site="cloud", token=old_token, board="TQOB", now=ready)
    assert state.status()["requests"] == {}


@pytest.mark.parametrize(
    ("stop", "expected"),
    [
        ("start", {}),
        ("reserve", {"TQOB": None}),
        ("before_commit", {"TQOB": None}),
        ("complete", {"TQOB": "FAILED"}),
    ],
)
def test_unfinished_cycle_requires_operator_after_process_exit(
    tmp_path, stop, expected
):
    path = tmp_path / "coordinator.sqlite"
    _run_until_exit(path, stop)
    state = CollectionState(path)
    status = state.status()
    assert status["active_slot"] == SLOT
    assert status["requests"] == expected

    (token, phase), requests, events = _history(path)
    assert phase == "STARTED"
    expected_events = [("STARTED", None)]
    if expected:
        expected_events.append(("REQUEST_RESERVED", None))
        with pytest.raises(StateError, match="already attempted"):
            state.reserve_request(site="cloud", token=token, board="TQOB", now=START)
        if stop == "complete":
            expected_events.append(("REQUEST_COMPLETED", "b" * 64))
            assert requests == [
                ("TQOB", "FAILED", START.isoformat(timespec="microseconds"), "b" * 64)
            ]
        else:
            assert requests == [("TQOB", None, None, None)]
            with pytest.raises(StateError, match="unresolved"):
                state.reserve_request(
                    site="cloud", token=token, board="TQCB", now=START
                )
    assert events == expected_events

    later = START + timedelta(days=2)
    with pytest.raises(StateError, match="incomplete"):
        state.finish(site="cloud", token=token, now=later, evidence="c" * 64)
    with pytest.raises(StateError, match="unresolved"):
        state.start(site="cloud", now=later)
    with pytest.raises(StateError, match="unresolved"):
        state.handoff(
            old_site="cloud", new_site="windows", now=later, evidence="d" * 64
        )
    with pytest.raises(StateError, match="active slot"):
        state.recover_slot(
            site="cloud", slot="20260101T1015Z", now=later, evidence="d" * 64
        )
    state.recover_slot(site="cloud", slot=SLOT, now=later, evidence="d" * 64)
    _restart_after_cooldown(path, later, token)
    assert _history(path) == (
        (token, "RECOVERED"),
        requests,
        events + [("RECOVERED", "d" * 64)],
    )


def test_finished_cycle_survives_exit_before_acknowledgement(tmp_path):
    path = tmp_path / "coordinator.sqlite"
    _run_until_exit(path, "finish")
    state = CollectionState(path)
    assert state.status()["active_slot"] is None
    saved = _history(path)
    (token, phase), requests, events = saved
    assert phase == "PARTIAL_OR_FAILED"
    assert [(row[0], row[1]) for row in requests] == [
        ("TQOB", "FAILED"),
        ("TQCB", "FAILED"),
    ]
    assert events[-1] == ("PARTIAL_OR_FAILED", "c" * 64)
    with pytest.raises(StateError, match="active cycle"):
        state.finish(site="cloud", token=token, now=FINISH, evidence="c" * 64)
    with pytest.raises(StateError, match="active slot"):
        state.recover_slot(site="cloud", slot=SLOT, now=FINISH, evidence="d" * 64)
    _restart_after_cooldown(path, FINISH, token)
    assert _history(path) == saved


@pytest.mark.parametrize("stop,board", [("start", "TQOB"), ("complete", "TQCB")])
def test_old_permit_cannot_reserve_in_another_slot_after_exit(tmp_path, stop, board):
    path = tmp_path / "coordinator.sqlite"
    _run_until_exit(path, stop)
    before = _history(path)
    token = before[0][0]
    state = CollectionState(path)
    with pytest.raises(StateError, match="slot"):
        state.reserve_request(
            site="cloud", token=token, board=board, now=START + COOLDOWN
        )
    assert _history(path) == before
    assert state.status()["active_slot"] == SLOT


def test_reconciliation_of_already_reserved_request_can_cross_slot(tmp_path):
    path = tmp_path / "coordinator.sqlite"
    initialize(path, site="cloud", now=START - COOLDOWN, evidence="a" * 64)
    state = CollectionState(path)
    token = state.start(site="cloud", now=START)
    for board in ("TQOB", "TQCB"):
        state.reserve_request(site="cloud", token=token, board=board, now=START)
        end = START if board == "TQOB" else START + COOLDOWN
        state.complete_request(
            site="cloud",
            token=token,
            board=board,
            now=end,
            result="FAILED",
            evidence="b" * 64,
        )
    state.finish(site="cloud", token=token, now=end, evidence="c" * 64)
    assert state.status()["active_slot"] is None
