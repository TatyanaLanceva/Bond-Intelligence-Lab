"""Synthetic tests for immutable bond schedule events."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.bond_schedule import (
    BondScheduleEvent,
    BondScheduleEventType,
)
from bond_intelligence.domain.source_metadata import SourceMetadata


@pytest.fixture
def metadata():
    return SourceMetadata(
        source_id="synthetic",
        dataset_id="bondization",
        retrieved_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
        schema_version="synthetic-v1",
        provenance="unit test",
    )


def test_coupon_event_preserves_zero_and_identity(metadata):
    event = BondScheduleEvent(
        secid="BOND1",
        event_type=BondScheduleEventType.COUPON,
        event_date=date(2026, 3, 1),
        amount=Decimal(0),
        percent=Decimal(0),
        amount_currency="RUB",
        metadata=metadata,
    )
    assert event.date_is_known
    assert event.amount == Decimal(0)
    assert event.logical_key[2] is BondScheduleEventType.COUPON


def test_offer_may_have_unknown_date(metadata):
    event = BondScheduleEvent(
        secid="BOND1",
        event_type=BondScheduleEventType.OFFER,
        event_date=None,
        amount=None,
        percent=None,
        amount_currency=None,
        metadata=metadata,
    )
    assert not event.date_is_known


def test_coupon_requires_date(metadata):
    with pytest.raises(ValueError, match="require event_date"):
        BondScheduleEvent(
            secid="BOND1",
            event_type=BondScheduleEventType.COUPON,
            event_date=None,
            amount=Decimal(1),
            percent=None,
            amount_currency="RUB",
            metadata=metadata,
        )


@pytest.mark.parametrize("value", [Decimal("NaN"), Decimal("Infinity"), -1])
def test_invalid_event_amount(metadata, value):
    with pytest.raises((ValueError, TypeError), match="amount"):
        BondScheduleEvent(
            secid="BOND1",
            event_type=BondScheduleEventType.OFFER,
            event_date=None,
            amount=value,
            percent=None,
            amount_currency="RUB",
            metadata=metadata,
        )
