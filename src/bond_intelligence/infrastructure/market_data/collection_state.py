"""Offline single-authority collection state, not a distributed lock service."""

import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

MIN_INTERVAL = timedelta(seconds=900)
BOARDS = ("TQOB", "TQCB")
SITES = ("windows", "cloud")
_APP_ID = 0x42494C53
_SCHEMA = {
    "state": (
        "CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), "
        "site TEXT NOT NULL, changed_at TEXT NOT NULL, "
        "not_before TEXT NOT NULL)"
    ),
    "cycles": (
        "CREATE TABLE cycles (slot TEXT PRIMARY KEY NOT NULL, "
        "token TEXT UNIQUE NOT NULL, site TEXT NOT NULL, "
        "started TEXT NOT NULL, finished TEXT, status TEXT NOT NULL)"
    ),
    "requests": (
        "CREATE TABLE requests (slot TEXT NOT NULL REFERENCES cycles(slot), "
        "board TEXT NOT NULL, reserved TEXT NOT NULL, completed TEXT, "
        "result TEXT, evidence TEXT, PRIMARY KEY(slot, board))"
    ),
    "events": (
        "CREATE TABLE events (seq INTEGER PRIMARY KEY, at TEXT NOT NULL, "
        "kind TEXT NOT NULL, site TEXT NOT NULL, slot TEXT, evidence TEXT)"
    ),
    "one_active": (
        "CREATE UNIQUE INDEX one_active ON cycles(status) WHERE status='STARTED'"
    ),
}


class StateError(ValueError):
    """The coordinator cannot safely allow an operation."""


def _path(path):
    candidate = Path(path).absolute()
    if candidate.is_symlink():
        raise StateError("state database must not be a symlink")
    resolved = candidate.resolve()
    if any((p / ".git").exists() for p in (resolved, *resolved.parents)):
        raise StateError("state database must be outside Git")
    return resolved


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise StateError("an aware coordinator clock is required")
    return value.astimezone(timezone.utc)


def _stamp(value):
    return _utc(value).isoformat(timespec="microseconds")


def _slot(value):
    value = _utc(value)
    return value.replace(
        minute=value.minute // 15 * 15, second=0, microsecond=0
    ).strftime("%Y%m%dT%H%MZ")


def _site(value):
    if value not in SITES:
        raise StateError("invalid collector site")
    return value


def _evidence(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise StateError("a SHA-256 evidence reference is required")
    return value


def _connect(path):
    if not path.is_file():
        raise StateError("state database is missing; do not recreate it")
    db = sqlite3.connect(
        f"{path.as_uri()}?mode=rw", uri=True, isolation_level=None, timeout=5
    )
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
            raise StateError("expected local rollback journal")
        return db
    except BaseException:
        db.close()
        raise


def _validate(db):
    app = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    schema = dict(
        db.execute("SELECT name, sql FROM sqlite_schema WHERE sql IS NOT NULL")
    )
    if app != _APP_ID or version != 1 or schema != _SCHEMA:
        raise StateError("unexpected state database schema")


def _event(db, at, kind, site, slot=None, evidence=None):
    db.execute(
        "INSERT INTO events(at,kind,site,slot,evidence) VALUES (?,?,?,?,?)",
        (at, kind, site, slot, evidence),
    )


def initialize(path, *, site, now, evidence):
    """Explicit commissioning only; caller attests old collectors are stopped."""
    path = _path(path)
    site, now, evidence = _site(site), _utc(now), _evidence(evidence)
    at, ready = _stamp(now), _stamp(now + MIN_INTERVAL)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    # A failed initialization deliberately leaves a file for manual review.
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for sql in _SCHEMA.values():
            db.execute(sql)
        db.execute(f"PRAGMA application_id={_APP_ID}")
        db.execute("PRAGMA user_version=1")
        db.execute("INSERT INTO state VALUES (1,?,?,?)", (site, at, ready))
        _event(db, at, "INITIALIZED", site, evidence=evidence)


class CollectionState:
    """All clients must use the same local DB via a future trusted service.

    Timestamps are supplied by the coordinator, never by remote workers.
    A reserved request is never automatically retried or released.
    """

    def __init__(self, path):
        self.path = _path(path)

    @contextmanager
    def _transaction(self, now):
        at = _stamp(now)
        with closing(_connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            _validate(db)
            row = db.execute(
                "SELECT site,changed_at,not_before FROM state WHERE id=1"
            ).fetchone()
            if row is None or at < row[1]:
                raise StateError("missing state or coordinator clock rolled back")
            yield db, at, row
            db.execute("UPDATE state SET changed_at=? WHERE id=1", (at,))

    @staticmethod
    def _active(db):
        return db.execute(
            "SELECT slot,token,site FROM cycles WHERE status='STARTED'"
        ).fetchone()

    @classmethod
    def _owned(cls, db, state, site, token):
        if _site(site) != state[0]:
            raise StateError("inactive collector site")
        active = cls._active(db)
        if active is None or active[1:] != (token, site):
            raise StateError("no matching active cycle")
        return active[0]

    def start(self, *, site, now):
        """Atomically reserve a UTC cycle before any request."""
        site = _site(site)
        slot = _slot(now)
        with self._transaction(now) as (db, at, state):
            if site != state[0] or self._active(db) is not None:
                raise StateError("inactive site or unresolved cycle")
            if at < state[2]:
                raise StateError("minimum interval has not elapsed")
            if db.execute("SELECT 1 FROM cycles WHERE slot=?", (slot,)).fetchone():
                raise StateError("cycle slot already attempted")
            token = uuid4().hex
            db.execute(
                "INSERT INTO cycles VALUES (?,?,?,?,NULL,'STARTED')",
                (slot, token, site, at),
            )
            _event(db, at, "STARTED", site, slot)
        return token

    def reserve_request(self, *, site, token, board, now):
        """Persist request reservation before the one allowed board attempt."""
        if board not in BOARDS:
            raise StateError("unknown board")
        with self._transaction(now) as (db, at, state):
            slot = self._owned(db, state, site, token)
            rows = dict(
                db.execute("SELECT board,result FROM requests WHERE slot=?", (slot,))
            )
            if board in rows or any(value is None for value in rows.values()):
                raise StateError("request already attempted or unresolved")
            # A stalled worker cannot spend yesterday's permit in a new window.
            # Do not expire the active record: reconciliation remains mandatory.
            if _slot(now) != slot:
                raise StateError("reservation outside the original cycle slot")
            if len(rows) >= len(BOARDS) or board != BOARDS[len(rows)]:
                raise StateError("unexpected board order")
            db.execute(
                "INSERT INTO requests VALUES (?,?,?,NULL,NULL,NULL)",
                (slot, board, at),
            )
            _event(db, at, "REQUEST_RESERVED", site, slot)

    def complete_request(self, *, site, token, board, now, result, evidence):
        """Record a terminal, reconciled request, not an uncertain exception."""
        evidence = _evidence(evidence)
        if result not in ("OBSERVED", "FAILED"):
            raise StateError("invalid request outcome")
        with self._transaction(now) as (db, at, state):
            slot = self._owned(db, state, site, token)
            changed = db.execute(
                "UPDATE requests SET completed=?,result=?,evidence=? "
                "WHERE slot=? AND board=? AND result IS NULL",
                (at, result, evidence, slot, board),
            )
            if changed.rowcount != 1:
                raise StateError("no matching reserved request")
            _event(db, at, "REQUEST_COMPLETED", site, slot, evidence)

    def _close(self, db, at, site, slot, status, evidence):
        db.execute(
            "UPDATE cycles SET finished=?,status=? WHERE slot=?",
            (at, status, slot),
        )
        ready = _stamp(datetime.fromisoformat(at) + MIN_INTERVAL)
        db.execute("UPDATE state SET not_before=? WHERE id=1", (ready,))
        _event(db, at, status, site, slot, evidence)

    def finish(self, *, site, token, now, evidence):
        """Close only after both attempts have a terminal outcome."""
        evidence = _evidence(evidence)
        with self._transaction(now) as (db, at, state):
            slot = self._owned(db, state, site, token)
            rows = dict(
                db.execute("SELECT board,result FROM requests WHERE slot=?", (slot,))
            )
            if set(rows) != set(BOARDS) or None in rows.values():
                raise StateError("cycle has incomplete or uncertain requests")
            status = (
                "OBSERVED_PAIR"
                if all(value == "OBSERVED" for value in rows.values())
                else "PARTIAL_OR_FAILED"
            )
            self._close(db, at, site, slot, status, evidence)

    def recover(self, *, site, token, now, evidence):
        """Operator only: old worker stopped and all originals reconciled."""
        evidence = _evidence(evidence)
        with self._transaction(now) as (db, at, state):
            slot = self._owned(db, state, site, token)
            self._close(db, at, site, slot, "RECOVERED", evidence)

    def status(self):
        """Operator inspection without exposing the current reservation token."""
        with closing(_connect(self.path)) as db, db:
            db.execute("BEGIN")
            _validate(db)
            state = db.execute(
                "SELECT site,changed_at,not_before FROM state WHERE id=1"
            ).fetchone()
            if state is None:
                raise StateError("missing state")
            active = self._active(db)
            requests = {}
            if active is not None:
                requests = dict(
                    db.execute(
                        "SELECT board,result FROM requests WHERE slot=?", (active[0],)
                    )
                )
            return {
                "site": state[0],
                "changed_at": state[1],
                "not_before": state[2],
                "active_slot": active[0] if active else None,
                "requests": requests,
            }

    def recover_slot(self, *, site, slot, now, evidence):
        """Operator recovery by exact slot, even if the start reply was lost."""
        evidence = _evidence(evidence)
        with self._transaction(now) as (db, at, state):
            active = self._active(db)
            if (
                _site(site) != state[0]
                or active is None
                or (active[0], active[2]) != (slot, site)
            ):
                raise StateError("no matching active slot")
            self._close(db, at, site, slot, "RECOVERED", evidence)

    def handoff(self, *, old_site, new_site, now, evidence):
        """Operator only: old worker stopped; enforce fresh cooldown."""
        evidence = _evidence(evidence)
        old_site, new_site = _site(old_site), _site(new_site)
        with self._transaction(now) as (db, at, state):
            if old_site != state[0] or old_site == new_site:
                raise StateError("invalid collector handoff")
            if self._active(db) is not None:
                raise StateError("unresolved cycle blocks handoff")
            ready = max(state[2], _stamp(_utc(now) + MIN_INTERVAL))
            db.execute(
                "UPDATE state SET site=?,not_before=? WHERE id=1",
                (new_site, ready),
            )
            _event(db, at, "HANDOFF", new_site, evidence=evidence)
