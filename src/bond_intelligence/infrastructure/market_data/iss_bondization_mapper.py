"""Offline mapping for synthetic ISS bondization schedules."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from bond_intelligence.domain.bond_schedule import (
    BondScheduleEvent,
    BondScheduleEventType,
)
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_parser import (
    InvalidTableError,
    IssTable,
    parse_iss_extended_response,
    parse_iss_response,
)


@dataclass(frozen=True, slots=True)
class BondizationMappingContext:
    """Provenance and explicit semantics for schedule values."""

    metadata: SourceMetadata
    default_secid: str | None = None
    amount_currency: str | None = None
    amount_semantics_confirmed: bool = False
    percent_semantics_confirmed: bool = False
    initial_nominal: Decimal | None = None
    expected_amortization_total: Decimal | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        for name in ("default_secid", "amount_currency"):
            value = getattr(self, name)
            if value is not None:
                if not isinstance(value, str):
                    raise TypeError(f"{name} must be str or None")
                if not value.strip() or value != value.strip():
                    raise ValueError(
                        f"{name} must be nonblank without surrounding whitespace"
                    )
        for name in ("amount_semantics_confirmed", "percent_semantics_confirmed"):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")
        for name in ("initial_nominal", "expected_amortization_total"):
            value = getattr(self, name)
            if value is not None:
                if not isinstance(value, Decimal):
                    raise TypeError(f"{name} must be Decimal or None")
                if not value.is_finite():
                    raise ValueError(f"{name} must be finite")
                if value < 0:
                    raise ValueError(f"{name} must be nonnegative")


@dataclass(frozen=True, slots=True)
class BondizationTables:
    """One or more already-parsed pages for each schedule block."""

    coupons: tuple[IssTable, ...] = ()
    amortizations: tuple[IssTable, ...] = ()
    offers: tuple[IssTable, ...] = ()

    def __post_init__(self) -> None:
        for name in ("coupons", "amortizations", "offers"):
            tables = getattr(self, name)
            if not isinstance(tables, tuple):
                raise TypeError(f"{name} must be a tuple")
            expected = name
            for table in tables:
                if not isinstance(table, IssTable):
                    raise TypeError(f"{name} must contain IssTable values")
                if table.name != expected:
                    raise ValueError(f"{name} table must be named {expected}")


_DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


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


def _candidate_decimal(
    row: Mapping[str, Any], names: tuple[str, ...], label: str
) -> Decimal | None:
    values: list[tuple[str, Decimal]] = []
    for name in names:
        if name in row and row[name] is not None:
            value = _decimal(row, name)
            assert value is not None
            values.append((name, value))
    if not values:
        return None
    first = values[0][1]
    if any(value != first for _, value in values[1:]):
        names_seen = ", ".join(name for name, _ in values)
        raise ValueError(f"Conflicting {label} fields: {names_seen}")
    return first


def _candidate_date(
    row: Mapping[str, Any], names: tuple[str, ...], *, allow_unknown: bool
) -> date | None:
    values: list[tuple[str, date | None]] = []
    for name in names:
        if name not in row or row[name] is None:
            continue
        value = row[name]
        if not isinstance(value, str):
            raise TypeError(f"{name} must be a date string or null")
        if value == "0000-00-00":
            if not allow_unknown:
                raise ValueError(f"{name} cannot use unknown date sentinel")
            values.append((name, None))
            continue
        if _DATE_PATTERN.fullmatch(value) is None:
            raise ValueError(f"{name} must be YYYY-MM-DD")
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{name} is not a valid calendar date") from exc
        values.append((name, parsed))
    known = [value for _, value in values if value is not None]
    if len(set(known)) > 1:
        names_seen = ", ".join(name for name, _ in values)
        raise ValueError(f"Conflicting date fields: {names_seen}")
    if known:
        return known[0]
    return None


def _secid(row: Mapping[str, Any], context: BondizationMappingContext) -> str:
    value = row.get("SECID")
    if value is None:
        value = context.default_secid
    elif not isinstance(value, str):
        raise TypeError("SECID must be a string or null")
    if value is None:
        raise ValueError("SECID is required or default_secid must be supplied")
    if not value.strip() or value != value.strip():
        raise ValueError("SECID must be nonblank without surrounding whitespace")
    if context.default_secid is not None and value != context.default_secid:
        raise ValueError("SECID conflicts with default_secid")
    return value


def _table_spec(
    event_type: BondScheduleEventType,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], bool]:
    if event_type is BondScheduleEventType.COUPON:
        return (
            ("COUPONDATE", "PAYMENTDATE", "DATE"),
            ("COUPONVALUE", "COUPONAMOUNT", "VALUE", "AMOUNT"),
            ("COUPONPERCENT", "COUPONPERCENTAGE", "PERCENT"),
            False,
        )
    if event_type is BondScheduleEventType.AMORTIZATION:
        return (
            ("AMORTDATE", "PAYMENTDATE", "DATE"),
            ("AMORTVALUE", "AMORTAMOUNT", "VALUE", "AMOUNT"),
            ("AMORTPERCENT", "AMORTPERCENTAGE", "PERCENT"),
            False,
        )
    return (
        ("OFFERDATE", "BUYBACKDATE", "PAYMENTDATE", "DATE"),
        ("OFFEREDVALUE", "OFFERVALUE", "VALUE", "AMOUNT"),
        ("OFFERPERCENT", "OFFERPERCENTAGE", "PERCENT"),
        True,
    )


def _map_table(
    table: IssTable,
    event_type: BondScheduleEventType,
    *,
    context: BondizationMappingContext,
) -> tuple[BondScheduleEvent, ...]:
    if "SECID" not in table.columns and context.default_secid is None:
        raise ValueError(f"{table.name} table requires SECID or default_secid")
    date_names, amount_names, percent_names, allow_unknown_date = _table_spec(
        event_type
    )
    result: list[BondScheduleEvent] = []
    for index, row in enumerate(table.rows):
        try:
            secid = _secid(row, context)
            event_date = _candidate_date(
                row, date_names, allow_unknown=allow_unknown_date
            )
            if event_type is not BondScheduleEventType.OFFER and event_date is None:
                raise ValueError("event date is required")
            amount = _candidate_decimal(row, amount_names, "amount")
            percent = _candidate_decimal(row, percent_names, "percent")
            if amount is not None and not context.amount_semantics_confirmed:
                raise ValueError("amount semantics must be confirmed")
            if percent is not None and not context.percent_semantics_confirmed:
                raise ValueError("percent semantics must be confirmed")
            result.append(
                BondScheduleEvent(
                    secid=secid,
                    event_type=event_type,
                    event_date=event_date,
                    amount=amount,
                    percent=percent,
                    amount_currency=(
                        context.amount_currency if amount is not None else None
                    ),
                    metadata=context.metadata,
                )
            )
        except (TypeError, ValueError) as exc:
            raise type(exc)(f"{table.name} row {index}: {exc}") from exc
    return tuple(result)


def _append_unique(
    target: dict[tuple[object, ...], BondScheduleEvent],
    event: BondScheduleEvent,
) -> None:
    natural_key = (
        event.metadata.source_id,
        event.secid,
        event.event_type,
        event.event_date,
    )
    previous = target.get(natural_key)
    if previous is None:
        target[natural_key] = event
    elif previous != event:
        raise ValueError(f"Conflicting duplicate bondization event: {natural_key!r}")


def _check_amortization(
    events: tuple[BondScheduleEvent, ...], context: BondizationMappingContext
) -> None:
    amounts = [
        event.amount
        for event in events
        if event.event_type is BondScheduleEventType.AMORTIZATION
        and event.amount is not None
    ]
    if not amounts:
        if context.expected_amortization_total not in (None, Decimal(0)):
            raise ValueError(
                "Cannot verify expected amortization total without amounts"
            )
        return
    total = sum(amounts, Decimal(0))
    expected = context.expected_amortization_total
    if expected is not None and total != expected:
        raise ValueError(f"Amortization total {total} differs from expected {expected}")
    if context.initial_nominal is not None and total > context.initial_nominal:
        raise ValueError("Amortization total exceeds initial_nominal")


def map_bondization_tables(
    tables: BondizationTables, *, context: BondizationMappingContext
) -> tuple[BondScheduleEvent, ...]:
    """Map and deduplicate schedule pages without filling unknown values."""

    if not isinstance(tables, BondizationTables):
        raise TypeError("tables must be BondizationTables")
    if not isinstance(context, BondizationMappingContext):
        raise TypeError("context must be BondizationMappingContext")
    unique: dict[tuple[object, ...], BondScheduleEvent] = {}
    for pages, event_type in (
        (tables.coupons, BondScheduleEventType.COUPON),
        (tables.amortizations, BondScheduleEventType.AMORTIZATION),
        (tables.offers, BondScheduleEventType.OFFER),
    ):
        for table in pages:
            for event in _map_table(table, event_type, context=context):
                _append_unique(unique, event)
    events = tuple(
        sorted(
            unique.values(),
            key=lambda event: (
                event.secid,
                event.event_date is None,
                event.event_date or date.max,
                event.event_type.value,
                event.amount is None,
                event.amount or Decimal(0),
                event.percent is None,
                event.percent or Decimal(0),
            ),
        )
    )
    _check_amortization(events, context)
    return events


def _optional_table(
    payload: str | bytes, *, block: str, extended: bool
) -> IssTable | None:
    parser = parse_iss_extended_response if extended else parse_iss_response
    try:
        return parser(payload, block=block).table
    except InvalidTableError as exc:
        expected = (
            f"Missing ISS extended block: {block!r}"
            if extended
            else f"Missing or malformed ISS block: {block!r}"
        )
        if str(exc) == expected:
            return None
        raise


def parse_iss_bondization_response(
    payload: str | bytes, *, extended: bool = False
) -> BondizationTables:
    """Parse optional synthetic coupon/amortization/offer blocks without I/O."""

    return BondizationTables(
        coupons=tuple(
            table
            for table in (_optional_table(payload, block="coupons", extended=extended),)
            if table is not None
        ),
        amortizations=tuple(
            table
            for table in (
                _optional_table(payload, block="amortizations", extended=extended),
            )
            if table is not None
        ),
        offers=tuple(
            table
            for table in (_optional_table(payload, block="offers", extended=extended),)
            if table is not None
        ),
    )
