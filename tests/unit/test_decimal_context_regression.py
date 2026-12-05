"""Independent QA-003/004 regression tests using synthetic flows."""

from datetime import date, timedelta
from decimal import (
    ROUND_DOWN,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    Rounded,
    getcontext,
    localcontext,
)

import pytest

from bond_intelligence.domain.cashflows import CashFlow
from bond_intelligence.domain.financial_math import (
    discount_factor,
    future_value,
    npv,
    present_value,
    xirr,
    xnpv,
)


def _flows(start: str, end: str, days: int) -> list[CashFlow]:
    first = date(2023, 1, 1)
    return [
        CashFlow(first, Decimal(start)),
        CashFlow(first + timedelta(days=days), Decimal(end)),
    ]


def _snapshot(ctx: Context) -> tuple:
    return (
        ctx.prec,
        ctx.rounding,
        ctx.Emin,
        ctx.Emax,
        ctx.clamp,
        ctx.capitals,
        dict(ctx.flags),
        dict(ctx.traps),
    )


@pytest.mark.parametrize("precision", [6, 10, 28, 50])
@pytest.mark.parametrize("days", [360, 364, 365, 366])
@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("-1000", "1150"),
        ("-1", "1.15"),
        ("-1e-20", "1.15e-20"),
        ("-1e20", "1.15e20"),
    ],
)
def test_xirr_scale_and_context(precision, days, start, end):
    flows = _flows(start, end, days)
    with localcontext(Context(prec=70)):
        expected = Decimal("1.15") ** (Decimal(365) / Decimal(days)) - 1
    with localcontext() as caller:
        caller.prec = precision
        caller.rounding = ROUND_DOWN
        caller.Emin = -9
        caller.Emax = 9
        caller.traps[Inexact] = True
        caller.traps[Rounded] = True
        before = _snapshot(getcontext())
        actual = xirr(flows)
        assert _snapshot(getcontext()) == before
    with localcontext(Context(prec=70)):
        assert abs(actual - expected) < Decimal("1e-10")


@pytest.mark.parametrize("precision", [6, 10, 28, 50])
def test_other_functions_do_not_inherit_context(precision):
    rate = Decimal("0.10")
    amount = Decimal("1210")
    amounts = [Decimal("110"), Decimal("121")]
    flows = _flows("-1000", "1150", 364)
    with localcontext(Context(prec=28)):
        expected = (
            discount_factor(rate, 2),
            present_value(amount, rate, 2),
            future_value(amount, rate, 2),
            npv(rate, amounts),
            xnpv(rate, flows),
        )
    with localcontext() as caller:
        caller.prec = precision
        caller.rounding = ROUND_DOWN
        caller.traps[Inexact] = True
        caller.traps[Rounded] = True
        before = _snapshot(getcontext())
        actual = (
            discount_factor(rate, 2),
            present_value(amount, rate, 2),
            future_value(amount, rate, 2),
            npv(rate, amounts),
            xnpv(rate, flows),
        )
        assert _snapshot(getcontext()) == before
    assert actual == expected


@pytest.mark.parametrize(
    ("end", "expected"),
    [
        ("900", "-0.1"),
        ("1000", "0"),
        ("1150", "0.15"),
        ("2000", "1"),
        ("2500", "1.5"),
        ("11000", "10"),
        ("0.0001", "-0.9999999"),
        ("0.001", "-0.999999"),
    ],
)
def test_boundary_and_rate_accuracy(end, expected):
    result = xirr(_flows("-1000", end, 365))
    assert result > Decimal("-1")
    assert abs(result - Decimal(expected)) < Decimal("1e-10")


def test_iteration_exhaustion_is_error():
    with pytest.raises(ValueError, match="did not converge"):
        xirr(_flows("-1000", "1150", 365), max_iterations=1)


def test_same_date_aggregation_uses_internal_context():
    first = date(2023, 1, 1)
    flows = [
        CashFlow(first, Decimal("-1000000000")),
        CashFlow(first, Decimal("999999000")),
        CashFlow(first + timedelta(days=365), Decimal("1150")),
    ]
    with localcontext() as caller:
        caller.prec = 6
        result = xirr(flows)
    assert abs(result - Decimal("0.15")) < Decimal("1e-10")


def test_invalid_decimal_text_does_not_change_caller_flags():
    with localcontext() as caller:
        caller.traps[InvalidOperation] = False
        before = _snapshot(getcontext())
        with pytest.raises(ValueError):
            discount_factor("not-a-rate", 1)
        assert _snapshot(getcontext()) == before


def test_public_xnpv_is_monetary():
    rate = Decimal("0")
    assert xnpv(rate, _flows("-1e-20", "1.15e-20", 365)) == Decimal("1.5e-21")
    assert xnpv(rate, _flows("-1e20", "1.15e20", 365)) == Decimal("1.5e19")
