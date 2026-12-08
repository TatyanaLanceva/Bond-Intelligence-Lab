"""Offline reference mapping for a candidate, synthetic securities schema."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

from bond_intelligence.domain.bond_instrument import BondInstrument
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_parser import IssTable


@dataclass(frozen=True, slots=True)
class ReferenceMappingContext:
    """Explicit snapshot date, provenance and caller-established semantics."""

    metadata: SourceMetadata
    as_of_date: date
    coupon_percent_confirmed: bool = False
    nominal_currency_confirmed: bool = False
    activity_confirmed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        if not isinstance(self.as_of_date, date) or isinstance(
            self.as_of_date, datetime
        ):
            raise TypeError("as_of_date must be date, not datetime")
        if self.metadata.data_date not in (None, self.as_of_date):
            raise ValueError("as_of_date conflicts with metadata.data_date")
        for name in (
            "coupon_percent_confirmed",
            "nominal_currency_confirmed",
            "activity_confirmed",
        ):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")


def _text(row: Mapping[str, Any], name: str) -> str | None:
    value = row.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or null")
    if not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be nonblank without surrounding whitespace")
    return value


def _date(row: Mapping[str, Any], name: str) -> date | None:
    value = _text(row, name)
    if value is None:
        return None
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError(f"{name} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} is not a valid calendar date") from exc


def _number(row: Mapping[str, Any], name: str) -> Decimal | None:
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


def _coupon(row: Mapping[str, Any], context: ReferenceMappingContext) -> Decimal | None:
    value = _number(row, "COUPONPERCENT")
    if value is None:
        return None
    if not context.coupon_percent_confirmed:
        raise ValueError("COUPONPERCENT semantics must be confirmed")
    parts = value.as_tuple()
    try:
        # Exact division by 100 without ambient Decimal context rounding.
        with localcontext():
            result = Decimal((parts.sign, parts.digits, parts.exponent - 2))
    except (InvalidOperation, ValueError, OverflowError) as exc:
        raise ValueError("COUPONPERCENT cannot be represented exactly") from exc
    if not result.is_finite():
        raise ValueError("COUPONPERCENT cannot be represented exactly")
    return result


def map_bond_instrument(
    row: Mapping[str, Any], *, context: ReferenceMappingContext
) -> BondInstrument:
    """Map a single reference row; reject ambiguous populated fields."""
    if not isinstance(context, ReferenceMappingContext):
        raise TypeError("context must be ReferenceMappingContext")
    if not isinstance(row, Mapping):
        raise TypeError("row must be a mapping")
    secid = _text(row, "SECID")
    if secid is None:
        raise ValueError("SECID is required")
    currency = _text(row, "FACEUNIT")
    if currency is not None and not context.nominal_currency_confirmed:
        raise ValueError("FACEUNIT currency semantics must be confirmed")
    active = row.get("IS_ACTIVE")
    if active is not None:
        if type(active) is not bool:
            raise TypeError("IS_ACTIVE must be a JSON boolean or null")
        if not context.activity_confirmed:
            raise ValueError("IS_ACTIVE semantics must be confirmed")
    return BondInstrument(
        isin=_text(row, "ISIN"),
        secid=secid,
        name=_text(row, "SHORTNAME"),
        as_of_date=context.as_of_date,
        nominal=_number(row, "FACEVALUE"),
        nominal_currency=currency,
        coupon_rate=_coupon(row, context),
        issue_date=_date(row, "ISSUEDATE"),
        maturity_date=_date(row, "MATDATE"),
        is_active=active,
        metadata=replace(context.metadata, data_date=context.as_of_date),
    )


def map_bond_instruments(
    table: IssTable, *, context: ReferenceMappingContext
) -> tuple[BondInstrument, ...]:
    """Map one securities page atomically; reject duplicate logical keys."""
    if not isinstance(context, ReferenceMappingContext):
        raise TypeError("context must be ReferenceMappingContext")
    if not isinstance(table, IssTable):
        raise TypeError("table must be IssTable")
    if table.name != "securities" or "SECID" not in table.columns:
        raise ValueError("Expected securities block with SECID column")
    result: list[BondInstrument] = []
    seen = set()
    for index, row in enumerate(table.rows):
        try:
            instrument = map_bond_instrument(row, context=context)
            if instrument.logical_key in seen:
                raise ValueError("Duplicate bond instrument key")
        except TypeError as exc:
            raise TypeError(f"securities row {index}: {exc}") from exc
        except ValueError as exc:
            raise ValueError(f"securities row {index}: {exc}") from exc
        seen.add(instrument.logical_key)
        result.append(instrument)
    return tuple(result)
