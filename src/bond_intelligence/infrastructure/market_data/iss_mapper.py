"""Offline mapping for a candidate, synthetic ISS daily-history schema."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    PriceUnit,
    TradingStatus,
    VolumeUnit,
)
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_parser import IssTable

_REQUIRED = ("SECID", "BOARDID", "TRADEDATE")


@dataclass(frozen=True, slots=True)
class MappingContext:
    """Caller-supplied provenance and explicitly established field semantics."""

    metadata: SourceMetadata
    price_unit: PriceUnit = PriceUnit.UNKNOWN
    volume_unit: VolumeUnit | None = None
    settlement_currency: str | None = None
    trade_count_semantics_confirmed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        if not isinstance(self.price_unit, PriceUnit):
            raise TypeError("price_unit must be PriceUnit")
        if self.volume_unit is not None and not isinstance(
            self.volume_unit, VolumeUnit
        ):
            raise TypeError("volume_unit must be VolumeUnit or None")
        currency = self.settlement_currency
        if currency is not None:
            if not isinstance(currency, str):
                raise TypeError("settlement_currency must be str or None")
            if not currency.strip() or currency != currency.strip():
                raise ValueError(
                    "settlement_currency must be a nonblank canonical code"
                )
        if type(self.trade_count_semantics_confirmed) is not bool:
            raise TypeError("trade_count_semantics_confirmed must be bool")


def _identifier(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be nonblank without surrounding whitespace")
    return value


def _trade_date(value: Any) -> date:
    if not isinstance(value, str):
        raise TypeError("TRADEDATE must be a string")
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("TRADEDATE must be YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("TRADEDATE is not a valid calendar date") from exc


def _number(row: Mapping[str, Any], name: str) -> Decimal | None:
    value = row.get(name)
    if value is None:
        return None
    if type(value) is int:
        return Decimal(value)
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a JSON number or null, not float or text")
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


def _count(row: Mapping[str, Any]) -> int | None:
    value = row.get("NUMTRADES")
    if value is None:
        return None
    if type(value) is not int:
        raise TypeError("NUMTRADES must be a JSON integer or null")
    if value < 0:
        raise ValueError("NUMTRADES must be nonnegative")
    return value


def map_daily_market_session(
    row: Mapping[str, Any], *, context: MappingContext
) -> DailyMarketSession:
    """Map one already-parsed synthetic history row without guessing units."""
    if not isinstance(context, MappingContext):
        raise TypeError("context must be MappingContext")
    if not isinstance(row, Mapping):
        raise TypeError("row must be a mapping")
    missing = [name for name in _REQUIRED if name not in row]
    if missing:
        raise ValueError(f"Missing required fields: {missing!r}")
    trade_date = _trade_date(row["TRADEDATE"])
    if context.metadata.data_date not in (None, trade_date):
        raise ValueError("TRADEDATE conflicts with metadata.data_date")
    metadata = replace(context.metadata, data_date=trade_date)
    count = _count(row)
    status = TradingStatus.UNKNOWN
    if context.trade_count_semantics_confirmed and count is not None:
        status = TradingStatus.NO_TRADES if count == 0 else TradingStatus.TRADED
    turnover = _number(row, "VALUE")
    if status is TradingStatus.NO_TRADES and turnover is not None and turnover > 0:
        raise ValueError("NO_TRADES conflicts with positive VALUE")
    return DailyMarketSession(
        secid=_identifier(row["SECID"], "SECID"),
        boardid=_identifier(row["BOARDID"], "BOARDID"),
        trade_date=trade_date,
        trading_status=status,
        price_unit=context.price_unit,
        open_price=_number(row, "OPEN"),
        high_price=_number(row, "HIGH"),
        low_price=_number(row, "LOW"),
        close_price=_number(row, "CLOSE"),
        weighted_avg_price=_number(row, "WAPRICE"),
        volume=_number(row, "VOLUME"),
        volume_unit=context.volume_unit,
        turnover=turnover,
        settlement_currency=context.settlement_currency,
        num_trades=count,
        nominal=_number(row, "FACEVALUE"),
        accrued_interest=_number(row, "ACCINT"),
        metadata=metadata,
    )


def map_daily_market_sessions(
    table: IssTable, *, context: MappingContext
) -> tuple[DailyMarketSession, ...]:
    """Map a complete parsed page; reject invalid rows and duplicate keys."""
    if not isinstance(context, MappingContext):
        raise TypeError("context must be MappingContext")
    if not isinstance(table, IssTable):
        raise TypeError("table must be IssTable")
    if table.name != "history":
        raise ValueError("Expected history block")
    if any(name not in table.columns for name in _REQUIRED):
        raise ValueError("History table lacks required columns")
    result: list[DailyMarketSession] = []
    seen = set()
    for index, row in enumerate(table.rows):
        try:
            session = map_daily_market_session(row, context=context)
            if session.logical_key in seen:
                raise ValueError("Duplicate daily market session key")
        except TypeError as exc:
            raise TypeError(f"history row {index}: {exc}") from exc
        except ValueError as exc:
            raise ValueError(f"history row {index}: {exc}") from exc
        seen.add(session.logical_key)
        result.append(session)
    return tuple(result)
