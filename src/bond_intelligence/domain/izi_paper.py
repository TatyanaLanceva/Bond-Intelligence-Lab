"""Immutable snapshot of candidate IZI Invest paper data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .daily_market_session import PriceUnit
from .source_metadata import SourceMetadata
from .validators import (
    _to_decimal_finite,
    validate_calendar_date,
    validate_currency,
    validate_nominal,
    validate_nonempty_string,
    validate_optional_string,
)


@dataclass(frozen=True, slots=True)
class IziPaperSnapshot:
    """One normalized, non-trading snapshot from a paper-card response."""

    identifier: str
    name: str | None
    quote_date: date | None
    price: Decimal | None
    price_unit: PriceUnit
    accrued_interest: Decimal | None
    nominal: Decimal | None
    nominal_currency: str | None
    yield_to_maturity: Decimal | None
    metadata: SourceMetadata

    def __post_init__(self) -> None:
        validate_nonempty_string(self.identifier, "identifier")
        if self.identifier != self.identifier.strip():
            raise ValueError("identifier must not have surrounding whitespace")
        validate_optional_string(self.name, "name")
        if self.quote_date is not None:
            validate_calendar_date(self.quote_date, "quote_date")
        if self.price is not None:
            _to_decimal_finite(self.price, "price")
        if not isinstance(self.price_unit, PriceUnit):
            raise TypeError("price_unit must be PriceUnit")
        if self.accrued_interest is not None:
            _to_decimal_finite(self.accrued_interest, "accrued_interest")
        validate_nominal(self.nominal)
        validate_currency(self.nominal_currency)
        if self.yield_to_maturity is not None:
            _to_decimal_finite(self.yield_to_maturity, "yield_to_maturity")
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        if self.quote_date is not None and self.metadata.data_date not in (
            None,
            self.quote_date,
        ):
            raise ValueError("quote_date conflicts with metadata.data_date")

    @property
    def logical_key(self) -> tuple[str, str, date | None]:
        return self.metadata.source_id, self.identifier, self.quote_date

    @property
    def has_yield_to_maturity(self) -> bool:
        return self.yield_to_maturity is not None
