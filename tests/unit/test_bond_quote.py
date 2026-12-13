"""Synthetic tests for the immutable quote snapshot model."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.bond_quote import BondQuoteSnapshot, QuotePriceSource
from bond_intelligence.domain.daily_market_session import PriceUnit, VolumeUnit
from bond_intelligence.domain.source_metadata import SourceMetadata


@pytest.fixture
def metadata():
    return SourceMetadata(
        source_id="synthetic",
        dataset_id="quotes",
        retrieved_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
        schema_version="synthetic-v1",
        provenance="unit test",
    )


def test_snapshot_invariants_and_identity(metadata):
    result = BondQuoteSnapshot(
        secid="BOND1",
        boardid="BOARD",
        price_unit=PriceUnit.PERCENT_OF_NOMINAL,
        selected_price=Decimal("101.25"),
        price_source=QuotePriceSource.LAST,
        bid_price=Decimal("101"),
        offer_price=Decimal("101.5"),
        yield_percent=Decimal("8.5"),
        duration_days=Decimal("120"),
        volume=Decimal("10"),
        volume_unit=VolumeUnit.LOTS,
        turnover=Decimal("1012.5"),
        settlement_currency="RUB",
        num_trades=2,
        nominal=Decimal("1000"),
        accrued_interest=Decimal("12.5"),
        metadata=metadata,
    )
    assert result.logical_key == ("synthetic", "BOND1", "BOARD")
    assert result.has_selected_price


def test_none_price_source_is_explicit(metadata):
    result = BondQuoteSnapshot(
        secid="BOND1",
        boardid="BOARD",
        price_unit=PriceUnit.UNKNOWN,
        selected_price=None,
        price_source=QuotePriceSource.NONE,
        bid_price=None,
        offer_price=None,
        yield_percent=None,
        duration_days=None,
        volume=None,
        volume_unit=None,
        turnover=None,
        settlement_currency=None,
        num_trades=None,
        nominal=None,
        accrued_interest=None,
        metadata=metadata,
    )
    assert not result.has_selected_price


@pytest.mark.parametrize(
    ("selected_price", "price_source"),
    [(None, QuotePriceSource.LAST), (Decimal("1"), QuotePriceSource.NONE)],
)
def test_price_source_pair_must_be_consistent(metadata, selected_price, price_source):
    with pytest.raises(ValueError, match="price source"):
        BondQuoteSnapshot(
            secid="BOND1",
            boardid="BOARD",
            price_unit=PriceUnit.UNKNOWN,
            selected_price=selected_price,
            price_source=price_source,
            bid_price=None,
            offer_price=None,
            yield_percent=None,
            duration_days=None,
            volume=None,
            volume_unit=None,
            turnover=None,
            settlement_currency=None,
            num_trades=None,
            nominal=None,
            accrued_interest=None,
            metadata=metadata,
        )
