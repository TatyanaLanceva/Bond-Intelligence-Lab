"""Local IZI Invest get_paper exports for bonds with explicit cash repayments."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import Any

from bond_intelligence.domain.bond_schedule import (
    BondScheduleEvent,
    BondScheduleEventType,
)
from bond_intelligence.domain.daily_market_session import PriceUnit
from bond_intelligence.domain.financial_math import _calculation_context
from bond_intelligence.domain.izi_paper import IziPaperSnapshot
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.domain.validators import validate_aware_datetime

from .izi_paper_mapper import (
    IziPaperError,
    IziPaperFieldMap,
    IziPaperMappingContext,
    _decimal,
    _decode,
    map_izi_paper_fields,
)

MAX_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class IziBond:
    snapshot: IziPaperSnapshot
    request_date: date
    price_at_date: Decimal | None
    price_money: Decimal | None
    maturity: date
    events: tuple[BondScheduleEvent, ...]
    prices: tuple[tuple[date, Decimal | None], ...]

    @property
    def secid(self) -> str:
        return self.snapshot.identifier.split(":")[0]


def _day(value: Any) -> date:
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise IziPaperError("Expected YYYY-MM-DD")
    return date.fromisoformat(value)


def _number(
    row: dict, key: str, *, optional: bool = False, zero: bool = False
) -> Decimal | None:
    value = _decimal(row, ((key,),), key)
    if value is None and optional:
        return None
    if (
        value is None
        or value < 0
        or (not zero and value == 0)
        or value >= 10**12
        or not -12 <= value.as_tuple().exponent <= 11
    ):
        raise IziPaperError("Invalid or missing value in IZI export")
    return value


def _schedule(
    paper: IziPaperSnapshot, maturity: date, payments: Any
) -> tuple[BondScheduleEvent, ...]:
    if not isinstance(payments, dict) or set(payments) != {"coupons"}:
        raise IziPaperError("Expected only the supported coupons schedule")
    coupons = payments["coupons"]
    if not isinstance(coupons, dict) or coupons.keys() - {"past", "future"}:
        raise IziPaperError("Unsupported coupon schedule")
    rows = coupons.get("future")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 4000:
        raise IziPaperError("Missing or oversized future schedule")
    seen = set()
    result = []
    principal = Decimal(0)
    redemption = False
    for row in rows:
        if not isinstance(row, dict) or row.keys() - {
            "date",
            "coupon",
            "facevalue",
            "amortization",
        }:
            raise IziPaperError("Unsupported future payment")
        day = _day(row.get("date"))
        if day in seen or not paper.metadata.retrieved_at.date() < day <= maturity:
            raise IziPaperError("Repeated or out-of-range future payment")
        seen.add(day)
        if _number(row, "facevalue") != paper.nominal:
            raise IziPaperError("Changing face value is not supported")
        amounts = [(BondScheduleEventType.COUPON, _number(row, "coupon", zero=True))]
        if "amortization" in row:
            repayment = _number(row, "amortization")
            principal += repayment
            redemption |= day == maturity
            amounts.append((BondScheduleEventType.AMORTIZATION, repayment))
        for kind, amount in amounts:
            result.append(
                BondScheduleEvent(
                    secid=paper.identifier.split(":")[0],
                    event_type=kind,
                    event_date=day,
                    amount=amount,
                    percent=None,
                    amount_currency=paper.nominal_currency,
                    metadata=paper.metadata,
                )
            )
    if not redemption or principal != paper.nominal:
        raise IziPaperError("Missing final redemption or unreconciled principal")
    return tuple(result)


def _bond(item: dict, request: date, source: SourceMetadata) -> IziBond:
    uid = item.get("uid")
    currency = item.get("currency")
    if not isinstance(uid, str) or not re.fullmatch(
        r"[A-Z0-9][A-Z0-9._-]{0,31}:moex", uid
    ):
        raise IziPaperError("Expected a MOEX UID")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        raise IziPaperError("Expected a currency")
    if item.get("type") != "bond" or item.get("price_unit") != "percent":
        raise IziPaperError("Expected a bond priced in percent of nominal")
    _number(item, "price")
    _number(item, "facevalue")
    paper = map_izi_paper_fields(
        item,
        context=IziPaperMappingContext(
            metadata=source,
            identifier=uid,
            field_map=IziPaperFieldMap(
                nominal_paths=(("facevalue",), *IziPaperFieldMap().nominal_paths),
            ),
            price_unit=PriceUnit.PERCENT_OF_NOMINAL,
            nominal_semantics_confirmed=True,
            yield_to_maturity_semantics_confirmed=True,
        ),
    )
    maturity = _day(item.get("maturity"))
    history = item.get("prices", {})
    if not isinstance(history, dict) or len(history) > 10000:
        raise IziPaperError("Invalid price history")
    prices = tuple(
        sorted((_day(day), _number(history, day, optional=True)) for day in history)
    )
    if prices and prices[-1][0] > source.retrieved_at.date():
        raise IziPaperError("Future price in history")
    dated = _number(item, "price_at_date", optional=True)
    observed = dict(prices).get(request)
    if dated is not None and observed is not None and dated != observed:
        raise IziPaperError("Dated price conflicts with price history")
    return IziBond(
        snapshot=paper,
        request_date=request,
        price_at_date=dated,
        price_money=_number(item, "price_money", optional=True),
        maturity=maturity,
        events=_schedule(paper, maturity, item.get("payments")),
        prices=prices,
    )


def parse_izi_bundle(payload: bytes, *, retrieved_at: datetime) -> tuple[IziBond, ...]:
    """The request date is not a timestamp for the undated card price."""
    validate_aware_datetime(retrieved_at, "retrieved_at")
    if len(payload) > MAX_BYTES:
        raise IziPaperError("IZI export exceeds 2 MiB")
    document = _decode(payload)
    request = _day(document.get("date"))
    if request > retrieved_at.date():
        raise IziPaperError("Request date exceeds retrieval date")
    count = document.get("count")
    items = document.get("items")
    if (
        type(count) is not int
        or not 1 <= count <= 10
        or not isinstance(items, list)
        or count != len(items)
        or any(not isinstance(item, dict) for item in items)
    ):
        raise IziPaperError("Expected 1..10 matching items")
    synthetic = document.get("synthetic", False)
    if type(synthetic) is not bool:
        raise IziPaperError("Invalid synthetic marker")
    source = SourceMetadata(
        source_id="synthetic" if synthetic else "izi-invest",
        dataset_id=sha256(payload).hexdigest(),
        retrieved_at=retrieved_at,
        schema_version="izi-get-paper-v1",
        provenance="local get_paper export",
    )
    with localcontext(_calculation_context(60)):
        bonds = tuple(_bond(item, request, source) for item in items)
    if len({bond.secid for bond in bonds}) != count:
        raise IziPaperError("Duplicate IZI security")
    return bonds
