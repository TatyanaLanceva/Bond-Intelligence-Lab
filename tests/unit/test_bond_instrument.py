"""Bond reference data: dates, typing, identifiers and immutability."""

from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain import BondInstrument, SourceMetadata


@pytest.fixture
def bond_kwargs():
    return dict(
        isin="ZZ0000000016",
        secid="SYNTH-12345",
        name="Synthetic bond",
        as_of_date=date(2024, 1, 15),
        nominal=Decimal("1000"),
        nominal_currency="RUB",
        coupon_rate=Decimal("0.05"),
        issue_date=date(2023, 1, 1),
        maturity_date=date(2030, 1, 1),
        is_active=True,
        metadata=SourceMetadata(
            source_id="synthetic",
            dataset_id="bonds",
            retrieved_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            schema_version="test-v1",
        ),
    )


def test_valid_creation(bond_kwargs):
    bond = BondInstrument(**bond_kwargs)
    for key, value in bond_kwargs.items():
        assert getattr(bond, key) == value
    assert bond.is_valid_isin
    assert not bond.is_zero_coupon
    assert bond.has_maturity_dates
    assert bond.logical_key == ("synthetic", "SYNTH-12345", date(2024, 1, 15))


def test_none_isin_and_unknown_parameters(bond_kwargs):
    bond = BondInstrument(
        **(
            bond_kwargs
            | dict(
                isin=None,
                name=None,
                nominal=None,
                nominal_currency=None,
                coupon_rate=None,
                issue_date=None,
                maturity_date=None,
                is_active=None,
            )
        )
    )
    assert bond.isin is None
    assert not bond.is_valid_isin
    assert bond.coupon_rate is None
    assert not bond.is_zero_coupon
    assert not bond.has_maturity_dates


def test_zero_coupon(bond_kwargs):
    bond = BondInstrument(**(bond_kwargs | {"coupon_rate": Decimal(0)}))
    assert bond.coupon_rate == Decimal(0)
    assert bond.is_zero_coupon


def test_amortization_and_retired_instrument(bond_kwargs):
    first = BondInstrument(**bond_kwargs)
    later = replace(
        first, as_of_date=date(2031, 1, 1), nominal=Decimal("500"), is_active=False
    )
    assert first.nominal == Decimal("1000")
    assert later.nominal == Decimal("500")
    assert first.logical_key != later.logical_key
    assert later.is_active is False


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("isin", "ZZ0000000017", ValueError),
        ("isin", 1, TypeError),
        ("secid", " ", ValueError),
        ("secid", 1, TypeError),
        ("name", 1, TypeError),
        ("as_of_date", datetime(2024, 1, 1), TypeError),
        ("nominal", 1000.0, TypeError),
        ("nominal", "1000", TypeError),
        ("nominal", Decimal("NaN"), ValueError),
        ("nominal", Decimal(0), ValueError),
        ("nominal_currency", 1, TypeError),
        ("nominal_currency", "", ValueError),
        ("coupon_rate", "0.05", TypeError),
        ("issue_date", "2023-01-01", TypeError),
        ("maturity_date", date(2023, 1, 1), ValueError),
        ("is_active", 1, TypeError),
        ("metadata", None, TypeError),
    ],
)
def test_invalid_field(bond_kwargs, field, value, error):
    with pytest.raises(error):
        BondInstrument(**(bond_kwargs | {field: value}))


def test_immutable(bond_kwargs):
    bond = BondInstrument(**bond_kwargs)
    with pytest.raises(FrozenInstanceError):
        bond.nominal = Decimal("500")
