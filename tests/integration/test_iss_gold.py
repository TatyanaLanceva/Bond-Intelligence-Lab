"""Synthetic tests for the first Gold activity projection."""

from dataclasses import replace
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
from bond_intelligence.infrastructure.market_data.iss_gold import (
    GoldActivityDataset,
    GoldProjectionError,
    build_gold_activity,
)
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset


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


def test_build_gold_activity_groups_deterministically_and_preserves_missingness(
    metadata,
):
    dataset = SilverDataset(
        metadata=metadata,
        sessions=(
            _session(
                metadata,
                secid="B",
                boardid="B2",
                trade_date=date(2026, 1, 4),
                status=TradingStatus.TRADED,
                close_price=Decimal("99.10"),
                volume=Decimal("5"),
                turnover=Decimal("495.50"),
                num_trades=1,
            ),
            _session(
                metadata,
                secid="A",
                boardid="B1",
                trade_date=date(2026, 1, 3),
                status=TradingStatus.UNKNOWN,
                volume=Decimal("0"),
            ),
            _session(
                metadata,
                secid="A",
                boardid="B1",
                trade_date=date(2026, 1, 2),
                status=TradingStatus.NO_TRADES,
                volume=Decimal("0"),
            ),
            _session(
                metadata,
                secid="A",
                boardid="B1",
                trade_date=date(2026, 1, 4),
                status=TradingStatus.TRADED,
                close_price=Decimal("100.25"),
                weighted_avg_price=Decimal("100.10"),
                turnover=Decimal("1000"),
                num_trades=2,
            ),
        ),
    )

    gold = build_gold_activity(dataset)

    assert isinstance(gold, GoldActivityDataset)
    assert gold.metadata == metadata
    assert [(summary.secid, summary.boardid) for summary in gold.summaries] == [
        ("A", "B1"),
        ("B", "B2"),
    ]
    first = gold.summaries[0]
    assert first.first_trade_date == date(2026, 1, 2)
    assert first.last_trade_date == date(2026, 1, 4)
    assert first.session_count == 3
    assert first.traded_session_count == 1
    assert first.no_trade_session_count == 1
    assert first.unknown_session_count == 1
    assert first.close_price_observation_count == 1
    assert first.weighted_avg_price_observation_count == 1
    assert first.volume_observation_count == 2
    assert first.turnover_observation_count == 1
    assert first.num_trades_observation_count == 1


def test_zero_observations_are_present_and_empty_dataset_is_deterministic(metadata):
    session = _session(
        metadata,
        secid="A",
        boardid="B1",
        trade_date=date(2026, 1, 2),
        status=TradingStatus.NO_TRADES,
        close_price=Decimal("0"),
        volume=Decimal("0"),
        turnover=Decimal("0"),
        num_trades=0,
    )
    gold = build_gold_activity(SilverDataset(metadata, (session,)))
    summary = gold.summaries[0]
    assert summary.close_price_observation_count == 1
    assert summary.volume_observation_count == 1
    assert summary.turnover_observation_count == 1
    assert summary.num_trades_observation_count == 1

    empty = build_gold_activity(SilverDataset(metadata, ()))
    assert empty == GoldActivityDataset(metadata, ())


def test_duplicate_silver_key_is_rejected(metadata):
    session = _session(
        metadata,
        secid="A",
        boardid="B1",
        trade_date=date(2026, 1, 2),
        status=TradingStatus.UNKNOWN,
    )
    with pytest.raises(GoldProjectionError, match="Duplicate Silver session key"):
        build_gold_activity(SilverDataset(metadata, (session, session)))


def test_mismatched_row_provenance_or_date_is_rejected(metadata):
    other_metadata = replace(metadata, source_id="other")
    row = _session(
        other_metadata,
        secid="A",
        boardid="B1",
        trade_date=date(2026, 1, 2),
        status=TradingStatus.UNKNOWN,
    )
    with pytest.raises(GoldProjectionError, match="provenance"):
        build_gold_activity(SilverDataset(metadata, (row,)))

    invalid_date_row = _session(
        replace(metadata, data_date=date(2026, 1, 3)),
        secid="A",
        boardid="B1",
        trade_date=date(2026, 1, 2),
        status=TradingStatus.UNKNOWN,
    )
    with pytest.raises(GoldProjectionError, match="metadata date"):
        build_gold_activity(SilverDataset(metadata, (invalid_date_row,)))

    dataset_date = date(2026, 1, 3)
    dataset_metadata = replace(metadata, data_date=dataset_date)
    dataset_date_row = _session(
        replace(metadata, data_date=None),
        secid="A",
        boardid="B1",
        trade_date=date(2026, 1, 2),
        status=TradingStatus.UNKNOWN,
    )
    with pytest.raises(GoldProjectionError, match="dataset metadata date"):
        build_gold_activity(SilverDataset(dataset_metadata, (dataset_date_row,)))


def test_invalid_dataset_contract_is_rejected(metadata):
    with pytest.raises(TypeError, match="SilverDataset"):
        build_gold_activity(object())
    with pytest.raises(TypeError, match="tuple"):
        build_gold_activity(SilverDataset(metadata, []))
