"""Immutable bond identification and dated reference parameters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .source_metadata import SourceMetadata
from .validators import (
    validate_calendar_date,
    validate_coupon_rate,
    validate_currency,
    validate_date_greater_than,
    validate_isin_check_digit,
    validate_isin_format,
    validate_nominal,
    validate_nonempty_string,
    validate_optional_string,
)


@dataclass(frozen=True, slots=True)
class BondInstrument:
    isin: str | None
    secid: str
    name: str | None
    as_of_date: date
    nominal: Decimal | None
    nominal_currency: str | None
    coupon_rate: Decimal | None
    issue_date: date | None
    maturity_date: date | None
    is_active: bool | None
    metadata: SourceMetadata

    def __post_init__(self) -> None:
        if self.isin is not None:
            validate_isin_format(self.isin)
            validate_isin_check_digit(self.isin)
        validate_nonempty_string(self.secid, "secid")
        validate_optional_string(self.name, "name")
        validate_calendar_date(self.as_of_date, "as_of_date")
        validate_nominal(self.nominal)
        validate_currency(self.nominal_currency)
        validate_coupon_rate(self.coupon_rate)
        validate_date_greater_than(self.issue_date, self.maturity_date, "maturity_date")
        if self.is_active is not None and not isinstance(self.is_active, bool):
            raise TypeError("is_active must be bool or None")
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")

    @property
    def logical_key(self) -> tuple[str, str, date]:
        return self.metadata.source_id, self.secid, self.as_of_date

    @property
    def is_valid_isin(self) -> bool:
        """True for a structurally valid ISIN, not proof of actual registration."""
        return self.isin is not None

    @property
    def is_zero_coupon(self) -> bool:
        """Known zero rate on as_of_date; not proof of lifetime coupon structure."""
        return self.coupon_rate is not None and self.coupon_rate == 0

    @property
    def has_maturity_dates(self) -> bool:
        return self.issue_date is not None and self.maturity_date is not None
