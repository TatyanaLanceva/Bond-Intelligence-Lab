"""Store immutable market catalog reports in a local SQLite database."""

import json
import os
import re
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

_APPLICATION_ID = 0x42494C43  # BILC
_SCHEMA_VERSION = 1
_REPORT_VERSION = "bond-market-catalog-v1"
MAX_CATALOG_BYTES = 16 * 1024 * 1024
_TABLE_SQL = (
    "CREATE TABLE catalog_snapshots ("
    "snapshot_id TEXT PRIMARY KEY NOT NULL, payload BLOB NOT NULL) WITHOUT ROWID"
)


def _check_json(value: object, depth: int = 0) -> None:
    if depth > 32:
        raise ValueError("Catalog report is nested too deeply")
    if value is None or type(value) in (str, bool, int):
        return
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise ValueError("Catalog object keys must be strings")
            _check_json(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _check_json(child, depth + 1)
    else:
        raise ValueError("Expected JSON types and decimal strings in the report")


def _encode(report: dict) -> bytes:
    if (
        not isinstance(report, dict)
        or report.get("version") != _REPORT_VERSION
        or not isinstance(report.get("reference"), dict)
        or not isinstance(report.get("issues"), list)
        or any(not isinstance(issue, dict) for issue in report["issues"])
    ):
        raise ValueError("Invalid catalog report version or structure")
    _check_json(report)
    encoded = json.dumps(
        report, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    payload = encoded.encode("utf-8")
    if len(payload) > MAX_CATALOG_BYTES:
        raise ValueError("Catalog report exceeds 16 MiB")
    return payload


def _connect(path: Path, *, mode: str) -> sqlite3.Connection:
    path = path.absolute()
    if path.is_symlink() or not path.is_file():
        raise OSError("Expected a regular SQLite database file")
    connection = sqlite3.connect(
        f"{path.as_uri()}?mode={mode}", uri=True, isolation_level=None
    )
    connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_CATALOG_BYTES + 1024)
    return connection


def _ensure_schema(db: sqlite3.Connection, *, create: bool) -> None:
    application_id = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if (application_id, version) == (_APPLICATION_ID, _SCHEMA_VERSION):
        objects = db.execute("SELECT type, name, sql FROM sqlite_schema LIMIT 2")
        if objects.fetchall() != [("table", "catalog_snapshots", _TABLE_SQL)]:
            raise ValueError("Unexpected SQLite catalog schema")
        return
    if (
        not create
        or application_id != 0
        or version != 0
        or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
    ):
        raise ValueError("Unsupported SQLite catalog database")
    db.execute(_TABLE_SQL)
    db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
    db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")


def save_catalog(path: Path, report: dict) -> str:
    """Save by canonical content hash and return that ID, including on retries."""
    payload = _encode(report)
    snapshot_id = sha256(payload).hexdigest()

    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(descriptor)

    with closing(_connect(path, mode="rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _ensure_schema(db, create=True)
        result = db.execute(
            "SELECT payload FROM catalog_snapshots WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        if result is None:
            db.execute(
                "INSERT INTO catalog_snapshots (snapshot_id, payload) VALUES (?, ?)",
                (snapshot_id, payload),
            )
        elif result[0] != payload:
            raise ValueError("Existing SQLite catalog snapshot differs from its ID")
    return snapshot_id


def load_catalog(path: Path, snapshot_id: str) -> dict:
    """Read an existing report and verify its content and canonical encoding."""
    if not isinstance(snapshot_id, str) or not re.fullmatch(
        r"[a-f0-9]{64}", snapshot_id
    ):
        raise ValueError("Invalid SQLite catalog snapshot ID")
    with closing(_connect(path, mode="ro")) as db:
        db.execute("BEGIN")
        _ensure_schema(db, create=False)
        result = db.execute(
            "SELECT payload FROM catalog_snapshots WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
    if result is None:
        raise ValueError("SQLite catalog snapshot was not found")
    (payload,) = result
    if (
        not isinstance(payload, bytes)
        or len(payload) > MAX_CATALOG_BYTES
        or sha256(payload).hexdigest() != snapshot_id
    ):
        raise ValueError("SQLite catalog snapshot failed checksum or size check")
    try:
        report = json.loads(payload.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid SQLite catalog snapshot JSON") from exc
    if _encode(report) != payload:
        raise ValueError("SQLite catalog snapshot is not canonical")
    return report
