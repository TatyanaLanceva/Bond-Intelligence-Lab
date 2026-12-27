"""Synthetic tests for a single-board diagnostic snapshot."""

import json
from datetime import datetime, timezone

import pytest

from bond_intelligence.domain import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
    save_quote_snapshot,
)
from examples import board_quote_pilot as pilot
from examples.board_quote_audit import verify_board_report
from examples.board_quote_stage import build_stage
from examples.fast_quote_pilot import inspect_quote

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def document():
    return {
        "securities": {
            "columns": ["SECID", "BOARDID", "FACEVALUE", "ACCRUEDINT"],
            "data": [["SYNTH", "TQOB", 900, 2.75], ["SECOND", "TQOB", 1000, None]],
        },
        "marketdata": {
            "columns": ["SECID", "BOARDID", "LAST", "UPDATETIME"],
            "data": [
                ["SYNTH", "TQOB", 101.25, "14:30:00"],
                ["SECOND", "TQOB", None, None],
            ],
        },
    }


def inspect(doc):
    return pilot.inspect_board(json.dumps(doc).encode(), board="TQOB", retrieved_at=NOW)


def test_matching_keys_do_not_prove_board_completeness():
    report = inspect(document())
    assert report["status"] == "OBSERVED"
    assert report["coverage"] == "UNKNOWN"
    rows = {row["secid"]: row for row in report["rows"]}
    assert rows["SYNTH"]["securities"]["ACCRUEDINT"] == "2.75"
    assert rows["SYNTH"]["marketdata"]["LAST"] == "101.25"
    assert rows["SECOND"]["securities"]["ACCRUEDINT"] is None
    assert rows["SECOND"]["marketdata"]["LAST"] is None
    assert rows["SYNTH"]["freshness"] == "UNKNOWN"
    assert rows["SYNTH"]["executable_price"] is False
    assert report["blocks"]["marketdata"]["cursor"] is None


def test_missing_market_rows_are_reported():
    doc = document()
    doc["marketdata"]["data"].pop()
    report = inspect(doc)
    assert report["status"] == "PARTIAL"
    assert report["missing_market"] == ["SECOND"]
    assert len(report["rows"]) == 2


def test_missing_reference_is_reported():
    doc = document()
    doc["securities"]["data"].pop()
    report = inspect(doc)
    assert report["status"] == "PARTIAL"
    assert report["missing_reference"] == ["SECOND"]


def test_cursor_indicates_partial_response():
    doc = document()
    doc["marketdata.cursor"] = {
        "columns": ["INDEX", "TOTAL", "PAGESIZE"],
        "data": [[0, 3, 2]],
    }
    report = inspect(doc)
    assert report["truncated_cursor"] is True
    assert report["status"] == "PARTIAL"
    assert report["coverage"] == "UNKNOWN"


def test_full_cursor_still_not_a_market_census():
    doc = document()
    for block in ("marketdata", "securities"):
        doc[f"{block}.cursor"] = {
            "columns": ["INDEX", "TOTAL", "PAGESIZE"],
            "data": [[0, 2, 2]],
        }
    report = inspect(doc)
    assert report["truncated_cursor"] is False
    assert report["coverage"] == "UNKNOWN"


def test_wrong_board_rejected():
    doc = document()
    doc["marketdata"]["data"][0][1] = "OTHER"
    with pytest.raises(ValueError, match="unexpected BOARDID"):
        inspect(doc)


def test_duplicate_key_rejected():
    doc = document()
    doc["securities"]["data"].append(doc["securities"]["data"][0])
    with pytest.raises(ValueError, match="duplicate SECID"):
        inspect(doc)


def test_boardless_yields_and_orphan_diagnostic():
    doc = document()
    doc["marketdata_yields"] = {
        "columns": ["SECID", "EFFECTIVEYIELD"],
        "data": [["SYNTH", 17.25], ["ORPHAN", 11.25]],
    }
    report = inspect(doc)
    assert report["orphan_yields"] == ["ORPHAN"]
    assert report["status"] == "PARTIAL"
    row = next(r for r in report["rows"] if r["secid"] == "SYNTH")
    assert row["marketdata_yields"]["EFFECTIVEYIELD"] == "17.25"


def test_empty_board_not_observed():
    doc = document()
    for block in doc.values():
        block["data"] = []
    assert inspect(doc)["status"] == "PARTIAL"


def test_one_request_and_verified_bronze(tmp_path):
    payload = json.dumps(document()).encode()
    calls = []

    class Fake:
        def __init__(self, endpoint, *, permission, policy):
            assert "/boards/TQOB/securities.json" in endpoint
            assert permission.endpoint == endpoint
            assert policy.max_attempts == 1
            assert policy.max_page_bytes == pilot.MAX_BYTES

        def fetch_current(self):
            calls.append(1)
            return payload

    path, report = pilot.run_board(tmp_path, "TQOB", "fixture", transport_factory=Fake)
    assert calls == [1]
    assert json.loads(path.read_text()) == report
    snapshot = load_quote_snapshot(tmp_path / "bronze", report["snapshot_id"])
    assert snapshot.payload == payload
    assert snapshot.metadata.schema_version == "iss-board-pilot-v2"
    assert report["schema_version"] == snapshot.metadata.schema_version
    assert report["status"] == "OBSERVED"


def _session_payload():
    doc = document()
    market = doc["marketdata"]
    market["columns"].extend(("LOW", "HIGH", "TRADINGSESSION"))
    for row in market["data"]:
        # Reuse the existing test cell to exercise Decimal and null handling.
        row.extend((row[2], row[2], 1))
    doc["securities"]["columns"].append("PREVDATE")
    for row in doc["securities"]["data"]:
        row.append(NOW.date().isoformat())
    return json.dumps(doc).encode()


def _saved_report(root, payload, version):
    report = pilot.inspect_board(
        payload, board="TQOB", retrieved_at=NOW, schema_version=version
    )
    report["snapshot_id"] = save_quote_snapshot(
        root / "bronze",
        payload,
        SourceMetadata("moex_iss", "board-current:TQOB", NOW, schema_version=version),
    )
    return report


def _replay(root, report):
    verified, _ = verify_board_report(root, json.dumps(report).encode(), "TQOB")
    return verified


def test_v2_board_and_single_quote_preserve_session_fields(tmp_path):
    payload = _session_payload()
    saved = _saved_report(tmp_path, payload, pilot.BOARD_SCHEMA_V2)
    verified = _replay(tmp_path, saved)
    single = inspect_quote(payload, secid="SYNTH", board="TQOB", retrieved_at=NOW)
    rows = {r["secid"]: r["marketdata"] for r in verified["rows"]}
    assert single["marketdata"] == rows["SYNTH"]
    assert rows["SYNTH"]["LOW"] == rows["SYNTH"]["HIGH"] == rows["SYNTH"]["LAST"]
    assert rows["SECOND"]["LOW"] is None
    assert rows["SECOND"]["HIGH"] is None
    stage = build_stage([verified])
    assert stage["schema_version"] == "iss-board-staging-v2"
    row = next(r for r in stage["rows"] if r["secid"] == "SYNTH")
    assert row["low_raw"] == row["high_raw"] == row["last_raw"]
    assert row["trading_session_raw"] == 1
    assert row["prev_date_raw"] == NOW.date().isoformat()


def test_legacy_replay_uses_original_projection_even_if_bronze_has_low(tmp_path):
    payload = _session_payload()
    legacy = _saved_report(tmp_path, payload, pilot.BOARD_SCHEMA_V1)
    assert "schema_version" not in legacy
    verified = _replay(tmp_path, legacy)
    for row in verified["rows"]:
        assert not {"LOW", "HIGH", "TRADINGSESSION"}.intersection(row["marketdata"])
    stage = build_stage([verified])
    assert stage["schema_version"] == "iss-board-staging-v1"
    for row in stage["rows"]:
        fields = {"low_raw", "high_raw", "trading_session_raw", "prev_date_raw"}
        assert not fields.intersection(row)
    current = _saved_report(tmp_path, payload, pilot.BOARD_SCHEMA_V2)
    with pytest.raises(ValueError, match="mixed"):
        build_stage([verified, current])
    for forged in (
        {**legacy, "snapshot_id": current["snapshot_id"]},
        {**current, "snapshot_id": legacy["snapshot_id"]},
    ):
        with pytest.raises(ValueError, match="differs"):
            _replay(tmp_path, forged)


def test_v2_replay_rejects_missing_null_injected_null_and_changed_types(tmp_path):
    saved = _saved_report(tmp_path, _session_payload(), pilot.BOARD_SCHEMA_V2)
    rows = {r["secid"]: r["marketdata"] for r in saved["rows"]}
    del rows["SECOND"]["LOW"]
    with pytest.raises(ValueError, match="differs"):
        _replay(tmp_path, saved)
    rows["SECOND"]["LOW"] = None
    rows["SYNTH"]["TRADINGSESSION"] = True  # True == 1 in Python
    with pytest.raises(ValueError, match="differs"):
        _replay(tmp_path, saved)
    saved = _saved_report(
        tmp_path, json.dumps(document()).encode(), pilot.BOARD_SCHEMA_V2
    )
    saved["rows"][0]["marketdata"]["HIGH"] = None
    with pytest.raises(ValueError, match="differs"):
        _replay(tmp_path, saved)


def test_private_root_rejects_repo_and_worktree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").write_text("gitdir: synthetic")
    with pytest.raises(ValueError, match="outside all Git"):
        pilot._private_root(repo / "data")
    with pytest.raises(ValueError, match="outside all Git"):
        pilot.run_board(
            repo / "data",
            "TQOB",
            "fixture",
            transport_factory=lambda *a, **k: pytest.fail(),
        )
    assert pilot._private_root(tmp_path / "private") == tmp_path / "private"
