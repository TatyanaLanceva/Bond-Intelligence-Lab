"""Offline tests for the bounded current-only diagnostic pilot."""

import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from bond_intelligence.domain import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    save_quote_snapshot,
)
from examples import fast_quote_pilot as pilot
from examples.bond_data_collector import BondCurrentQuoteRequest

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def payload(secid="SYNTH", board="TQOB", *, last=101.25):
    return json.dumps(
        {
            "securities": {
                "columns": ["SECID", "BOARDID", "FACEVALUE", "ACCINT"],
                "data": [[secid, "OTHER", 9999, 99], [secid, board, 1000, 3.25]],
            },
            "marketdata": {
                "columns": ["SECID", "BOARDID", "LAST", "BID", "TIME"],
                "data": [[secid, board, last, None, "14:30:00"]],
            },
        }
    ).encode()


def inspect(raw):
    return pilot.inspect_quote(raw, secid="SYNTH", board="TQOB", retrieved_at=NOW)


def test_values_are_raw_and_time_is_not_inferred():
    row = inspect(payload())
    assert row["marketdata"]["LAST"] == "101.25"
    assert row["marketdata"]["BID"] is None
    assert row["marketdata"]["TIME"] == "14:30:00"
    assert row["securities"]["FACEVALUE"] == 1000
    assert row["securities"]["ACCINT"] == "3.25"
    assert row["marketdata_yields"] is None
    assert row["freshness"] == "UNKNOWN"
    assert row["event_age_seconds"] is None
    assert row["executable_price"] is False
    assert row["retrieved_at"] == NOW.isoformat()


@pytest.mark.parametrize("price", [None, 0])
def test_null_and_zero_are_distinct(price):
    assert inspect(payload(last=price))["marketdata"]["LAST"] == price


def test_wrong_board_rejected():
    with pytest.raises(ValueError, match="market row missing"):
        inspect(payload(board="OTHER"))


def test_wrong_reference_board_not_used():
    document = json.loads(payload())
    document["securities"]["data"] = [["SYNTH", "OTHER", 9999, 99]]
    assert inspect(json.dumps(document).encode())["securities"] is None


def test_duplicate_market_row_rejected():
    document = json.loads(payload())
    rows = document["marketdata"]["data"]
    rows.append(rows[0])
    with pytest.raises(ValueError, match="duplicate exact board"):
        inspect(json.dumps(document).encode())


def test_naive_timestamp_rejected():
    with pytest.raises(ValueError, match="timezone aware"):
        pilot.inspect_quote(
            payload(),
            secid="SYNTH",
            board="TQOB",
            retrieved_at=NOW.replace(tzinfo=None),
        )


class FakeCollector:
    def __init__(self, root):
        self.bronze_root = root / "bronze"
        self.calls = []

    def collect_current_quote(self, request):
        self.calls.append(request.secid)
        if request.secid == "FAIL":
            raise TimeoutError("synthetic timeout")
        snapshot_id = save_quote_snapshot(
            self.bronze_root,
            payload(request.secid, request.boardid),
            SourceMetadata(
                "moex_iss",
                f"current:{request.secid}:{request.boardid}",
                NOW,
                schema_version="fixture",
            ),
        )
        return SimpleNamespace(bronze_snapshot_id=snapshot_id)


def test_partial_failure_does_not_stop_later_pair(tmp_path):
    collector = FakeCollector(tmp_path)
    pauses = []
    requests = [
        BondCurrentQuoteRequest(secid, "TQOB") for secid in ("FIRST", "FAIL", "LAST")
    ]
    path, report = pilot.run_pilot(tmp_path, requests, collector, pause=pauses.append)
    assert collector.calls == ["FIRST", "FAIL", "LAST"]
    assert pauses == [1, 1]
    assert report["status"] == "PARTIAL_OR_FAILED"
    assert [row["status"] for row in report["rows"]] == [
        "OBSERVED",
        "ERROR",
        "OBSERVED",
    ]
    assert report["rows"][1]["error_type"] == "TimeoutError"
    assert json.loads(path.read_text()) == report
    second, _ = pilot.run_pilot(tmp_path, requests[:1], collector, pause=pauses.append)
    assert second != path and path.exists()


@pytest.mark.parametrize("count", [0, 2, 4])
def test_invalid_scope_rejected_before_fetch(tmp_path, count):
    collector = FakeCollector(tmp_path)
    requests = [BondCurrentQuoteRequest("SYNTH", "TQOB")] * count
    with pytest.raises(ValueError, match="unique"):
        pilot.run_pilot(tmp_path, requests, collector)
    assert collector.calls == []


def test_live_gate(tmp_path, monkeypatch):
    monkeypatch.delenv("MOEX_ISS_PERMISSION_EVIDENCE", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "pilot",
            "--root",
            str(tmp_path),
            "--pair",
            "SYNTH",
            "TQOB",
            "--confirm-live",
        ],
    )
    with pytest.raises(SystemExit):
        pilot.main()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("accrued, expected", [(None, None), (0, 0), (2.75, "2.75")])
def test_accrued_interest_and_settlement_fields(accrued, expected):
    document = json.loads(payload())
    reference = document["securities"]
    reference["columns"].extend(
        ["ACCRUEDINT", "SETTLEDATE", "FACEVALUEONSETTLEDATE", "COUPONVALUE"]
    )
    reference["data"][0].extend([99, "2027-01-03", 9999, 99])
    reference["data"][1].extend([accrued, "2027-01-04", 900, 12.5])
    row = inspect(json.dumps(document).encode())
    fields = row["securities"]
    assert fields["ACCRUEDINT"] == expected
    assert fields["ACCINT"] == "3.25"
    assert fields["SETTLEDATE"] == "2027-01-04"
    assert fields["FACEVALUEONSETTLEDATE"] == 900
    assert fields["COUPONVALUE"] == "12.5"
    assert row["semantics_confirmed"] is False


def test_absent_accruedint_is_not_filled():
    assert "ACCRUEDINT" not in inspect(payload())["securities"]
