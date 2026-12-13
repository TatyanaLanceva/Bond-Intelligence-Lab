"""Gross fixed cash-flow calendars and yield sensitivity by currency."""

from collections import defaultdict
from datetime import date
from decimal import Decimal, localcontext
from typing import Any

from bond_intelligence.application.payment_calendar import Payment, payment_calendar
from bond_intelligence.domain.bond_schedule import BondScheduleEventType
from bond_intelligence.domain.bond_valuation import BondValuation, value_bond
from bond_intelligence.domain.cashflows import CashFlow
from bond_intelligence.domain.financial_math import _calculation_context
from bond_intelligence.domain.planning import PlannedPosition

_CATEGORIES = ("coupon", "amortization", "redemption")


def _zeroes() -> dict[str, Decimal]:
    return dict.fromkeys(_CATEGORIES, Decimal(0))


def summarize_payments(
    calendar: tuple[Payment, ...], maturities: dict[str, date], currency: str
) -> dict[str, Any]:
    """Total only known future cash amounts within one currency."""
    totals = _zeroes()
    months = defaultdict(_zeroes)
    years = defaultdict(_zeroes)
    payments = []
    for payment in calendar:
        event = payment.event
        amount = payment.gross
        if amount is None or event.amount_currency != currency:
            raise ValueError("Missing amount or mixed currencies in payment calendar")
        when = event.event_date.isoformat()
        if event.event_type is BondScheduleEventType.COUPON:
            category = "coupon"
        elif event.event_date == maturities[event.secid]:
            category = "redemption"
        else:
            category = "amortization"
        totals[category] += amount
        months[when[:7]][category] += amount
        years[when[:4]][category] += amount
        payments.append(
            {
                "date": when,
                "secid": event.secid,
                "category": category,
                "amount": str(amount),
            }
        )
    return {
        **{key: str(value) for key, value in totals.items()},
        "payments": sorted(
            payments, key=lambda row: (row["date"], row["secid"], row["category"])
        ),
        "months": [
            {"month": month, **{key: str(value) for key, value in amounts.items()}}
            for month, amounts in sorted(months.items())
        ],
        "years": [
            {"year": year, **{key: str(value) for key, value in amounts.items()}}
            for year, amounts in sorted(years.items())
        ],
    }


def _calendar(positions: list[PlannedPosition]) -> dict[str, Any]:
    maturities = {pos.secid: pos.maturity for pos in positions}
    calendar = payment_calendar(
        (event for pos in positions for event in pos.events),
        {pos.secid: pos.quantity for pos in positions},
        positions[0].settlement,
        max(maturities.values()),
    )
    return summarize_payments(calendar, maturities, positions[0].currency)


def _price(position: PlannedPosition, shock_bps: int) -> BondValuation:
    return value_bond(
        settlement=position.settlement,
        outstanding=position.outstanding,
        clean_price_pct=position.clean_price_pct,
        accrued=position.accrued,
        payments=tuple(
            CashFlow(event.event_date, event.amount) for event in position.events
        ),
        shock_bps=shock_bps,
    )


def _risk(positions: list[PlannedPosition], shock_bps: int) -> dict[str, Any]:
    priced = [(p, _price(p, shock_bps)) for p in positions]
    dirty = sum(v.dirty_amount * p.quantity for p, v in priced)
    shocked = sum(v.shocked_amount * p.quantity for p, v in priced)
    rows = []
    duration = convexity = Decimal(0)
    for position, valuation in priced:
        cost = valuation.dirty_amount * position.quantity
        weight = cost / dirty
        duration += weight * valuation.modified_duration
        convexity += weight * valuation.convexity
        rows.append(
            {
                "secid": position.secid,
                "input_sha256": position.metadata.dataset_id,
                "quantity": position.quantity,
                "maturity": position.maturity.isoformat(),
                "clean_value": str(valuation.clean_amount * position.quantity),
                "accrued": str(position.accrued * position.quantity),
                "dirty_value": str(cost),
                "weight_pct": str(weight * 100),
                "yield_pct": str(valuation.annual_yield * 100),
                "modified_duration": str(valuation.modified_duration),
                "convexity": str(valuation.convexity),
                "shocked_value": str(valuation.shocked_amount * position.quantity),
            }
        )
    return {
        "dirty_value": str(dirty),
        "shocked_value": str(shocked),
        "shock_change": str(shocked - dirty),
        "modified_duration": str(duration),
        "convexity": str(convexity),
        "positions": rows,
    }


def build_plan(
    positions: tuple[PlannedPosition, ...], *, shock_bps: int
) -> dict[str, Any]:
    """Build an all-or-nothing scenario, never mixing dates, origins or currencies."""
    if not 1 <= len(positions) <= 100:
        raise ValueError("Expected 1..100 positions")
    first = positions[0]
    kind = first.metadata.source_id
    if kind not in ("local", "synthetic"):
        raise ValueError("Unsupported source kind")
    groups = defaultdict(list)
    inputs = {}
    seen = set()
    for pos in sorted(positions, key=lambda item: item.secid):
        if pos.secid in seen:
            raise ValueError("Each SECID must appear once across all files")
        seen.add(pos.secid)
        if pos.settlement != first.settlement or pos.metadata.source_id != kind:
            raise ValueError("All inputs must have the same settlement and kind")
        groups[pos.currency].append(pos)
        inputs[pos.metadata.dataset_id] = pos.metadata.retrieved_at.isoformat()
    with localcontext(_calculation_context(60)):
        return {
            "version": "bond-plan-v1",
            "kind": kind,
            "settlement": first.settlement.isoformat(),
            "inputs": [
                {"sha256": key, "retrieved_at": timestamp}
                for key, timestamp in sorted(inputs.items())
            ],
            "shock_bps": shock_bps,
            "currencies": [
                {
                    "currency": currency,
                    **_calendar(group),
                    **_risk(group, shock_bps),
                }
                for currency, group in sorted(groups.items())
            ],
        }
