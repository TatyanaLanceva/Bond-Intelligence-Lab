"""Strict, optional card fields from offline IZI Invest get_paper exports."""

import re
from datetime import date
from decimal import Decimal

from bond_intelligence.domain.validators import (
    validate_calendar_date,
    validate_isin_check_digit,
)

from .izi_bundle import MAX_BYTES, _day, _number
from .izi_paper_mapper import IziPaperError, _decimal, _decode, _text

_MOEX_UID = re.compile(r"[A-Z0-9][A-Z0-9._-]{0,31}:moex")


def _decimal_text(value: Decimal | None) -> str | None:
    return format(value, "f") if value is not None else None


def _card_fields(item: dict, request: date) -> dict[str, str | None]:
    price = _number(item, "price", optional=True)
    dated_price = _number(item, "price_at_date", optional=True)
    if (price is not None or dated_price is not None) and item.get(
        "price_unit"
    ) != "percent":
        raise IziPaperError("IZI price unit must be percent of nominal")

    ytm = _decimal(item, (("yield_to_maturity",),), "yield_to_maturity")
    if ytm is not None and (
        ytm.copy_abs() >= 10**12 or not -12 <= ytm.as_tuple().exponent <= 11
    ):
        raise IziPaperError("Invalid yield in IZI card")

    isin = _text(item, (("isin",),), "isin")
    if isin is not None:
        try:
            validate_isin_check_digit(isin)
        except ValueError as exc:
            raise IziPaperError("Invalid ISIN in IZI card") from exc
    currency = _text(item, (("currency",),), "currency")
    if currency is not None and not re.fullmatch(r"[A-Z]{3}", currency):
        raise IziPaperError("Invalid currency in IZI card")
    maturity = item.get("maturity")

    return {
        "isin": isin,
        "card_price_pct": _decimal_text(price),
        "price_at_date_pct": _decimal_text(dated_price),
        "provider_ytm_pct": _decimal_text(ytm),
        "maturity": _day(maturity).isoformat() if maturity is not None else None,
        "currency": currency,
        "nominal": _decimal_text(_number(item, "facevalue", optional=True)),
        "name": _text(item, (("name",),), "name"),
        "request_date": request.isoformat(),
    }


def parse_catalog_cards(
    payload: bytes, *, as_of: date
) -> dict[str, dict[str, str | None]]:
    """Return card fields keyed by SECID. Request date does not date card price."""
    validate_calendar_date(as_of, "as_of")
    if type(payload) is not bytes:
        raise TypeError("payload must be the original bytes")
    if len(payload) > MAX_BYTES:
        raise IziPaperError("IZI export exceeds 2 MiB")
    envelope = _decode(payload)
    request = _day(envelope.get("date"))
    if request != as_of:
        raise IziPaperError("IZI request date differs from the catalog date")
    items = envelope.get("items")
    count = envelope.get("count")
    if (
        type(count) is not int
        or not 0 <= count <= 10
        or not isinstance(items, list)
        or len(items) != count
    ):
        raise IziPaperError("Expected 0..10 matching items")

    cards = {}
    for item in items:
        if not isinstance(item, dict) or item.get("type") != "bond":
            raise IziPaperError("Expected a bond card")
        uid = item.get("uid")
        if not isinstance(uid, str) or not _MOEX_UID.fullmatch(uid):
            raise IziPaperError("Expected a MOEX UID")
        secid = uid.removesuffix(":moex")
        if secid in cards:
            raise IziPaperError("Duplicate SECID in IZI export")
        cards[secid] = _card_fields(item, request)
    return cards
