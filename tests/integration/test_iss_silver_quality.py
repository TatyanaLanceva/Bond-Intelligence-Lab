"""Synthetic descriptive quality reports for Silver datasets."""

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
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset
from bond_intelligence.infrastructure.market_data.iss_silver_quality import (
    SilverQualityReport,
    profile_silver_dataset,
)


@pytest.fixture
def metadata():
    return SourceMetadata(
        source_id="synthetic",
        dataset_id="daily-history",
        retrieved_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
        schema_version="synthetic-v1",
        provenance="synthetic fixture",
    )


def _session(metadata, *, secid, boardid, trade_date, status, **overrides):
    values = {
        "secid": secid,
        "boardid": boardid,
        "trade_date": trade_date,
        "trading_status": status,
        "price_unit": PriceUnit.PERCENT_OF_NOMINAL,
        "open_price": None,
        "high_price": None,
        "low_price": None,
        "close_price": None,
        "weighted_avg_price": None,
        "volume": None,
        "volume_unit": VolumeUnit.SECURITIES,
        "turnover": None,
        "settlement_currency": "RUB",
        "num_trades": None,
        "nominal": None,
        "accrued_interest": None,
        "metadata": metadata,
    }
    values.update(overrides)
    return DailyMarketSession(**values)


def test_profile_counts_ranges_statuses_and_missing_values(metadata):
    dataset = SilverDataset(
        metadata=metadata,
        sessions=(
            _session(
                metadata,
                secid="A",
                boardid="B1",
                trade_date=date(2026, 1, 2),
                status=TradingStatus.TRADED,
                close_price=Decimal("100.25"),
                volume=Decimal(0),
                num_trades=2,
                nominal=Decimal("1000"),
            ),
            _session(
                metadata,
                secid="A",
                boardid="B1",
                trade_date=date(2026, 1, 3),
                status=TradingStatus.NO_TRADES,
                volume=Decimal(0),
            ),
            _session(
                metadata,
                secid="B",
                boardid="B2",
                trade_date=date(2026, 1, 4),
                status=TradingStatus.UNKNOWN,
                turnover=Decimal("0"),
                accrued_interest=Decimal("0"),
            ),
        ),
    )

    report = profile_silver_dataset(dataset)

    assert report.metadata == metadata
    assert report.row_count == 3
    assert report.instrument_count == 2
    assert report.board_count == 2
    assert report.date_count == 3
    assert report.first_trade_date == date(2026, 1, 2)
    assert report.last_trade_date == date(2026, 1, 4)
    assert report.trading_status_counts == (
        (TradingStatus.TRADED, 1),
        (TradingStatus.NO_TRADES, 1),
        (TradingStatus.UNKNOWN, 1),
    )
    assert report.unknown_status_count == 1
    assert report.missing_count("close_price") == 2
    assert report.missing_count("volume") == 1
    assert report.missing_count("turnover") == 2
    assert report.missing_count("accrued_interest") == 2


def test_zero_is_counted_as_present_and_empty_report_is_deterministic(metadata):
    report = profile_silver_dataset(SilverDataset(metadata=metadata, sessions=()))

    assert isinstance(report, SilverQualityReport)
    assert report.row_count == 0
    assert report.instrument_count == report.board_count == report.date_count == 0
    assert report.first_trade_date is report.last_trade_date is None
    assert report.trading_status_counts == (
        (TradingStatus.TRADED, 0),
        (TradingStatus.NO_TRADES, 0),
        (TradingStatus.UNKNOWN, 0),
    )
    assert all(count == 0 for _, count in report.missing_counts)


@pytest.mark.parametrize("field", ["unknown", "metadata", ""])
def test_unknown_missing_field_is_rejected(metadata, field):
    report = profile_silver_dataset(SilverDataset(metadata=metadata, sessions=()))
    with pytest.raises(ValueError, match="Unsupported Silver field"):
        report.missing_count(field)


def test_invalid_dataset_contract_is_rejected(metadata):
    with pytest.raises(TypeError, match="SilverDataset"):
        profile_silver_dataset(object())
    with pytest.raises(TypeError, match="tuple"):
        profile_silver_dataset(SilverDataset(metadata=metadata, sessions=[]))
