"""Independent checks of normalized market-data validators."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from bond_intelligence.domain.validators import (
    _to_decimal_finite,
    validate_coupon_rate,
    validate_currency,
    validate_date_greater_than,
    validate_isin_check_digit,
    validate_isin_format,
    validate_nominal,
    validate_positive_decimal,
    validate_price_percent,
    validate_trading_status,
)


def test_valid_decimal():
    value = Decimal("1.5")
    assert _to_decimal_finite(value, "test") is value


@pytest.mark.parametrize("value", [1, "1.5", True, False, 1.0, None])
def test_non_decimal_rejected(value):
    with pytest.raises(TypeError):
        _to_decimal_finite(value, "test")


@pytest.mark.parametrize("value", ["NaN", "sNaN", "Infinity", "-Infinity"])
def test_nonfinite_rejected(value):
    with pytest.raises(ValueError, match="finite"):
        _to_decimal_finite(Decimal(value), "test")


@pytest.mark.parametrize(
    "isin", ["ZZ0000000016", "XS0000000017", "US0000000010", "RU000A0JXV96"]
)
def test_format_and_correct_check_digit(isin):
    assert validate_isin_format(isin) == isin
    assert validate_isin_check_digit(isin) == isin


@pytest.mark.parametrize(
    "isin",
    ["ZZ0000000017", "XS0000000018", "US0000000011", "RU000A0JXV97"],
)
def test_incorrect_check_digit(isin):
    assert validate_isin_format(isin) == isin
    with pytest.raises(ValueError, match="check digit"):
        validate_isin_check_digit(isin)


@pytest.mark.parametrize(
    "isin",
    [
        "zz0000000016",
        "ZZ000000001",
        "123456789012",
        "ZZ00000000166",
        "ZZ0000000016\n",
        "Z10000000016",
        "ZŽ0000000016",
    ],
)
def test_invalid_format(isin):
    with pytest.raises(ValueError, match="format"):
        validate_isin_format(isin)
    with pytest.raises(ValueError, match="format"):
        validate_isin_check_digit(isin)


def test_isin_wrong_type():
    with pytest.raises(TypeError):
        validate_isin_format(123)


@pytest.mark.parametrize("value", [0, "1000", 1000.0, True])
def test_nominal_rejects_non_decimal(value):
    with pytest.raises(TypeError):
        validate_nominal(value)


@pytest.mark.parametrize("value", [Decimal(0), Decimal(-1)])
def test_nominal_must_be_positive(value):
    with pytest.raises(ValueError, match="positive"):
        validate_nominal(value)


@pytest.mark.parametrize("value", ["98.50", "100", "105.50"])
def test_price_accepts_premium(value):
    assert validate_price_percent(Decimal(value)) == Decimal(value)


def test_optional_and_zero_values():
    assert validate_nominal(None) is None
    assert validate_positive_decimal(None, "test") is None
    assert validate_coupon_rate(None) is None
    assert validate_coupon_rate(Decimal(0)) == Decimal(0)
    assert validate_price_percent(None) is None
    assert validate_currency(None) is None


def test_dates_type_checked_individually():
    with pytest.raises(TypeError):
        validate_date_greater_than(datetime(2024, 1, 1), None, "maturity_date")
    with pytest.raises(ValueError):
        validate_date_greater_than(date(2024, 1, 1), date(2024, 1, 1), "maturity_date")


def test_invalid_status_and_currency():
    with pytest.raises(ValueError):
        validate_trading_status("INVALID")
    with pytest.raises(TypeError):
        validate_currency(123)
    with pytest.raises(ValueError):
        validate_currency(" ")
