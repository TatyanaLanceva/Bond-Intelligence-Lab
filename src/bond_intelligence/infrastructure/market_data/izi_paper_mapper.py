"""Offline parser and mapper for the candidate IZI Invest paper endpoint."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode, urlsplit

from bond_intelligence.domain.daily_market_session import PriceUnit
from bond_intelligence.domain.izi_paper import IziPaperSnapshot
from bond_intelligence.domain.source_metadata import SourceMetadata


class IziPaperError(ValueError):
    """Invalid or unsupported IZI paper response."""


class IziPaperJsonError(IziPaperError):
    """Malformed JSON or non-finite number in an IZI response."""


_MISSING = object()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            raise IziPaperJsonError(f"Duplicate JSON key: {name!r}")
        result[name] = value
    return result


def _reject_constant(value: str) -> Any:
    raise IziPaperJsonError(f"Non-standard JSON numeric constant: {value}")


def _decode_decimal(value: str) -> Decimal:
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise IziPaperJsonError("Invalid JSON decimal") from exc
    if not result.is_finite():
        raise IziPaperJsonError("Non-finite JSON decimal")
    return result


def _decode_integer(value: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise IziPaperJsonError("Invalid JSON integer") from exc


def _decode(payload: str | bytes) -> Mapping[str, Any]:
    if not isinstance(payload, (str, bytes)):
        raise TypeError("payload must be original JSON text or UTF-8 bytes")
    try:
        text = payload.decode("utf-8") if isinstance(payload, bytes) else payload
        result = json.loads(
            text,
            parse_float=_decode_decimal,
            parse_int=_decode_integer,
            parse_constant=_reject_constant,
            object_pairs_hook=_unique_object,
        )
    except IziPaperJsonError:
        raise
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise IziPaperJsonError("Malformed JSON or UTF-8 input") from exc
    if not isinstance(result, Mapping):
        raise IziPaperJsonError("IZI paper response must be a JSON object")
    return result


def _validate_path(path: tuple[str, ...], name: str) -> None:
    if (
        not isinstance(path, tuple)
        or not path
        or any(not isinstance(part, str) or not part for part in path)
    ):
        raise TypeError(f"{name} must contain nonempty string paths")


@dataclass(frozen=True, slots=True)
class IziPaperFieldMap:
    """Explicit response paths; aliases are candidate synthetic conventions."""

    name_paths: tuple[tuple[str, ...], ...] = (("name",), ("NAME",))
    price_paths: tuple[tuple[str, ...], ...] = (
        ("price",),
        ("PRICE",),
        ("current_price",),
        ("LAST",),
    )
    accrued_interest_paths: tuple[tuple[str, ...], ...] = (
        ("accrued_interest",),
        ("ACCINT",),
        ("accruedInterest",),
    )
    nominal_paths: tuple[tuple[str, ...], ...] = (
        ("nominal",),
        ("FACEVALUE",),
        ("face_value",),
    )
    nominal_currency_paths: tuple[tuple[str, ...], ...] = (
        ("currency",),
        ("CURRENCY",),
        ("FACEUNIT",),
    )
    yield_to_maturity_paths: tuple[tuple[str, ...], ...] = (
        ("yield_to_maturity",),
        ("YIELDTOMATURITY",),
        ("YTM",),
    )
    quote_date_paths: tuple[tuple[str, ...], ...] = (
        ("quote_date",),
        ("QUOTE_DATE",),
        ("date",),
        ("DATE",),
        ("updated_at",),
    )

    def __post_init__(self) -> None:
        for field_name in (
            "name_paths",
            "price_paths",
            "accrued_interest_paths",
            "nominal_paths",
            "nominal_currency_paths",
            "yield_to_maturity_paths",
            "quote_date_paths",
        ):
            paths = getattr(self, field_name)
            if not isinstance(paths, tuple) or not paths:
                raise TypeError(f"{field_name} must be a nonempty tuple")
            for path in paths:
                _validate_path(path, field_name)


@dataclass(frozen=True, slots=True)
class IziPaperSourceProfile:
    """URL builder for the public candidate paper-card endpoint.

    Building a URL is not permission to open it. Network access remains behind
    the project's injected transport and source-attestation gate.
    """

    base_url: str = "https://izi-invest.ru/api"
    format: str = "json"
    command: str = "paper"

    def __post_init__(self) -> None:
        if not isinstance(self.base_url, str):
            raise TypeError("base_url must be str")
        parsed = urlsplit(self.base_url)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("base_url must be an HTTPS origin without query")
        for name in ("format", "command"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a nonblank string")

    def build_url(self, identifier: str) -> str:
        if not isinstance(identifier, str):
            raise TypeError("identifier must be str")
        if not identifier.strip() or identifier != identifier.strip():
            raise ValueError("identifier must be nonblank without surrounding spaces")
        query = urlencode(
            (("f", self.format), ("command", self.command), ("uid", identifier))
        )
        return f"{self.base_url}?{query}"


@dataclass(frozen=True, slots=True)
class IziPaperMappingContext:
    """Metadata and explicit semantic confirmations for one paper response."""

    metadata: SourceMetadata
    identifier: str
    field_map: IziPaperFieldMap = field(default_factory=IziPaperFieldMap)
    price_unit: PriceUnit = PriceUnit.UNKNOWN
    accrued_interest_semantics_confirmed: bool = False
    nominal_semantics_confirmed: bool = False
    yield_to_maturity_semantics_confirmed: bool = False
    quote_date_semantics_confirmed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        if not isinstance(self.identifier, str):
            raise TypeError("identifier must be str")
        if not self.identifier.strip() or self.identifier != self.identifier.strip():
            raise ValueError("identifier must be nonblank without surrounding spaces")
        if not isinstance(self.field_map, IziPaperFieldMap):
            raise TypeError("field_map must be IziPaperFieldMap")
        if not isinstance(self.price_unit, PriceUnit):
            raise TypeError("price_unit must be PriceUnit")
        for name in (
            "accrued_interest_semantics_confirmed",
            "nominal_semantics_confirmed",
            "yield_to_maturity_semantics_confirmed",
            "quote_date_semantics_confirmed",
        ):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")


def _lookup(root: Mapping[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = root
    for part in path:
        if not isinstance(current, Mapping):
            raise IziPaperError(f"Path component {part!r} is not an object")
        if part not in current:
            return _MISSING
        current = current[part]
    return current


def _candidate(
    root: Mapping[str, Any], paths: tuple[tuple[str, ...], ...], name: str
) -> Any:
    values: list[Any] = []
    for path in paths:
        value = _lookup(root, path)
        if value is not _MISSING and value is not None:
            values.append(value)
    if not values:
        return None
    first = values[0]
    if any(value != first for value in values[1:]):
        raise IziPaperError(f"Conflicting candidate values for {name}")
    return first


def _text(
    root: Mapping[str, Any], paths: tuple[tuple[str, ...], ...], name: str
) -> str | None:
    value = _candidate(root, paths, name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or null")
    if value != value.strip():
        raise ValueError(f"{name} must not have surrounding whitespace")
    return value


def _decimal(
    root: Mapping[str, Any], paths: tuple[tuple[str, ...], ...], name: str
) -> Decimal | None:
    value = _candidate(root, paths, name)
    if value is None:
        return None
    if type(value) is int:
        return Decimal(value)
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a JSON number or null")
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


def _date_value(
    root: Mapping[str, Any], paths: tuple[tuple[str, ...], ...]
) -> date | None:
    value = _candidate(root, paths, "quote_date")
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("quote_date must be an ISO date/time string or null")
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        normalized = value.replace("Z", "+00:00")
        return datetime.fromisoformat(normalized).date()
    except ValueError as exc:
        raise ValueError("quote_date must be an ISO date/time value") from exc


def map_izi_paper_response(
    payload: str | bytes, *, context: IziPaperMappingContext
) -> IziPaperSnapshot:
    """Decode and map a single paper-card response without network I/O."""

    if not isinstance(context, IziPaperMappingContext):
        raise TypeError("context must be IziPaperMappingContext")
    return map_izi_paper_fields(_decode(payload), context=context)


def map_izi_paper_fields(
    document: Mapping[str, Any], *, context: IziPaperMappingContext
) -> IziPaperSnapshot:
    """Map one card after strict JSON decoding, including cards in a bundle."""
    if not isinstance(context, IziPaperMappingContext):
        raise TypeError("context must be IziPaperMappingContext")
    if not isinstance(document, Mapping):
        raise TypeError("Expected a paper object")
    field_map = context.field_map
    name = _text(document, field_map.name_paths, "name")
    price = _decimal(document, field_map.price_paths, "price")
    accrued_interest = _decimal(
        document, field_map.accrued_interest_paths, "accrued_interest"
    )
    nominal = _decimal(document, field_map.nominal_paths, "nominal")
    nominal_currency = _text(
        document, field_map.nominal_currency_paths, "nominal_currency"
    )
    yield_to_maturity = _decimal(
        document, field_map.yield_to_maturity_paths, "yield_to_maturity"
    )
    quote_date = _date_value(document, field_map.quote_date_paths)
    recognized = (
        name,
        price,
        accrued_interest,
        nominal,
        nominal_currency,
        yield_to_maturity,
        quote_date,
    )
    if all(value is None for value in recognized):
        raise IziPaperError("Response contains no recognized paper fields")
    if (
        accrued_interest is not None
        and not context.accrued_interest_semantics_confirmed
    ):
        raise IziPaperError("accrued-interest semantics must be confirmed")
    if nominal is not None and not context.nominal_semantics_confirmed:
        raise IziPaperError("nominal semantics must be confirmed")
    if nominal_currency is not None and not context.nominal_semantics_confirmed:
        raise IziPaperError("nominal-currency semantics must be confirmed")
    if (
        yield_to_maturity is not None
        and not context.yield_to_maturity_semantics_confirmed
    ):
        raise IziPaperError("yield-to-maturity semantics must be confirmed")
    if quote_date is not None and not context.quote_date_semantics_confirmed:
        raise IziPaperError("quote-date semantics must be confirmed")
    metadata = context.metadata
    if quote_date is not None:
        if metadata.data_date not in (None, quote_date):
            raise IziPaperError("quote_date conflicts with metadata.data_date")
        metadata = replace(metadata, data_date=quote_date)
    return IziPaperSnapshot(
        identifier=context.identifier,
        name=name,
        quote_date=quote_date,
        price=price,
        price_unit=context.price_unit,
        accrued_interest=accrued_interest,
        nominal=nominal,
        nominal_currency=nominal_currency,
        yield_to_maturity=yield_to_maturity,
        metadata=metadata,
    )
