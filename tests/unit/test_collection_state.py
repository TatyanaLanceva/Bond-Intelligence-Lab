"""Offline synthetic checks for the persistent single-authority state."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest

from bond_intelligence.infrastructure.market_data.collection_state import (
    BOARDS,
    MIN_INTERVAL,
    CollectionState,
    StateError,
    initialize,
)

NOW = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
READY = NOW + MIN_INTERVAL
EVIDENCE = "a" * 64


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "state.sqlite"
    initialize(path, site="windows", now=NOW, evidence=EVIDENCE)
    return path


def _start(path):
    return CollectionState(path).start(site="windows", now=READY)


def _reserve(path, token, board=BOARDS[0], now=READY):
    CollectionState(path).reserve_request(
        site="windows", token=token, board=board, now=now
    )


def _complete(path, token, board=BOARDS[0], now=READY, result="OBSERVED"):
    CollectionState(path).complete_request(
        site="windows",
        token=token,
        board=board,
        now=now,
        result=result,
        evidence=EVIDENCE,
    )


def _finish(path, token, now=READY):
    CollectionState(path).finish(
        site="windows", token=token, now=now, evidence=EVIDENCE
    )


def _recover(path, token, now=READY):
    CollectionState(path).recover(
        site="windows", token=token, now=now, evidence=EVIDENCE
    )


def _rows(path, query):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(query).fetchall()


def test_explicit_initialization_and_missing_state(tmp_path):
    path = tmp_path / "missing.sqlite"
    with pytest.raises(StateError, match="missing"):
        _start(path)
    assert not path.exists()
    initialize(path, site="windows", now=NOW, evidence=EVIDENCE)
    with pytest.raises(FileExistsError):
        initialize(path, site="cloud", now=NOW, evidence=EVIDENCE)
    assert _rows(path, "SELECT site FROM state") == [("windows",)]


@pytest.mark.parametrize("site", ["", "other", None])
def test_unknown_site(tmp_path, site):
    with pytest.raises(StateError, match="site"):
        initialize(tmp_path / "state.sqlite", site=site, now=NOW, evidence=EVIDENCE)


@pytest.mark.parametrize("evidence", ["", "secret", "A" * 64, None])
def test_only_digest_evidence(tmp_path, evidence):
    path = tmp_path / "state.sqlite"
    with pytest.raises(StateError, match="evidence"):
        initialize(path, site="cloud", now=NOW, evidence=evidence)
    assert not path.exists()


def test_initial_cooldown_and_inactive_site(database):
    state = CollectionState(database)
    with pytest.raises(StateError, match="interval"):
        state.start(site="windows", now=READY - timedelta(microseconds=1))
    with pytest.raises(StateError, match="inactive"):
        state.start(site="cloud", now=READY)
    assert _start(database)


def test_two_concurrent_clients_only_one_starts(database):
    barrier = Barrier(2)

    def start():
        barrier.wait(timeout=5)
        try:
            return _start(database)
        except StateError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(start) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert sum(value is not None for value in results) == 1
    assert _rows(database, "SELECT status FROM cycles") == [("STARTED",)]


def test_reopen_after_crash_blocks_all_future_attempts(database):
    token = _start(database)
    _reserve(database, token)
    future = READY + timedelta(days=2)
    with pytest.raises(StateError, match="unresolved"):
        CollectionState(database).start(site="windows", now=future)
    with pytest.raises(StateError, match="unresolved"):
        _reserve(database, token, BOARDS[1], future)
    with pytest.raises(StateError, match="incomplete"):
        _finish(database, token, future)
    with pytest.raises(StateError, match="unresolved"):
        CollectionState(database).handoff(
            old_site="windows", new_site="cloud", now=future, evidence=EVIDENCE
        )
    assert _rows(database, "SELECT result FROM requests") == [(None,)]


def test_board_order_ownership_and_duplicate_attempt(database):
    token = _start(database)
    with pytest.raises(StateError, match="order"):
        _reserve(database, token, BOARDS[1])
    with pytest.raises(StateError, match="active cycle"):
        _reserve(database, "not-the-token")
    with pytest.raises(StateError, match="reserved"):
        _complete(database, token)
    _reserve(database, token)
    with pytest.raises(StateError, match="already attempted"):
        _reserve(database, token)
    _complete(database, token)
    with pytest.raises(StateError, match="reserved"):
        _complete(database, token)
    with pytest.raises(StateError, match="already attempted"):
        _reserve(database, token)


@pytest.mark.parametrize(
    ("result", "expected"),
    [("OBSERVED", "OBSERVED_PAIR"), ("FAILED", "PARTIAL_OR_FAILED")],
)
def test_complete_cycle_and_wait_from_finish(database, result, expected):
    token = _start(database)
    for board in BOARDS:
        _reserve(database, token, board)
        _complete(database, token, board, result=result)
    finished = READY + timedelta(seconds=50)
    _finish(database, token, finished)
    assert _rows(database, "SELECT status FROM cycles") == [(expected,)]
    with pytest.raises(StateError, match="interval"):
        CollectionState(database).start(
            site="windows", now=finished + MIN_INTERVAL - timedelta(microseconds=1)
        )
    assert CollectionState(database).start(site="windows", now=finished + MIN_INTERVAL)


def test_recovery_retains_uncertain_attempt_and_starts_new_slot(database):
    token = _start(database)
    _reserve(database, token)
    recovered = READY + timedelta(hours=2)
    _recover(database, token, recovered)
    assert _rows(database, "SELECT status FROM cycles") == [("RECOVERED",)]
    assert _rows(database, "SELECT result FROM requests") == [(None,)]
    assert _rows(database, "SELECT evidence FROM events WHERE kind='RECOVERED'") == [
        (EVIDENCE,)
    ]
    with pytest.raises(StateError, match="active cycle"):
        _complete(database, token, now=recovered)
    with pytest.raises(StateError, match="interval"):
        CollectionState(database).start(site="windows", now=recovered)
    assert CollectionState(database).start(site="windows", now=recovered + MIN_INTERVAL)


def test_handoff_enforces_cooldown_and_rejects_old_site(database):
    state = CollectionState(database)
    token = _start(database)
    _recover(database, token)
    switch = READY + MIN_INTERVAL
    state.handoff(old_site="windows", new_site="cloud", now=switch, evidence=EVIDENCE)
    with pytest.raises(StateError, match="inactive"):
        state.start(site="windows", now=switch + MIN_INTERVAL)
    with pytest.raises(StateError, match="interval"):
        state.start(site="cloud", now=switch)
    assert state.start(site="cloud", now=switch + MIN_INTERVAL)


def test_clock_rollback_and_naive_time(database):
    token = _start(database)
    with pytest.raises(StateError, match="rolled back"):
        _reserve(database, token, now=NOW)
    with pytest.raises(StateError, match="aware"):
        _reserve(database, token, now=READY.replace(tzinfo=None))
    assert _rows(database, "SELECT * FROM requests") == []


def test_offset_clock_uses_utc_slot(database):
    state = CollectionState(database)
    state.start(site="windows", now=READY.astimezone(timezone(timedelta(hours=3))))
    assert _rows(database, "SELECT slot FROM cycles") == [("20260101T1015Z",)]


def test_schema_tamper_fails_closed(database):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE unexpected (x)")
    with pytest.raises(StateError, match="schema"):
        _start(database)


def test_git_tree_is_not_an_allowed_state_location(tmp_path):
    (tmp_path / ".git").mkdir()
    with pytest.raises(StateError, match="outside Git"):
        initialize(
            tmp_path / "state.sqlite", site="cloud", now=NOW, evidence=EVIDENCE
        )
