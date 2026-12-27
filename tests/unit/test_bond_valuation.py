"""Analytical checks of synthetic single-bond prices and yield risk."""

from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, Inexact, Rounded, localcontext

import pytest

from bond_intelligence.domain.bond_valuation import value_bond
from bond_intelligence.domain.cashflows import CashFlow

SETTLEMENT = date(2024, 1, 1)


def _payment(days, amount):
    return CashFlow(SETTLEMENT + timedelta(days=days), Decimal(amount))


def _value(**overrides):
    args = {
        "settlement": SETTLEMENT,
        "outstanding": Decimal("1000"),
        "clean_price_pct": Decimal("98"),
        "accrued": Decimal("20"),
        "payments": (_payment(365, "100"), _payment(730, "1100")),
        "shock_bps": 100,
    }
    return value_bond(**(args | overrides))


def test_two_year_par_dirty_price_and_exact_repricing():
    # P(y) = 100/(1+y) + 1100/(1+y)^2. At y = 10%, P = 1000.
    result = _value()
    assert result.clean_amount == 980
    assert result.dirty_amount == 1000
    assert abs(result.annual_yield - Decimal("0.10")) < Decimal("1e-18")
    assert abs(result.modified_duration - Decimal(210) / 121) < Decimal("1e-18")
    assert abs(result.convexity - Decimal(6200) / 1331) < Decimal("1e-18")
    expected = 100 / Decimal("1.11") + 1100 / Decimal("1.11") ** 2
    assert abs(result.shocked_amount - expected) < Decimal("1e-15")


def test_leap_year_zero_coupon_and_basis_point_conversion():
    result = _value(payments=(_payment(366, "1150"),), shock_bps=1)
    years = Decimal(366) / 365
    growth = Decimal("1.15") ** (1 / years)
    assert abs(result.annual_yield - (growth - 1)) < Decimal("1e-18")
    assert abs(result.modified_duration - years / growth) < Decimal("1e-18")
    assert abs(result.convexity - years * (years + 1) / growth**2) < Decimal("1e-18")
    expected = 1150 / (growth + Decimal("0.0001")) ** years
    assert abs(result.shocked_amount - expected) < Decimal("1e-15")


def test_outstanding_principal_and_negative_yield():
    result = _value(
        outstanding=Decimal(450),
        clean_price_pct=Decimal(110),
        accrued=Decimal(5),
        payments=(_payment(365, "450"),),
        shock_bps=10_000,
    )
    assert result.clean_amount == 495
    assert result.dirty_amount == 500
    assert abs(result.annual_yield - Decimal("-0.1")) < Decimal("1e-18")
    assert abs(result.shocked_amount - 450 / Decimal("1.9")) < Decimal("1e-15")


def test_separate_same_day_receipts_and_zero_payments():
    flows = (
        _payment(730, "1000"),
        _payment(20, "0"),
        _payment(365, "100"),
        _payment(730, "100"),
    )
    split = _value(payments=flows)
    combined = _value()
    assert split.annual_yield == combined.annual_yield
    assert abs(split.modified_duration - combined.modified_duration) < Decimal("1e-18")
    assert abs(split.convexity - combined.convexity) < Decimal("1e-18")
    assert abs(split.shocked_amount - combined.shocked_amount) < Decimal("1e-15")


def test_valuation_ignores_ambient_decimal_context():
    expected = _value()
    with localcontext() as caller:
        caller.prec = 3
        caller.Emax = 2
        caller.rounding = ROUND_DOWN
        caller.traps[Inexact] = caller.traps[Rounded] = True
        caller.clear_flags()
        assert _value() == expected
        assert not any(caller.flags.values())


@pytest.mark.parametrize(
    "invalid",
    [
        {"settlement": datetime(2024, 1, 1)},
        {"outstanding": 1000},
        {"clean_price_pct": 98.0},
        {"accrued": None},
        {"payments": [_payment(365, "1000")]},
        {"payments": (Decimal(1000),)},
        {"shock_bps": True},
        {"shock_bps": Decimal("1")},
    ],
)
def test_invalid_types(invalid):
    with pytest.raises(TypeError):
        _value(**invalid)


@pytest.mark.parametrize(
    "invalid",
    [
        {"outstanding": Decimal(0)},
        {"outstanding": Decimal("Infinity")},
        {"clean_price_pct": Decimal(-1)},
        {"clean_price_pct": Decimal(0)},
        {"clean_price_pct": Decimal("NaN")},
        {"accrued": Decimal("-0.01")},
        {"accrued": Decimal("sNaN")},
        {"payments": ()},
        {"payments": (_payment(365, "0"),)},
        {"payments": (_payment(0, "1"), _payment(365, "1000"))},
        {"payments": (_payment(-1, "1"), _payment(365, "1000"))},
        {"payments": (_payment(365, "-1"), _payment(365, "1000"))},
        {"shock_bps": 0},
        {"shock_bps": 10_001},
    ],
)
def test_invalid_values(invalid):
    with pytest.raises(ValueError):
        _value(**invalid)


def test_unbracketed_rate_is_reported():
    with pytest.raises(ValueError, match="upper search bound"):
        _value(payments=(_payment(1, "2000"),))


def test_out_of_range_prices_fail_explicitly():
    with pytest.raises(ValueError, match="numeric range"):
        _value(outstanding=Decimal("1e999999"))
    with pytest.raises(ValueError, match="underflow"):
        _value(
            outstanding=Decimal("1e-1000030"),
            clean_price_pct=Decimal(100),
            accrued=Decimal(0),
            payments=(_payment(365, "1e-1000030"),),
        )
