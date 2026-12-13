"""Validate the bond portion and control totals of a local get_portfolio export."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import Any

from bond_intelligence.domain.financial_math import _calculation_context
from bond_intelligence.domain.validators import validate_nonempty_string

from .izi_bundle import MAX_BYTES, _day, _number
from .izi_paper_mapper import IziPaperError, _decode

_HALF_CENT = Decimal("0.005")


@dataclass(frozen=True, slots=True)
class Holding:
    """Principal, clean percentage and accrued interest per bond, total dirty value."""

    uid: str
    quantity: int
    outstanding: Decimal
    clean_pct: Decimal
    accrued: Decimal
    dirty_value: Decimal


@dataclass(frozen=True, slots=True)
class PortfolioSnapshot:
    """One currency, with provider control totals for the full future event list."""

    as_of: date
    currency: str
    synthetic: bool
    positions: tuple[Holding, ...]
    event_count: int
    coupon_total: Decimal
    principal_total: Decimal
    digest: str


def _object(value: Any) -> dict:
    if not isinstance(value, dict):
        raise IziPaperError("Expected an object in IZI portfolio")
    return value


def _count(block: dict) -> int:
    count = block.get("count")
    if type(count) is not int or not 0 <= count < 10**12:
        raise IziPaperError("Invalid portfolio count")
    return count


def _holding(uid: str, item: dict, reference: dict, currency: str) -> Holding:
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,31}:moex", uid):
        raise IziPaperError("Expected a MOEX bond UID")
    if reference.get("type") != "bond" or reference.get("currency") != currency:
        raise IziPaperError("Inconsistent bond reference type or currency")
    if item.get("currency", currency) != currency or (
        "curs" in item and _number(item, "curs") != 1
    ):
        raise IziPaperError("Converted bond prices are unsupported")

    count = _number(item, "cnt")
    if count != count.to_integral_value():
        raise IziPaperError("Expected whole securities")
    outstanding = _number(item, "facevalue")
    clean_pct = _number(item, "raw_price")
    clean = _number(item, "price_pc")
    if clean_pct * outstanding / 100 != clean:
        raise IziPaperError("Clean price does not reconcile with nominal")
    accrued = _number(item, "nkd_pc", zero=True)
    if "nkd" in item and _number(item, "nkd", zero=True) != accrued:
        raise IziPaperError("Inconsistent accrued interest")
    dirty = _number(item, "summa")
    if abs((clean + accrued) * count - dirty) > _HALF_CENT:
        raise IziPaperError("Position value does not reconcile with dirty price")
    return Holding(uid, int(count), outstanding, clean_pct, accrued, dirty)


def _positions(block: dict, papers: dict, currency: str) -> tuple[Holding, ...]:
    items = block.get("items")
    if not isinstance(items, list) or len(items) != _count(block):
        raise IziPaperError("Incomplete positions list")
    seen = set()
    holdings = []
    for item in items:
        uid = validate_nonempty_string(_object(item).get("uid"), "uid")
        if uid != uid.strip() or uid in seen:
            raise IziPaperError("Invalid or repeated position UID")
        seen.add(uid)
        kind = validate_nonempty_string(item.get("type"), "type")
        if kind == "bond":
            holdings.append(_holding(uid, item, _object(papers.get(uid)), currency))
        elif uid in papers and _object(papers[uid]).get("type") == "bond":
            raise IziPaperError("Bond reference conflicts with position type")
    if not holdings:
        raise IziPaperError("Expected at least one bond")
    reported = _number(_object(block.get("by_type")), "bond")
    if abs(sum(h.dirty_value for h in holdings) - reported) > _HALF_CENT:
        raise IziPaperError("Bond portfolio value does not reconcile")
    return tuple(holdings)


def _total(totals: dict, key: str) -> Decimal:
    # IZI omits zero categories in totals. An explicit null is still invalid.
    return _number(totals, key, zero=True) if key in totals else Decimal(0)


def parse_positions(payload: bytes) -> PortfolioSnapshot:
    """Read controls independently of any truncated events_future.items sample."""
    if not isinstance(payload, bytes) or len(payload) > MAX_BYTES:
        raise IziPaperError("Expected up to 2 MiB of UTF-8 bytes")
    with localcontext(_calculation_context(60)):
        try:
            document = _decode(payload)
            summary = _object(document.get("summary"))
            as_of = _day(summary.get("date"))
        except ValueError:
            # JSON duplicate-key and date errors may reveal private input.
            raise IziPaperError("Invalid IZI portfolio JSON or date") from None
        synthetic = document.get("synthetic", False)
        currency = summary.get("currency")
        if type(synthetic) is not bool:
            raise IziPaperError("Invalid synthetic marker")
        if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
            raise IziPaperError("Expected a portfolio currency")
        papers = _object(_object(document.get("reference")).get("papers"))
        positions = _positions(_object(document.get("positions")), papers, currency)
        events = _object(document.get("events_future"))
        totals = _object(events.get("totals"))
        return PortfolioSnapshot(
            as_of=as_of,
            currency=currency,
            synthetic=synthetic,
            positions=positions,
            event_count=_count(events),
            coupon_total=_total(totals, "coupons"),
            principal_total=_total(totals, "amortizations"),
            digest=sha256(payload).hexdigest(),
        )
