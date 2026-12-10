"""Offline board-aware mapping for synthetic ISS quote blocks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from bond_intelligence.domain.bond_quote import BondQuoteSnapshot, QuotePriceSource
from bond_intelligence.domain.daily_market_session import PriceUnit, VolumeUnit
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_parser import (
    InvalidTableError,
    IssPage,
    IssTable,
    parse_iss_extended_response,
    parse_iss_response,
)


@dataclass(frozen=True, slots=True)
class QuoteMappingContext:
    """Provenance and caller-confirmed semantics for quote fields."""

    metadata: SourceMetadata
    price_unit: PriceUnit = PriceUnit.UNKNOWN
    volume_unit: VolumeUnit | None = None
    settlement_currency: str | None = None
    yield_percent_confirmed: bool = False
    duration_days_confirmed: bool = False
    accrued_interest_confirmed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        if not isinstance(self.price_unit, PriceUnit):
            raise TypeError("price_unit must be PriceUnit")
        if self.volume_unit is not None and not isinstance(
            self.volume_unit, VolumeUnit
        ):
            raise TypeError("volume_unit must be VolumeUnit or None")
        if self.settlement_currency is not None:
            if not isinstance(self.settlement_currency, str):
                raise TypeError("settlement_currency must be str or None")
            if (
                not self.settlement_currency.strip()
                or self.settlement_currency != self.settlement_currency.strip()
            ):
                raise ValueError(
                    "settlement_currency must be nonblank without surrounding spaces"
                )
        for name in (
            "yield_percent_confirmed",
            "duration_days_confirmed",
            "accrued_interest_confirmed",
        ):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")


@dataclass(frozen=True, slots=True)
class IssQuoteTables:
    """The ISS blocks needed to build board-aware quote snapshots."""

    securities: IssTable
    marketdata: IssTable
    marketdata_yields: IssTable | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.securities, IssTable):
            raise TypeError("securities must be IssTable")
        if not isinstance(self.marketdata, IssTable):
            raise TypeError("marketdata must be IssTable")
        if self.marketdata_yields is not None and not isinstance(
            self.marketdata_yields, IssTable
        ):
            raise TypeError("marketdata_yields must be IssTable or None")
        if self.securities.name != "securities":
            raise ValueError("securities table must be named securities")
        if self.marketdata.name != "marketdata":
            raise ValueError("marketdata table must be named marketdata")
        if (
            self.marketdata_yields is not None
            and self.marketdata_yields.name != "marketdata_yields"
        ):
            raise ValueError("yield table must be named marketdata_yields")


def _identifier(row: Mapping[str, Any], name: str, *, required: bool) -> str | None:
    value = row.get(name)
    if value is None:
        if required:
            raise ValueError(f"{name} is required")
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or null")
    if not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be nonblank without surrounding whitespace")
    return value


def _decimal(row: Mapping[str, Any], name: str) -> Decimal | None:
    value = row.get(name)
    if value is None:
        return None
    if type(value) is int:
        return Decimal(value)
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a JSON number or null")
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


def _nonnegative_int(row: Mapping[str, Any], name: str) -> int | None:
    value = row.get(name)
    if value is None:
        return None
    if type(value) is not int:
        raise TypeError(f"{name} must be a JSON integer or null")
    if value < 0:
        raise ValueError(f"{name} must be nonnegative")
    return value


def _first_decimal(
    rows: tuple[Mapping[str, Any], ...], names: tuple[str, ...]
) -> Decimal | None:
    for row in rows:
        for name in names:
            if name in row and row[name] is not None:
                return _decimal(row, name)
    return None


def _index_by_key(
    table: IssTable, *, allow_missing_board: bool
) -> tuple[
    dict[tuple[str, str], Mapping[str, Any]], dict[str, list[Mapping[str, Any]]]
]:
    if "SECID" not in table.columns:
        raise ValueError(f"{table.name} table requires SECID")
    has_board = "BOARDID" in table.columns
    if not has_board and not allow_missing_board:
        raise ValueError(f"{table.name} table requires BOARDID")
    by_key: dict[tuple[str, str], Mapping[str, Any]] = {}
    by_secid: dict[str, list[Mapping[str, Any]]] = {}
    for index, row in enumerate(table.rows):
        try:
            secid = _identifier(row, "SECID", required=True)
            boardid = _identifier(row, "BOARDID", required=False)
            if boardid is None and not allow_missing_board:
                raise ValueError("BOARDID is required")
            assert secid is not None
            by_secid.setdefault(secid, []).append(row)
            if boardid is not None:
                key = (secid, boardid)
                if key in by_key:
                    raise ValueError(f"Duplicate key {key!r}")
                by_key[key] = row
        except (TypeError, ValueError) as exc:
            raise type(exc)(f"{table.name} row {index}: {exc}") from exc
    return by_key, by_secid


def _select_related(
    *,
    secid: str,
    boardid: str,
    by_key: Mapping[tuple[str, str], Mapping[str, Any]],
    by_secid: Mapping[str, list[Mapping[str, Any]]],
    table_name: str,
) -> Mapping[str, Any]:
    exact = by_key.get((secid, boardid))
    if exact is not None:
        return exact
    candidates = by_secid.get(secid, [])
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        raise ValueError(
            f"Ambiguous {table_name} rows for SECID={secid!r}, BOARDID={boardid!r}"
        )
    return {}


def _selected_price(
    market: Mapping[str, Any], security: Mapping[str, Any]
) -> tuple[Decimal | None, QuotePriceSource]:
    candidates = (
        ("LAST", QuotePriceSource.LAST),
        ("MARKETPRICE", QuotePriceSource.MARKETPRICE),
        ("PREVPRICE", QuotePriceSource.PREVPRICE),
        ("PREVWAPRICE", QuotePriceSource.PREVPRICE),
    )
    for name, source in candidates:
        for row in (market, security):
            if name in row and row[name] is not None:
                return _decimal(row, name), source
    return None, QuotePriceSource.NONE


def _map_one_quote(
    market: Mapping[str, Any],
    security: Mapping[str, Any],
    yields: Mapping[str, Any],
    *,
    context: QuoteMappingContext,
) -> BondQuoteSnapshot:
    secid = _identifier(market, "SECID", required=True)
    boardid = _identifier(market, "BOARDID", required=True)
    assert secid is not None and boardid is not None
    selected_price, price_source = _selected_price(market, security)
    yield_value = _first_decimal(
        (yields, market), ("YIELD", "YIELDCLOSE", "YIELDATWAPRICE", "EFFECTIVEYIELD")
    )
    if yield_value is not None and not context.yield_percent_confirmed:
        raise ValueError("yield semantics must be confirmed")
    duration_days = _first_decimal((yields, market), ("DURATION",))
    if duration_days is not None and not context.duration_days_confirmed:
        raise ValueError("duration semantics must be confirmed")
    accrued_interest = _first_decimal((market, security), ("ACCINT", "ACCRUEDINT"))
    if accrued_interest is not None and not context.accrued_interest_confirmed:
        raise ValueError("accrued-interest semantics must be confirmed")
    return BondQuoteSnapshot(
        secid=secid,
        boardid=boardid,
        price_unit=context.price_unit,
        selected_price=selected_price,
        price_source=price_source,
        bid_price=_first_decimal((market,), ("BID",)),
        offer_price=_first_decimal((market,), ("OFFER", "ASK")),
        yield_percent=yield_value,
        duration_days=duration_days,
        volume=_first_decimal((market,), ("VOLTODAY", "VOLUME")),
        volume_unit=context.volume_unit,
        turnover=_first_decimal((market,), ("VALTODAY", "VALUE")),
        settlement_currency=context.settlement_currency,
        num_trades=_nonnegative_int(market, "NUMTRADES"),
        nominal=_decimal(security, "FACEVALUE"),
        accrued_interest=accrued_interest,
        metadata=context.metadata,
    )


def map_iss_quote_tables(
    tables: IssQuoteTables, *, context: QuoteMappingContext
) -> tuple[BondQuoteSnapshot, ...]:
    """Map market rows and align reference/yield rows by board-aware identity.

    ``marketdata`` is authoritative for the board. A related block may omit
    ``BOARDID`` only when it has one unambiguous row for a ``SECID``. Ambiguous
    rows fail instead of silently selecting a board.
    """

    if not isinstance(tables, IssQuoteTables):
        raise TypeError("tables must be IssQuoteTables")
    if not isinstance(context, QuoteMappingContext):
        raise TypeError("context must be QuoteMappingContext")
    security_by_key, security_by_secid = _index_by_key(
        tables.securities, allow_missing_board=True
    )
    yield_by_key: dict[tuple[str, str], Mapping[str, Any]] = {}
    yield_by_secid: dict[str, list[Mapping[str, Any]]] = {}
    if tables.marketdata_yields is not None:
        yield_by_key, yield_by_secid = _index_by_key(
            tables.marketdata_yields, allow_missing_board=True
        )
    market_by_key, _ = _index_by_key(tables.marketdata, allow_missing_board=False)
    result: list[BondQuoteSnapshot] = []
    for index, market in enumerate(tables.marketdata.rows):
        try:
            secid = _identifier(market, "SECID", required=True)
            boardid = _identifier(market, "BOARDID", required=True)
            assert secid is not None and boardid is not None
            security = _select_related(
                secid=secid,
                boardid=boardid,
                by_key=security_by_key,
                by_secid=security_by_secid,
                table_name="securities",
            )
            yields = _select_related(
                secid=secid,
                boardid=boardid,
                by_key=yield_by_key,
                by_secid=yield_by_secid,
                table_name="marketdata_yields",
            )
            result.append(_map_one_quote(market, security, yields, context=context))
        except (TypeError, ValueError) as exc:
            raise type(exc)(f"marketdata row {index}: {exc}") from exc
    if len(result) != len(market_by_key):
        raise ValueError("Marketdata keys are not unique")
    return tuple(result)


def _optional_yields(payload: str | bytes, *, extended: bool) -> IssTable | None:
    parser = parse_iss_extended_response if extended else parse_iss_response
    try:
        return parser(payload, block="marketdata_yields").table
    except InvalidTableError as exc:
        expected = (
            "Missing ISS extended block: 'marketdata_yields'"
            if extended
            else "Missing or malformed ISS block: 'marketdata_yields'"
        )
        if str(exc) == expected:
            return None
        raise


def parse_iss_quote_response(
    payload: str | bytes, *, extended: bool = False
) -> IssQuoteTables:
    """Parse compact or extended synthetic ISS quote blocks without I/O."""

    parser = parse_iss_extended_response if extended else parse_iss_response
    securities: IssPage = parser(
        payload, block="securities", required_columns=("SECID",)
    )
    marketdata: IssPage = parser(
        payload, block="marketdata", required_columns=("SECID", "BOARDID")
    )
    return IssQuoteTables(
        securities=securities.table,
        marketdata=marketdata.table,
        marketdata_yields=_optional_yields(payload, extended=extended),
    )
