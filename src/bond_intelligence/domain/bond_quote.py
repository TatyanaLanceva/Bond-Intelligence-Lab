"""Immutable board-aware bond quote snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from .daily_market_session import PriceUnit, VolumeUnit
from .source_metadata import SourceMetadata
from .validators import (
    _to_decimal_finite,
    validate_currency,
    validate_nominal,
    validate_nonempty_string,
    validate_nonnegative_decimal,
    validate_nonnegative_int,
    validate_price_percent,
)


class QuotePriceSource(StrEnum):
    """Candidate source column used for the selected quote price."""

    LAST = "LAST"
    MARKETPRICE = "MARKETPRICE"
    PREVPRICE = "PREVPRICE"
    NONE = "NONE"


@dataclass(frozen=True, slots=True)
class BondQuoteSnapshot:
    """One board-specific quote snapshot, not an executable order signal.

    The mapper selects a price using an explicit source-column priority and
    keeps the selected column in ``price_source``.  Other optional values are
    retained only when their source semantics have been confirmed by the
    mapping context.  No unit conversion or missing-value filling occurs.
    """

    secid: str
    boardid: str
    price_unit: PriceUnit
    selected_price: Decimal | None
    price_source: QuotePriceSource
    bid_price: Decimal | None
    offer_price: Decimal | None
    yield_percent: Decimal | None
    duration_days: Decimal | None
    volume: Decimal | None
    volume_unit: VolumeUnit | None
    turnover: Decimal | None
    settlement_currency: str | None
    num_trades: int | None
    nominal: Decimal | None
    accrued_interest: Decimal | None
    metadata: SourceMetadata

    def __post_init__(self) -> None:
        validate_nonempty_string(self.secid, "secid")
        validate_nonempty_string(self.boardid, "boardid")
        if not isinstance(self.price_unit, PriceUnit):
            raise TypeError("price_unit must be PriceUnit")
        if not isinstance(self.price_source, QuotePriceSource):
            raise TypeError("price_source must be QuotePriceSource")
        if (
            self.price_source is QuotePriceSource.NONE
            and self.selected_price is not None
        ):
            raise ValueError("NONE price source requires selected_price=None")
        if (
            self.price_source is not QuotePriceSource.NONE
            and self.selected_price is None
        ):
            raise ValueError("a selected price source requires selected_price")
        if self.selected_price is not None:
            validate_price_percent(self.selected_price)
        for name in ("bid_price", "offer_price", "yield_percent", "duration_days"):
            value = getattr(self, name)
            if value is not None:
                _to_decimal_finite(value, name)
        if self.volume_unit is not None and not isinstance(
            self.volume_unit, VolumeUnit
        ):
            raise TypeError("volume_unit must be VolumeUnit or None")
        validate_nonnegative_decimal(self.volume, "volume")
        validate_nonnegative_decimal(self.turnover, "turnover")
        validate_currency(self.settlement_currency)
        validate_nonnegative_int(self.num_trades, "num_trades")
        validate_nominal(self.nominal)
        if self.accrued_interest is not None:
            _to_decimal_finite(self.accrued_interest, "accrued_interest")
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")

    @property
    def logical_key(self) -> tuple[str, str, str]:
        """Stable identity for one source, security and trading board."""

        return self.metadata.source_id, self.secid, self.boardid

    @property
    def has_selected_price(self) -> bool:
        return self.selected_price is not None
