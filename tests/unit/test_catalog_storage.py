"""Verify local catalog snapshots, including concurrent retries."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256

import pytest

from bond_intelligence.infrastructure.market_data import catalog_storage
from bond_intelligence.infrastructure.market_data.catalog_storage import (
    load_catalog,
    save_catalog,
)


def _report(price="99.300"):
    return {
        "version": "bond-market-catalog-v1",
        "reference": {"as_of": "2030-01-03"},
        "issues": [{"secid": "DEMO-A", "name": "Пример", "card_price_pct": price}],
    }


def test_stores_and_loads_independent_snapshots(tmp_path):
    database = tmp_path / "snapshots #1.sqlite"
    initial = _report()
    initial_id = save_catalog(database, initial)
    reordered = {key: initial[key] for key in ("reference", "issues", "version")}
    assert save_catalog(database, reordered) == initial_id
    expected = (
        '{"issues":[{"card_price_pct":"99.300","name":"Пример","secid":"DEMO-A"}],'
        '"reference":{"as_of":"2030-01-03"},"version":"bond-market-catalog-v1"}'
    ).encode()
    assert initial_id == sha256(expected).hexdigest()

    updated = _report("100.01")
    updated_id = save_catalog(database, updated)
    assert initial_id != updated_id
    assert load_catalog(database, initial_id) == initial
    assert load_catalog(database, updated_id) == updated
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_snapshots").fetchone() == (2,)


def test_concurrent_retries_commit_once(tmp_path):
    database = tmp_path / "catalog.sqlite"
    reports = [_report(f"{number}.125") for number in range(97, 101)]
    with ThreadPoolExecutor(max_workers=8) as executor:
        ids = list(
            executor.map(lambda i: save_catalog(database, reports[i % 4]), range(32))
        )
    assert ids == ids[:4] * 8
    assert len(set(ids)) == 4
    for snapshot_id, report in zip(ids[:4], reports, strict=True):
        assert load_catalog(database, snapshot_id) == report


def test_refuses_unrelated_database_without_changes(tmp_path):
    database = tmp_path / "other.sqlite"
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("CREATE TABLE unrelated (value TEXT)")
    original = database.read_bytes()
    with pytest.raises(ValueError, match="Unsupported"):
        save_catalog(database, _report())
    with pytest.raises(ValueError, match="Unsupported"):
        load_catalog(database, "a" * 64)
    assert database.read_bytes() == original


def test_rejects_later_schema_and_added_objects(tmp_path):
    database = tmp_path / "catalog.sqlite"
    snapshot_id = save_catalog(database, _report())
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("PRAGMA user_version = 2")
    with pytest.raises(ValueError, match="Unsupported"):
        load_catalog(database, snapshot_id)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("PRAGMA user_version = 1")
        conn.execute("CREATE TABLE unexpected (value TEXT)")
    with pytest.raises(ValueError, match="Unexpected"):
        save_catalog(database, _report())


def test_rejects_corrupted_snapshot_and_conflicting_replay(tmp_path):
    database = tmp_path / "catalog.sqlite"
    snapshot_id = save_catalog(database, _report())
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute(
            "UPDATE catalog_snapshots SET payload = ? WHERE snapshot_id = ?",
            (b"{}", snapshot_id),
        )
    with pytest.raises(ValueError, match="checksum"):
        load_catalog(database, snapshot_id)
    with pytest.raises(ValueError, match="differs"):
        save_catalog(database, _report())


def test_missing_reads_do_not_create_database(tmp_path):
    database = tmp_path / "absent.sqlite"
    with pytest.raises(OSError):
        load_catalog(database, "0" * 64)
    assert not database.exists()
    snapshot_id = save_catalog(database, _report())
    with pytest.raises(ValueError, match="not found"):
        load_catalog(database, "0" * 64)
    with pytest.raises(ValueError, match="snapshot ID"):
        load_catalog(database, "' OR 1 = 1")
    assert load_catalog(database, snapshot_id) == _report()


def test_invalid_reports_write_nothing(tmp_path, monkeypatch):
    database = tmp_path / "absent.sqlite"
    for report in (
        {},
        _report() | {"version": "other"},
        _report() | {"issues": [4]},
        _report() | {"reference": {"bad": 0.1}},
        _report() | {"reference": {4: "bad key"}},
    ):
        with pytest.raises(ValueError):
            save_catalog(database, report)
    monkeypatch.setattr(catalog_storage, "MAX_CATALOG_BYTES", 32)
    with pytest.raises(ValueError, match="exceeds"):
        save_catalog(database, _report())
    assert not database.exists()
