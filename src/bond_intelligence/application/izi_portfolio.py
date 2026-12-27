"""Reconcile actual IZI holdings, paged event exports and paper-card dates."""

from datetime import datetime
from decimal import Decimal, localcontext
from hashlib import sha256

from bond_intelligence.application.bond_plan import summarize_payments
from bond_intelligence.application.cash_scenario import (
    apply_cash_scenario,
    apply_dated_costs,
)
from bond_intelligence.application.payment_calendar import payment_calendar
from bond_intelligence.domain.bond_schedule import (
    BondScheduleEvent,
    BondScheduleEventType,
)
from bond_intelligence.domain.financial_math import _calculation_context
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.domain.validators import validate_aware_datetime
from bond_intelligence.infrastructure.market_data.izi_events import (
    Receipt,
    Schedule,
    read_events,
    read_schedules,
)
from bond_intelligence.infrastructure.market_data.izi_positions import (
    PortfolioSnapshot,
    parse_positions,
)


def _pair(
    receipts: tuple[Receipt, ...], cards: dict[str, Schedule]
) -> dict[Receipt, Receipt]:
    """Use only a unique, one-to-one match on the same or following card day."""
    index = {
        (p.uid, p.kind, p.day.toordinal()): p
        for card in cards.values()
        for p in card.payments
    }
    matched = {}
    for entry in receipts:
        candidates = []
        for offset in (0, 1):
            key = (entry.uid, entry.kind, entry.day.toordinal() + offset)
            payment = index.get(key)
            if payment is not None and (
                payment.per_unit == entry.per_unit
                or (entry.per_unit is None and payment.per_unit == 0)
            ):
                candidates.append(payment)
        if len(candidates) != 1 or candidates[0] in matched:
            raise ValueError("Missing or ambiguous portfolio-to-card payment match")
        matched[candidates[0]] = entry
    return matched


def _aggregate(
    portfolio: PortfolioSnapshot,
    cards: dict[str, Schedule],
    matched: dict[Receipt, Receipt],
    metadata: SourceMetadata,
) -> dict:
    positions, excluded, uncertain, events = [], [], [], []
    dates = {}
    quantities, maturities = {}, {}
    total_value = total_accrued = total_nominal = Decimal(0)
    extra_coupon = extra_principal = Decimal(0)
    for position in sorted(portfolio.positions, key=lambda p: p.uid):
        card = cards[position.uid]
        secid = card.uid.split(":")[0]
        qty = position.quantity
        quantities[secid] = qty
        maturities[secid] = card.maturity
        total_value += position.dirty_value
        accrued = position.accrued * qty
        total_accrued += accrued
        remaining = position.outstanding * qty
        total_nominal += remaining
        unknown = extras = 0
        for payment in card.payments:
            coupon = payment.kind == "coupon"
            row = {
                "secid": secid,
                "date": payment.day.isoformat(),
                "kind": payment.kind,
            }
            gross = payment.per_unit * qty
            if payment not in matched:
                extras += 1
                excluded.append({**row, "amount": str(gross)})
                if coupon:
                    extra_coupon += gross
                else:
                    extra_principal += gross
                continue
            original = matched[payment].day
            if coupon and payment.per_unit == 0:
                unknown += 1
                uncertain.append({**row, "portfolio_date": original.isoformat()})
                continue
            kind = (
                BondScheduleEventType.COUPON
                if coupon
                else BondScheduleEventType.AMORTIZATION
            )
            if not coupon:
                remaining -= gross
            dates[secid, row["date"], coupon] = original.isoformat()
            events.append(
                BondScheduleEvent(
                    secid=secid,
                    event_type=kind,
                    event_date=payment.day,
                    amount=payment.per_unit,
                    amount_currency=portfolio.currency,
                    percent=None,
                    metadata=metadata,
                )
            )
        positions.append(
            {
                "secid": secid,
                "quantity": qty,
                "maturity": card.maturity.isoformat(),
                "dirty_value": str(position.dirty_value),
                "accrued": str(accrued),
                "clean_pct": str(position.clean_pct),
                "outstanding": str(position.outstanding * qty),
                "unmatched_principal": str(remaining),
                "undetermined_coupons": unknown,
                "excluded_events": extras,
                "inconsistent_face_dates": [
                    day.isoformat() for day in card.inconsistent_face_dates
                ],
            }
        )

    calendar = summarize_payments(
        payment_calendar(events, quantities, portfolio.as_of, max(maturities.values())),
        maturities,
        portfolio.currency,
    )
    for row in calendar["payments"]:
        row["portfolio_date"] = dates[
            row["secid"], row["date"], row["category"] == "coupon"
        ]
    principal = Decimal(calendar["amortization"]) + Decimal(calendar["redemption"])
    if (
        principal != portfolio.principal_total
        or Decimal(calendar["coupon"]) != portfolio.coupon_total
        or len(events) + len(uncertain) != portfolio.event_count
    ):
        raise ValueError("Projected calendar differs from portfolio control totals")
    return {
        "as_of": portfolio.as_of.isoformat(),
        "currency": portfolio.currency,
        "synthetic": portfolio.synthetic,
        "position_count": len(positions),
        "units": sum(quantities.values()),
        "dirty_value": str(total_value),
        "accrued": str(total_accrued),
        "outstanding": str(total_nominal),
        "unmatched_principal": str(total_nominal - principal),
        "event_count": portfolio.event_count,
        "undetermined_coupons": len(uncertain),
        "different_dates": sum(a.day != b.day for a, b in matched.items()),
        "different_months": sum(
            (a.day.year, a.day.month) != (b.day.year, b.day.month)
            for a, b in matched.items()
        ),
        "excluded_coupons": str(extra_coupon),
        "excluded_principal": str(extra_principal),
        "excluded": excluded,
        "undetermined": uncertain,
        "calendar": calendar,
        "positions": positions,
        "scenario": None,
    }


def _distribution(report: dict, first: int, last: int) -> dict:
    """Compare gross receipts with equal spacing in an explicit full-year window."""
    if not (
        type(first) is int
        and type(last) is int
        and int(report["as_of"][:4]) < first <= last <= 9999
        and last - first < 100
    ):
        raise ValueError("Expected 1..100 full calendar years after the snapshot")
    by_month = {row["month"]: row for row in report["calendar"]["months"]}
    years = []
    for year in range(first, last + 1):
        months = []
        coupons = principal = Decimal(0)
        for month in range(1, 13):
            key = f"{year:04}-{month:02}"
            row = by_month.get(key)
            coupon = Decimal(row["coupon"]) if row else Decimal(0)
            coupons += coupon
            if row:
                principal += Decimal(row["redemption"]) + Decimal(row["amortization"])
            months.append({"month": key, "coupon": str(coupon)})
        for point in months:
            amount = Decimal(point["coupon"])
            point["share_pct"] = str(100 * amount / coupons) if coupons else None
            point["vs_mean"] = str(amount - coupons / 12)
        years.append(
            {
                "year": str(year),
                "coupon": str(coupons),
                "monthly_mean": str(coupons / 12),
                "months": months,
                "principal": str(principal),
            }
        )
    total = sum(Decimal(row["principal"]) for row in years)
    for row in years:
        amount = Decimal(row["principal"])
        row["share_pct"] = str(100 * amount / total) if total else None
        row["vs_mean"] = str(amount - total / len(years))
    return {
        "principal": str(total),
        "equal_year_pct": str(Decimal(100) / len(years)),
        "equal_month_pct": str(Decimal(100) / 12),
        "years": years,
    }


def build_portfolio_report(
    source: bytes,
    *,
    card_files: tuple[bytes, ...],
    event_files: tuple[bytes, ...] = (),
    retrieved_at: datetime,
    scenario: dict | None = None,
    ladder: tuple[int, int] | None = None,
) -> dict:
    """Only add a net-income projection when all scenario terms are explicit."""
    validate_aware_datetime(retrieved_at, "retrieved_at")
    portfolio = parse_positions(source)
    if retrieved_at.date() != portfolio.as_of:
        raise ValueError("Expected same-day snapshots with explicit time zone")
    receipts = read_events(source, event_files, portfolio)
    cards = read_schedules(card_files, portfolio)
    matched = _pair(receipts, cards)
    metadata = SourceMetadata(
        source_id="synthetic" if portfolio.synthetic else "izi-invest",
        dataset_id=portfolio.digest,
        retrieved_at=retrieved_at,
        data_date=portfolio.as_of,
        schema_version="izi-portfolio-v1",
    )
    with localcontext(_calculation_context(60)):
        result = _aggregate(portfolio, cards, matched, metadata)
        if ladder is not None:
            result["distribution"] = _distribution(result, *ladder)
    result["version"] = metadata.schema_version
    result["retrieved_at"] = retrieved_at.isoformat()
    result["input_sha256"] = {
        "portfolio": portfolio.digest,
        "cards": sorted(sha256(data).hexdigest() for data in card_files),
        "events": sorted(sha256(data).hexdigest() for data in event_files),
    }
    if scenario is not None:
        apply = apply_dated_costs if "entries" in scenario else apply_cash_scenario
        projection = apply(result["calendar"], **scenario)
        if (
            projection["start_month"] <= result["as_of"][:7]
            or projection["end_month"]
            > max(c.maturity for c in cards.values()).isoformat()[:7]
        ):
            raise ValueError("Use full months following the snapshot through maturity")
        result["scenario"] = projection
    return result
