"""Synthetic tests for the local Bronze/Silver archive analyzer."""

import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    PriceUnit,
    TradingStatus,
    VolumeUnit,
)
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    save_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    save_silver_dataset,
)
from examples.analyze_bond_archives import ArchiveAnalysisError, analyze_archives


def _metadata(dataset_id: str) -> SourceMetadata:
    return SourceMetadata(
        source_id="moex_iss",
        dataset_id=dataset_id,
        retrieved_at=datetime(2026, 12, 12, tzinfo=timezone.utc),
        schema_version="test-v1",
        provenance="synthetic test data",
    )


def _current_payload() -> bytes:
    return (
        b'{"securities":{"columns":["SECID","BOARDID","BID","OFFER",'
        b'"YIELD","YIELDATPREVWAPRICE"],"data":['
        b'["SYNTH","TQOB",99.8,100.2,12.34,12.5]]},'
        b'"marketdata":{"columns":["SECID","BOARDID","LAST","BID",'
        b'"OFFER","YIELD","YIELDATPREVWAPRICE"],"data":['
        b'["SYNTH","TQOB",100.1,99.9,100.3,12.3,12.4]]},'
        b'"marketdata_yields":{"columns":["SECID","BOARDID","YIELD"],'
        b'"data":[["SYNTH","TQOB",12.31]]}}'
    )


def _session(metadata: SourceMetadata, trade_date: date, *, close, volume):
    status = TradingStatus.TRADED if volume else TradingStatus.NO_TRADES
    return DailyMarketSession(
        secid="SYNTH",
        boardid="TQOB",
        trade_date=trade_date,
        trading_status=status,
        price_unit=PriceUnit.PERCENT_OF_NOMINAL,
        open_price=close,
        high_price=close,
        low_price=close,
        close_price=close,
        weighted_avg_price=close,
        volume=volume,
        volume_unit=VolumeUnit.SECURITIES,
        turnover=None,
        settlement_currency=None,
        num_trades=1 if volume else None,
        nominal=None,
        accrued_interest=None,
        metadata=metadata,
    )


def _write_fixture(tmp_path):
    bronze_root = tmp_path / "bronze"
    silver_root = tmp_path / "silver"
    current_metadata = _metadata("current:SYNTH:TQOB")
    current_id = save_quote_snapshot(bronze_root, _current_payload(), current_metadata)
    history_metadata = _metadata("history:SYNTH:TQOB")
    sessions = (
        _session(
            history_metadata,
            date(2026, 12, 1),
            close=Decimal("100"),
            volume=Decimal("5"),
        ),
        _session(
            history_metadata,
            date(2026, 12, 2),
            close=Decimal("0"),
            volume=Decimal("0"),
        ),
        _session(history_metadata, date(2026, 12, 3), close=None, volume=None),
    )
    silver_id = save_silver_dataset(
        silver_root, SilverDataset(history_metadata, sessions)
    )
    current_summary = tmp_path / "current.json"
    history_summary = tmp_path / "history.json"
    current_summary.write_text(
        json.dumps(
            {
                "results": [
                    {
                        "secid": "SYNTH",
                        "boardid": "TQOB",
                        "marketdata_rows": 1,
                        "securities_rows": 1,
                        "marketdata_yields_rows": 1,
                        "response_bytes": len(_current_payload()),
                        "bronze_snapshot_id": current_id,
                        "error": None,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    history_summary.write_text(
        json.dumps(
            {
                "results": [
                    {
                        "secid": "SYNTH",
                        "boardid": "TQOB",
                        "from_date": "2026-12-01",
                        "till_date": "2026-12-03",
                        "row_count": 3,
                        "bronze_snapshot_id": "history-bronze",
                        "silver_snapshot_id": silver_id,
                        "error": None,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return bronze_root, silver_root, current_summary, history_summary


def test_analyzer_extracts_current_values_and_history_metrics(tmp_path):
    bronze_root, silver_root, current_summary, history_summary = _write_fixture(
        tmp_path
    )

    report = analyze_archives(
        current_summary_path=current_summary,
        history_summary_path=history_summary,
        bronze_root=bronze_root,
        silver_root=silver_root,
    )

    assert report["current"]["marketdata"]["LAST"] == "100.1"
    assert report["current"]["marketdata"]["BID"] == "99.9"
    assert report["current"]["marketdata"]["OFFER"] == "100.3"
    assert report["current"]["marketdata"]["YIELD"] == "12.3"
    assert report["current"]["securities"]["BID"] == "99.8"
    assert report["current"]["marketdata_yields"]["YIELD"] == "12.31"
    assert report["current"]["endpoint"].endswith(
        "/engines/stock/markets/bonds/boards/TQOB/securities/SYNTH.json?iss.meta=off"
    )
    assert report["history"]["session_count"] == 3
    assert report["history"]["first_trade_date"] == "2026-12-01"
    assert report["history"]["last_trade_date"] == "2026-12-03"
    assert report["history"]["nonzero_close_price"] == 1
    assert report["history"]["nonzero_volume"] == 1
    assert report["history"]["endpoint"].endswith(
        "/history/engines/stock/markets/bonds/boards/TQOB/securities/SYNTH.json"
        "?iss.meta=off&from=2026-12-01&till=2026-12-03"
    )


def test_analyzer_rejects_summary_count_mismatch(tmp_path):
    bronze_root, silver_root, current_summary, history_summary = _write_fixture(
        tmp_path
    )
    value = json.loads(history_summary.read_text(encoding="utf-8"))
    value["results"][0]["row_count"] = 2
    history_summary.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(ArchiveAnalysisError, match="row_count"):
        analyze_archives(
            current_summary_path=current_summary,
            history_summary_path=history_summary,
            bronze_root=bronze_root,
            silver_root=silver_root,
        )
