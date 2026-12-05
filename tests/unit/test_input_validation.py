"""QA-005: explicit input validation using synthetic cash flows."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from bond_intelligence.domain import (
    CashFlow,
    discount_factor,
    future_value,
    npv,
    present_value,
    xirr,
    xnpv,
)


def _flows():
    return [
        CashFlow(date(2023, 1, 1), Decimal("-1000")),
        CashFlow(date(2024, 1, 1), Decimal("1150")),
    ]


def test_calendar_date_accepted():
    assert CashFlow(date(2023, 1, 1), Decimal("1")).date == date(2023, 1, 1)


@pytest.mark.parametrize("invalid_date", [datetime(2023, 1, 1), True, "2023-01-01"])
def test_invalid_cashflow_date(invalid_date):
    with pytest.raises(TypeError):
        CashFlow(invalid_date, Decimal("1"))


@pytest.mark.parametrize("invalid_amount", [True, False, 1.0, 1, "1"])
def test_invalid_cashflow_amount_type(invalid_amount):
    with pytest.raises(TypeError):
        CashFlow(date(2023, 1, 1), invalid_amount)


@pytest.mark.parametrize("invalid_amount", ["NaN", "sNaN", "Infinity", "-Infinity"])
def test_nonfinite_cashflow_amount(invalid_amount):
    with pytest.raises(ValueError):
        CashFlow(date(2023, 1, 1), Decimal(invalid_amount))


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_discount_rate_type(invalid):
    with pytest.raises(TypeError):
        discount_factor(invalid, 1)


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_present_value_amount_type(invalid):
    with pytest.raises(TypeError):
        present_value(invalid, Decimal("0.1"), 1)


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_present_value_rate_type(invalid):
    with pytest.raises(TypeError):
        present_value(Decimal("100"), invalid, 1)


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_future_value_amount_type(invalid):
    with pytest.raises(TypeError):
        future_value(invalid, Decimal("0.1"), 1)


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_future_value_rate_type(invalid):
    with pytest.raises(TypeError):
        future_value(Decimal("100"), invalid, 1)


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_npv_amount_type(invalid):
    with pytest.raises(TypeError):
        npv(Decimal("0.1"), [invalid])


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_npv_rate_type(invalid):
    with pytest.raises(TypeError):
        npv(invalid, [Decimal("100")])


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_xnpv_rate_type(invalid):
    with pytest.raises(TypeError):
        xnpv(invalid, _flows())


@pytest.mark.parametrize("invalid", [True, False, 0.1])
def test_invalid_xirr_tolerance_type(invalid):
    with pytest.raises(TypeError):
        xirr(_flows(), tolerance=invalid)


@pytest.mark.parametrize("invalid", ["0", "-1", "NaN", "Infinity", "-Infinity"])
def test_invalid_xirr_tolerance_value(invalid):
    with pytest.raises(ValueError):
        xirr(_flows(), tolerance=Decimal(invalid))


@pytest.mark.parametrize("invalid", [True, False, 1.0, Decimal("1"), "1"])
def test_invalid_xirr_iteration_type(invalid):
    with pytest.raises(TypeError):
        xirr(_flows(), max_iterations=invalid)


@pytest.mark.parametrize("invalid", [0, -1])
def test_invalid_xirr_iteration_count(invalid):
    with pytest.raises(ValueError):
        xirr(_flows(), max_iterations=invalid)


def test_existing_decimal_int_and_string_support():
    assert future_value(100, "0.1", 1) == Decimal("110")
    assert present_value("100", 0, 1) == Decimal("100")
    assert discount_factor(Decimal("0"), 1) == Decimal("1")
