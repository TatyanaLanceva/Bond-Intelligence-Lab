"""Read bounded IZI portfolio event windows and independent bond schedules."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from bond_intelligence.domain.financial_math import _calculation_context

from .izi_bundle import MAX_BYTES, _day, _number
from .izi_paper_mapper import IziPaperError, _decode
from .izi_positions import Holding, PortfolioSnapshot, _count, _object, _total


@dataclass(frozen=True, slots=True)
class Receipt:
    uid: str
    day: date
    kind: str
    per_unit: Decimal | None

    @property
    def key(self) -> tuple[str, date, str]:
        return self.uid, self.day, self.kind


@dataclass(frozen=True, slots=True)
class Schedule:
    uid: str
    maturity: date
    payments: tuple[Receipt, ...]
    inconsistent_face_dates: tuple[date, ...]


def _document(data: bytes, portfolio: PortfolioSnapshot) -> dict:
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise IziPaperError("Invalid export size")
    document = _decode(data)
    if document.get("synthetic", False) is not portfolio.synthetic:
        raise IziPaperError("Cannot combine synthetic and unmarked inputs")
    if "summary" in document:
        summary = _object(document["summary"])
        if (
            _day(summary.get("date")) != portfolio.as_of
            or summary.get("currency") != portfolio.currency
        ):
            raise IziPaperError("Inconsistent event export date or currency")
    return dict(document)


def _window(
    data: bytes,
    portfolio: PortfolioSnapshot,
    holdings: dict[str, Holding],
    *,
    allow_preview: bool = False,
) -> set[Receipt]:
    block = _object(_document(data, portfolio).get("events_future"))
    count = _count(block)
    rows = block.get("items")
    if not isinstance(rows, list) or not rows or len(rows) > 200:
        raise IziPaperError("Expected 1..200 future events in each window")
    shown = block.get("shown", count)
    if (
        type(shown) is not int
        or shown != len(rows)
        or shown > count
        or (not allow_preview and shown != count)
    ):
        raise IziPaperError("Incomplete event window")
    values = {"coupon": Decimal(0), "amortization": Decimal(0)}
    found = set()
    for row in rows:
        uid = _object(row).get("uid")
        kind = row.get("type")
        day = _day(row.get("date"))
        if (
            uid not in holdings
            or kind not in values
            or ("event" in row and row["event"] != kind + "s")
            or day <= portfolio.as_of
            or row.get("future") is not True
            or row.get("currency", portfolio.currency) != portfolio.currency
            or _number(row, "cnt") != holdings[uid].quantity
            or ("nalog_pc" in row and _number(row, "nalog_pc", zero=True) != 0)
        ):
            raise IziPaperError("Incompatible event, tax, position or currency")
        if kind == "coupon" and "v_pc" not in row and "s_pc" not in row:
            # Empty amounts must match a zero placeholder on the card.
            amount = None
        else:
            amount = _number(row, "v_pc", zero=kind == "coupon")
            gross = _number(row, "s_pc", zero=kind == "coupon")
            if amount * holdings[uid].quantity != gross:
                raise IziPaperError("Invalid event quantity or total")
            values[kind] += gross
        found.add(Receipt(uid, day, kind, amount))
    if len(found) != len(rows):
        raise IziPaperError("Repeated event")
    if count == shown:
        totals = _object(block.get("totals"))
        if values["coupon"] != _total(totals, "coupons") or values[
            "amortization"
        ] != _total(totals, "amortizations"):
            raise IziPaperError("Window amounts disagree with control totals")
    return found


def read_events(
    source: bytes, windows: tuple[bytes, ...], portfolio: PortfolioSnapshot
) -> tuple[Receipt, ...]:
    """Cross-check the portfolio preview, every window and the entire export."""
    holdings = {h.uid: h for h in portfolio.positions}
    result = {}
    with localcontext(_calculation_context(60)):
        preview = _window(source, portfolio, holdings, allow_preview=True)
        for payload in windows or (source,):
            for receipt in _window(payload, portfolio, holdings):
                if receipt.key in result:
                    raise IziPaperError("Overlapping windows or conflicting events")
                result[receipt.key] = receipt
        if len(result) != portfolio.event_count or not preview.issubset(
            result.values()
        ):
            raise IziPaperError("Missing or inconsistent portfolio events")
        totals = {"coupon": Decimal(0), "amortization": Decimal(0)}
        for event in result.values():
            if event.per_unit is not None:
                totals[event.kind] += event.per_unit * holdings[event.uid].quantity
        if (
            totals["coupon"] != portfolio.coupon_total
            or totals["amortization"] != portfolio.principal_total
        ):
            raise IziPaperError("All-window amounts disagree with portfolio")
    return tuple(result[key] for key in sorted(result))


def _schedule(item: dict, holding: Holding, portfolio: PortfolioSnapshot) -> Schedule:
    if (
        item.get("type") != "bond"
        or item.get("price_unit") != "percent"
        or item.get("currency") != portfolio.currency
        or _number(item, "facevalue") != holding.outstanding
        or _number(item, "price") != holding.clean_pct
    ):
        raise IziPaperError("Card must agree with the position and currency")
    maturity = _day(item.get("maturity"))
    payments = _object(item.get("payments"))
    coupons = _object(payments.get("coupons"))
    rows = coupons.get("future")
    if (
        set(payments) != {"coupons"}
        or coupons.keys() - {"past", "future"}
        or not isinstance(rows, list)
        or not 1 <= len(rows) <= 4000
    ):
        raise IziPaperError("Invalid or unsupported card schedule")
    seen = set()
    events = []
    remaining = holding.outstanding
    inconsistent = []
    for row in sorted(rows, key=lambda x: _day(_object(x).get("date"))):
        day = _day(row["date"])
        if (
            day in seen
            or remaining == 0
            or not portfolio.as_of < day <= maturity
            or row.keys() - {"date", "facevalue", "coupon", "amortization"}
            or not ("coupon" in row or "amortization" in row)
        ):
            raise IziPaperError("Ambiguous, conditional or out-of-range card payment")
        seen.add(day)
        if _number(row, "facevalue") != remaining:
            # Memorize the discrepancy. Never derive cash from this field.
            inconsistent.append(day)
        for kind in ("coupon", "amortization"):
            if kind not in row:
                continue
            amount = _number(row, kind, zero=kind == "coupon")
            if kind == "amortization":
                remaining -= amount
                if remaining < 0:
                    raise IziPaperError("Scheduled principal exceeds nominal")
            events.append(Receipt(holding.uid, day, kind, amount))
    return Schedule(holding.uid, maturity, tuple(events), tuple(inconsistent))


def read_schedules(
    payloads: tuple[bytes, ...], portfolio: PortfolioSnapshot
) -> dict[str, Schedule]:
    """Permit incomplete redemptions only for an explicitly qualified report."""
    holdings = {h.uid: h for h in portfolio.positions}
    result = {}
    with localcontext(_calculation_context(60)):
        for payload in payloads:
            doc = _document(payload, portfolio)
            items = doc.get("items")
            if (
                _day(doc.get("date")) != portfolio.as_of
                or not isinstance(items, list)
                or not 1 <= len(items) <= 10
                or len(items) != _count(doc)
            ):
                raise IziPaperError("Invalid card bundle date or count")
            for item in items:
                uid = _object(item).get("uid")
                if uid in result or uid not in holdings:
                    raise IziPaperError("Repeated or unexpected bond card")
                result[uid] = _schedule(item, holdings[uid], portfolio)
    if result.keys() != holdings.keys():
        raise IziPaperError("Missing bond cards")
    return result
