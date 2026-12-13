"""Synthetic domain tests for the candidate IZI paper snapshot."""

from dataclasses import FrozenInstanceError
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain import IziPaperSnapshot, PriceUnit, SourceMetadata


@pytest.fixture
def metadata():
    return SourceMetadata(
        source_id="synthetic-izi",
        dataset_id="paper-card",
        retrieved_at=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
        schema_version="candidate-v1",
        provenance="synthetic fixture",
    )


def test_snapshot_keeps_unknowns_and_zero_values(metadata):
    snapshot = IziPaperSnapshot(
        identifier="SU00000SYNTH",
        name="Synthetic bond",
        quote_date=date(2026, 12, 10),
        price=Decimal("0"),
        price_unit=PriceUnit.CURRENCY,
        accrued_interest=Decimal("0"),
        nominal=Decimal("1000"),
        nominal_currency="RUB",
        yield_to_maturity=None,
        metadata=metadata,
    )

    assert snapshot.price == Decimal("0")
    assert snapshot.accrued_interest == Decimal("0")
    assert snapshot.logical_key == (
        "synthetic-izi",
        "SU00000SYNTH",
        date(2026, 12, 10),
    )
    assert not snapshot.has_yield_to_maturity


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("identifier", " ", ValueError),
        ("identifier", " SU00000SYNTH", ValueError),
        ("price", 1, TypeError),
        ("price_unit", "CURRENCY", TypeError),
        ("nominal", Decimal("0"), ValueError),
        ("nominal_currency", 1, TypeError),
        ("yield_to_maturity", Decimal("NaN"), ValueError),
        ("quote_date", datetime(2026, 12, 10), TypeError),
    ],
)
def test_snapshot_validates_normalized_fields(metadata, field, value, error):
    kwargs = dict(
        identifier="SU00000SYNTH",
        name=None,
        quote_date=None,
        price=None,
        price_unit=PriceUnit.UNKNOWN,
        accrued_interest=None,
        nominal=None,
        nominal_currency=None,
        yield_to_maturity=None,
        metadata=metadata,
    )
    kwargs[field] = value
    with pytest.raises(error):
        IziPaperSnapshot(**kwargs)


def test_snapshot_rejects_conflicting_metadata_date(metadata):
    metadata = SourceMetadata(
        source_id=metadata.source_id,
        dataset_id=metadata.dataset_id,
        retrieved_at=metadata.retrieved_at,
        schema_version=metadata.schema_version,
        data_date=date(2026, 12, 9),
    )
    with pytest.raises(ValueError, match="quote_date conflicts"):
        IziPaperSnapshot(
            identifier="SU00000SYNTH",
            name=None,
            quote_date=date(2026, 12, 10),
            price=None,
            price_unit=PriceUnit.UNKNOWN,
            accrued_interest=None,
            nominal=None,
            nominal_currency=None,
            yield_to_maturity=None,
            metadata=metadata,
        )


def test_snapshot_is_immutable(metadata):
    snapshot = IziPaperSnapshot(
        identifier="SU00000SYNTH",
        name=None,
        quote_date=None,
        price=None,
        price_unit=PriceUnit.UNKNOWN,
        accrued_interest=None,
        nominal=None,
        nominal_currency=None,
        yield_to_maturity=Decimal("7.25"),
        metadata=metadata,
    )
    assert snapshot.has_yield_to_maturity
    with pytest.raises(FrozenInstanceError):
        snapshot.price = Decimal("100")
