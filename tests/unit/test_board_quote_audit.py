"""Synthetic tests for offline aggregate board quality checks."""

import json
from datetime import datetime, timezone

import pytest

from bond_intelligence.domain import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    save_quote_snapshot,
)
from examples import board_quote_audit as audit
from examples.board_quote_pilot import inspect_board

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def observation():
    sec = {
        "ISIN": "SYNTHETIC",
        "CURRENCYID": "SUR",
        "FACEUNIT": "SUR",
        "FACEVALUEONSETTLEDATE": 1000,
        "ACCRUEDINT": 0,
        "SETTLEDATE": "2027-01-03",
        "MATDATE": "2028-01-03",
        "LOTSIZE": 1,
    }
    market = {
        "LAST": 0,
        "BID": "101",
        "OFFER": "100",
        "YIELD": "NaN",
        "DURATION": 200,
        "SYSTIME": "2026-12-13 15:00:00",
        "UPDATETIME": "14:45:00",
        "TRADINGSTATUS": "T",
    }
    return {
        "boardid": "TQOB",
        "status": "OBSERVED",
        "rows": [
            {"securities": sec, "marketdata": market},
            {
                "securities": {**sec, "FACEUNIT": "USD", "ACCRUEDINT": None},
                "marketdata": {**market, "OFFER": None, "UPDATETIME": "16:00:00"},
            },
        ],
        "blocks": {},
        "missing_market": [],
        "missing_reference": [],
        "orphan_yields": [],
    }


def test_audit_does_not_confuse_presence_and_validity():
    result, isins = audit.summarize(observation())
    counts = result["counts"]
    assert counts["LAST_present"] == 2
    assert counts["LAST_positive"] == 0
    assert counts["YIELD_present"] == 2
    assert counts["YIELD_positive"] == 0
    assert counts["nonnegative_accrued"] == 1
    assert counts["rub_both_currencies"] == 1
    assert counts["rub_cost_inputs_present"] == 1
    assert counts["crossed_positive_quotes"] == 1
    assert result["duplicate_isin_keys"] == 1
    assert isins == {"SYNTHETIC"}
    assert result["same_day_wall_clock_gap_seconds"] == {
        "900": 1,
        "unknown": 1,
        "other": 0,
    }
    assert result["coverage"] == "UNKNOWN"
    assert result["executable_price"] is False


@pytest.mark.parametrize("value", [None, "", "NaN", "Infinity", True, "-1"])
def test_invalid_nonnegative_numbers(value):
    assert not audit._nonnegative(value)


def test_no_nominal_fallback_or_invalid_date():
    report = observation()
    sec = report["rows"][0]["securities"]
    sec["FACEVALUEONSETTLEDATE"] = None
    sec["FACEVALUE"] = 1000
    sec["MATDATE"] = "0000-00-00"
    result, _ = audit.summarize(report)
    assert result["counts"]["rub_cost_inputs_present"] == 0


def test_rebuild_verified_archive_and_reject_report_edit(tmp_path):
    payload = json.dumps(
        {
            "securities": {
                "columns": ["SECID", "BOARDID", "ISIN"],
                "data": [["SYNTH", "TQOB", "SYNTHETIC"]],
            },
            "marketdata": {
                "columns": ["SECID", "BOARDID", "LAST"],
                "data": [["SYNTH", "TQOB", 101.25]],
            },
        }
    ).encode()
    snapshot_id = save_quote_snapshot(
        tmp_path / "bronze",
        payload,
        SourceMetadata(
            "moex_iss",
            "board-current:TQOB",
            NOW,
            schema_version="iss-board-pilot-v2",
        ),
    )
    report = inspect_board(payload, board="TQOB", retrieved_at=NOW)
    report["snapshot_id"] = snapshot_id
    folder = tmp_path / "reports"
    folder.mkdir()
    target = folder / "board.json"
    target.write_text(json.dumps(report), encoding="utf-8")
    result, _ = audit.audit_saved(tmp_path, target.name, "TQOB")
    assert result["observed_rows"] == 1
    report["coverage"] = "COMPLETE"
    target.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="differs"):
        audit.audit_saved(tmp_path, target.name, "TQOB")
