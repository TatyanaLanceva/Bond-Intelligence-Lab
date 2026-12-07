"""Immutable normalized daily market observations, not live quotes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from .source_metadata import SourceMetadata
from .validators import (
    _to_decimal_finite,
    validate_calendar_date,
    validate_currency,
    validate_nominal,
    validate_nonempty_string,
    validate_nonnegative_decimal,
    validate_nonnegative_int,
)


class TradingStatus(StrEnum):
    TRADED = "TRADED"
    NO_TRADES = "NO_TRADES"
    UNKNOWN = "UNKNOWN"


class PriceUnit(StrEnum):
    PERCENT_OF_NOMINAL = "PERCENT_OF_NOMINAL"
    CURRENCY = "CURRENCY"
    UNKNOWN = "UNKNOWN"


class VolumeUnit(StrEnum):
    SECURITIES = "SECURITIES"
    LOTS = "LOTS"
    NOMINAL_AMOUNT = "NOMINAL_AMOUNT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class DailyMarketSession:
    secid: str
    boardid: str
    trade_date: date
    trading_status: TradingStatus
    price_unit: PriceUnit
    open_price: Decimal | None
    high_price: Decimal | None
    low_price: Decimal | None
    close_price: Decimal | None
    weighted_avg_price: Decimal | None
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
        validate_calendar_date(self.trade_date, "trade_date")
        if not isinstance(self.trading_status, TradingStatus):
            raise TypeError("trading_status must be TradingStatus")
        if not isinstance(self.price_unit, PriceUnit):
            raise TypeError("price_unit must be PriceUnit")
        if self.volume_unit is not None and not isinstance(
            self.volume_unit, VolumeUnit
        ):
            raise TypeError("volume_unit must be VolumeUnit or None")
        for name in (
            "open_price",
            "high_price",
            "low_price",
            "close_price",
            "weighted_avg_price",
            "accrued_interest",
        ):
            value = getattr(self, name)
            if value is not None:
                _to_decimal_finite(value, name)
        if (
            self.high_price is not None
            and self.low_price is not None
            and self.high_price < self.low_price
        ):
            raise ValueError("high_price must be >= low_price")
        validate_nonnegative_decimal(self.volume, "volume")
        validate_nonnegative_decimal(self.turnover, "turnover")
        validate_nonnegative_int(self.num_trades, "num_trades")
        validate_nominal(self.nominal)
        validate_currency(self.settlement_currency)
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        if self.trading_status is TradingStatus.TRADED and self.num_trades == 0:
            raise ValueError("TRADED is incompatible with num_trades=0")
        if self.trading_status is TradingStatus.NO_TRADES:
            if self.num_trades is not None and self.num_trades > 0:
                raise ValueError("NO_TRADES is incompatible with positive num_trades")
            if self.volume is not None and self.volume > 0:
                raise ValueError("NO_TRADES is incompatible with positive volume")

    @property
    def logical_key(self) -> tuple[str, str, str, date]:
        return self.metadata.source_id, self.secid, self.boardid, self.trade_date

    @property
    def is_no_trades(self) -> bool:
        return self.trading_status is TradingStatus.NO_TRADES

    @property
    def is_unknown(self) -> bool:
        return self.trading_status is TradingStatus.UNKNOWN

    @property
    def is_traded(self) -> bool:
        return self.trading_status is TradingStatus.TRADED

    @property
    def num_trades_meaning(self) -> str:
        if self.num_trades is None:
            return "unknown (no information about trades)"
        return f"count ({self.num_trades} trades)"


def create_session_no_trades(
    secid: str,
    boardid: str,
    trade_date: date,
    price_unit: PriceUnit = PriceUnit.PERCENT_OF_NOMINAL,
    open_price: Decimal | None = None,
    high_price: Decimal | None = None,
    low_price: Decimal | None = None,
    close_price: Decimal | None = None,
    weighted_avg_price: Decimal | None = None,
    volume: Decimal | None = None,
    volume_unit: VolumeUnit | None = None,
    turnover: Decimal | None = None,
    settlement_currency: str | None = None,
    nominal: Decimal | None = None,
    accrued_interest: Decimal | None = None,
    *,
    metadata: SourceMetadata,
) -> DailyMarketSession:
    """Represent confirmed no trades; count remains None if not supplied by source."""
    return DailyMarketSession(
        secid=secid,
        boardid=boardid,
        trade_date=trade_date,
        trading_status=TradingStatus.NO_TRADES,
        price_unit=price_unit,
        open_price=open_price,
        high_price=high_price,
        low_price=low_price,
        close_price=close_price,
        weighted_avg_price=weighted_avg_price,
        volume=volume,
        volume_unit=volume_unit,
        turnover=turnover,
        settlement_currency=settlement_currency,
        num_trades=None,
        nominal=nominal,
        accrued_interest=accrued_interest,
        metadata=metadata,
    )
