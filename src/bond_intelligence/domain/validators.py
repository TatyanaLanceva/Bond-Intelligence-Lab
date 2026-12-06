"""Validation of already-normalized market data (no external conversions)."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal


def _to_decimal_finite(value: object, name: str) -> Decimal:
    """Require a finite Decimal; never parse external strings or numbers here."""
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be Decimal, got {type(value).__name__}")
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


def validate_nonempty_string(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str, got {type(value).__name__}")
    if not value.strip():
        raise ValueError(f"{name} must be non-empty")
    return value


def validate_optional_string(value: object, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str or None, got {type(value).__name__}")
    return value


def validate_isin_format(isin: str) -> str:
    """Validate the normalized ASCII format, separately from its check digit."""
    if not isinstance(isin, str):
        raise TypeError("isin must be str")
    if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin) is None:
        raise ValueError(
            "ISIN format invalid: expected two letters, nine characters, digit"
        )
    return isin


def validate_isin_check_digit(isin: str) -> str:
    """Expand letters in place, then apply Luhn to the entire digit string."""
    isin = validate_isin_format(isin)
    digits = "".join(str(ord(ch) - 55) if "A" <= ch <= "Z" else ch for ch in isin)
    total = 0
    for index, character in enumerate(reversed(digits)):
        digit = int(character)
        if index % 2:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    if total % 10:
        raise ValueError(f"ISIN check digit invalid for ISIN {isin}")
    return isin


def validate_nominal(nominal: Decimal | None) -> Decimal | None:
    return validate_positive_decimal(nominal, "nominal")


def validate_price_percent(price: Decimal | None) -> Decimal | None:
    """Require a finite Decimal if present; do not cap prices at 100%."""
    return None if price is None else _to_decimal_finite(price, "price")


def validate_positive_decimal(value: Decimal | None, name: str) -> Decimal | None:
    if value is None:
        return None
    result = _to_decimal_finite(value, name)
    if result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def validate_nonnegative_decimal(value: Decimal | None, name: str) -> Decimal | None:
    if value is None:
        return None
    result = _to_decimal_finite(value, name)
    if result < 0:
        raise ValueError(f"{name} must be non-negative")
    return result


def validate_coupon_rate(coupon: Decimal | None) -> Decimal | None:
    """None is unknown or not applicable; Decimal(0) is a known zero rate."""
    return None if coupon is None else _to_decimal_finite(coupon, "coupon_rate")


def validate_calendar_date(value: object, name: str) -> date:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise TypeError(f"{name} must be date, not datetime")
    return value


def validate_date_greater_than(
    earlier: date | None, later: date | None, field_name: str
) -> tuple[date | None, date | None]:
    if earlier is not None:
        validate_calendar_date(earlier, "earlier date")
    if later is not None:
        validate_calendar_date(later, field_name)
    if earlier is not None and later is not None and later <= earlier:
        raise ValueError(f"{field_name} must be after the earlier date")
    return earlier, later


def validate_currency(currency: str | None) -> str | None:
    """Allow an unknown currency; source-specific code mapping is external."""
    return None if currency is None else validate_nonempty_string(currency, "currency")


def validate_trading_status(mode: str) -> str:
    validate_nonempty_string(mode, "trading_status")
    if mode not in {"TRADED", "NO_TRADES", "UNKNOWN"}:
        raise ValueError(f"Invalid trading_status: {mode!r}")
    return mode


def validate_nonnegative_int(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be int or None, not bool")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")
    return value


def validate_aware_datetime(value: object, name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value
