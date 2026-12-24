"""Synthetic tests for flat, non-executable board staging rows."""

from copy import deepcopy

import pytest

from examples.board_quote_stage import build_stage


def report():
    return {
        "snapshot_id": "synthetic",
        "retrieved_at": "2026-01-03T10:00:00+00:00",
        "status": "OBSERVED",
        "rows": [
            {
                "boardid": "TQOB",
                "secid": "SYNTH",
                "securities": {
                    "ISIN": "SYNTHETIC",
                    "FACEUNIT": "SUR",
                    "CURRENCYID": "SUR",
                    "FACEVALUE": 1000,
                    "FACEVALUEONSETTLEDATE": 900,
                    "ACCRUEDINT": 0,
                    "SETTLEDATE": "2026-01-04",
                    "MATDATE": "2028-01-04",
                    "LOTSIZE": 1,
                },
                "marketdata": {
                    "LAST": "99.125",
                    "BID": "99",
                    "OFFER": "99.125",
                    "YIELD": "15.25",
                    "DURATION": 300,
                    "SYSTIME": "2026-01-03 13:00:00",
                    "UPDATETIME": "12:45:00",
                },
                "marketdata_yields": {
                    "EFFECTIVEYIELD": "15.26",
                    "DURATION": 301,
                },
            },
        ],
    }


def test_stage_preserves_exact_values_without_claiming_admission():
    dataset = build_stage([report()])
    row = dataset["rows"][0]
    assert row["last_raw"] == "99.125"
    assert row["face_value_raw"] == "1000"
    assert row["settlement_face_value_raw"] == "900"
    assert row["accrued_interest_raw"] == "0"
    assert row["last_yield_raw"] == "15.25"
    assert row["effective_yield_raw"] == "15.26"
    assert row["last_duration_raw"] == "300"
    assert row["effective_duration_raw"] == "301"
    assert row["source_snapshot_id"] == "synthetic"
    assert row["wall_clock_gap_seconds"] == 900
    assert row["rub_cost_inputs_present"] is True
    assert row["purchase_admitted"] is False
    assert row["executable_price"] is False
    assert row["freshness"] == "UNKNOWN"
    assert row["event_age_seconds"] is None
    assert dataset["coverage"] == "UNKNOWN"
    assert dataset["summary"]["rub_cost_inputs_present"] == 1


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("FACEUNIT", "USD", "NON_RUB_OR_UNKNOWN_CURRENCY"),
        ("FACEVALUEONSETTLEDATE", None, "INVALID_SETTLEMENT_NOMINAL"),
        ("ACCRUEDINT", None, "INVALID_ACCRUED_INTEREST"),
        ("ACCRUEDINT", "-1", "INVALID_ACCRUED_INTEREST"),
        ("SETTLEDATE", "0000-00-00", "INVALID_SETTLEMENT_OR_MATURITY"),
        ("LOTSIZE", True, "INVALID_LOT_SIZE"),
    ],
)
def test_missing_or_invalid_cost_input_is_never_filled(field, value, reason):
    source = report()
    source["rows"][0]["securities"][field] = value
    row = build_stage([source])["rows"][0]
    assert row["rub_cost_inputs_present"] is False
    assert reason in row["diagnostics"]


def test_no_offer_and_no_last_are_not_replaced():
    source = report()
    source["rows"][0]["marketdata"].update(OFFER=None, LAST=None)
    row = build_stage([source])["rows"][0]
    assert row["offer_raw"] is None
    assert row["last_raw"] is None
    assert row["rub_cost_inputs_present"] is False
    assert "MISSING_OR_NONPOSITIVE_OFFER" in row["diagnostics"]


def test_cross_board_isin_is_retained_and_flagged():
    first = report()
    second = deepcopy(first)
    second["rows"][0]["boardid"] = "TQCB"
    dataset = build_stage([first, second])
    assert dataset["summary"]["rows"] == 2
    assert dataset["summary"]["unique_nonblank_isins"] == 1
    assert all("DUPLICATE_ISIN" in row["diagnostics"] for row in dataset["rows"])


def test_duplicate_board_key_rejected():
    with pytest.raises(ValueError, match="duplicate board"):
        build_stage([report(), report()])


def test_partial_and_crossed_quotes_diagnosed():
    source = report()
    source["status"] = "PARTIAL"
    source["rows"][0]["marketdata"]["BID"] = "100"
    row = build_stage([source])["rows"][0]
    assert "PARTIAL_SOURCE_OBSERVATION" in row["diagnostics"]
    assert "CROSSED_QUOTES" in row["diagnostics"]
    assert row["purchase_admitted"] is False
