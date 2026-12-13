"""Explicit monthly cash assumptions for one currency of a payment calendar."""

import re
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

from bond_intelligence.domain.financial_math import _calculation_context
from bond_intelligence.domain.validators import _to_decimal_finite

_CATEGORIES = ("coupon", "amortization", "redemption")
_DATED_KINDS = ("tax", "fee", "reserve")
_ZERO = Decimal(0)
_MAX_MONTHS = 1200


def _index(month: str) -> int:
    if not isinstance(month, str) or not re.fullmatch(
        r"[0-9]{4}-(0[1-9]|1[0-2])", month
    ):
        raise ValueError("Expected YYYY-MM")
    year = int(month[:4])
    if not year:
        raise ValueError("Invalid calendar year")
    return year * 12 + int(month[5:]) - 1


def _amount(value: Decimal, field: str) -> Decimal:
    _to_decimal_finite(value, field)
    if value < 0 or value >= 10**30 or not -12 <= value.as_tuple().exponent < 30:
        raise ValueError(f"{field} outside the supported numeric range")
    return value


def _read(row: dict, key: str) -> Decimal:
    text = row.get(key)
    if (
        not isinstance(text, str)
        or len(text) > 64
        or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]{1,3})?", text)
    ):
        raise ValueError(f"Expected a decimal string for {key}")
    return _amount(Decimal(text), key)


def _cash_by_month(calendar: dict) -> dict[int, tuple[Decimal, Decimal]]:
    if not isinstance(calendar, dict) or not isinstance(calendar.get("months"), list):
        raise ValueError("Expected a single-currency monthly calendar")
    by_month = {}
    totals = dict.fromkeys(_CATEGORIES, _ZERO)
    for row in calendar["months"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid monthly calendar entry")
        index = _index(row.get("month"))
        if index in by_month:
            raise ValueError("Duplicate calendar month")
        amounts = {key: _read(row, key) for key in _CATEGORIES}
        for key, value in amounts.items():
            totals[key] += value
        by_month[index] = (
            amounts["coupon"],
            amounts["amortization"] + amounts["redemption"],
        )
    if any(key in calendar for key in _CATEGORIES):
        for key, total in totals.items():
            if total != _read(calendar, key):
                raise ValueError(f"Monthly calendar does not reconcile with {key}")
    return by_month


def _strings(values: dict[str, Decimal]) -> dict[str, str]:
    return {key: format(value, "f") for key, value in values.items()}


def _period(calendar: dict, start: str, end: str) -> dict[str, tuple[Decimal, Decimal]]:
    first, last = _index(start), _index(end)
    if not 1 <= last - first + 1 <= _MAX_MONTHS:
        raise ValueError("Expected 1..1200 months in chronological order")
    by_month = _cash_by_month(calendar)
    result = {}
    for index in range(first, last + 1):
        year, offset = divmod(index, 12)
        result[f"{year:04d}-{offset + 1:02d}"] = by_month.get(index, (_ZERO, _ZERO))
    return result


def _report(
    period: dict[str, tuple[Decimal, Decimal]],
    costs: dict[str, dict[str, Decimal]],
    monthly_goal: Decimal,
) -> dict:
    _amount(monthly_goal, "monthly_goal")
    totals = defaultdict(Decimal)
    months = []
    for month, (coupon, capital) in period.items():
        net = coupon - costs[month]["tax"] - costs[month]["fee"]
        amounts = {
            "gross_coupon": coupon,
            **costs[month],
            "net_coupon": net,
            "capital": capital,
            "goal": monthly_goal,
            "gap": net - monthly_goal,
        }
        for key, value in amounts.items():
            totals[key] += value
        months.append({"month": month, **_strings(amounts)})
    return {
        "start_month": months[0]["month"],
        "end_month": months[-1]["month"],
        "monthly_goal": format(monthly_goal, "f"),
        "months": months,
        "totals": _strings(totals),
    }


def apply_cash_scenario(
    calendar: dict,
    *,
    start_month: str,
    end_month: str,
    coupon_tax_pct: Decimal,
    monthly_fee: Decimal,
    monthly_goal: Decimal,
) -> dict:
    """Compare net coupon cash to a goal over 1..1200 inclusive months.

    Round the assumed deduction once per month's gross coupons, half up to
    0.01. Charge the fixed fee every month, even without scheduled receipts.
    Principal never offsets a shortfall. Zero gross receipts mean no events
    with positive coupons were listed. The caller verifies calendar coverage.
    """
    with localcontext(_calculation_context(80)):
        if _amount(coupon_tax_pct, "coupon_tax_pct") > 100:
            raise ValueError("Coupon tax percentage exceeds 100")
        _amount(monthly_fee, "monthly_fee")
        period = _period(calendar, start_month, end_month)
        costs = {}
        for month, (coupon, _) in period.items():
            tax = (coupon * coupon_tax_pct / 100).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            costs[month] = {"tax": tax, "fee": monthly_fee}
        return {
            **_report(period, costs, monthly_goal),
            "coupon_tax_pct": format(coupon_tax_pct, "f"),
            "monthly_fee": format(monthly_fee, "f"),
        }


def apply_dated_costs(
    calendar: dict,
    *,
    start_month: str,
    end_month: str,
    monthly_goal: Decimal,
    entries: list[dict],
) -> dict:
    """Apply explicit amounts in their calendar months without further rounding.

    An empty list assumes no deductions. Reserve contributions are tracked
    separately so that the later tax or fee is deducted only once.
    """
    if not isinstance(entries, list):
        raise TypeError("Expected a list of dated costs")
    with localcontext(_calculation_context(80)):
        period = _period(calendar, start_month, end_month)
        costs = {month: dict.fromkeys(_DATED_KINDS, _ZERO) for month in period}
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict) or entry.keys() != {
                "date",
                "kind",
                "amount",
            }:
                raise ValueError("Expected exactly date, kind and amount")
            day, kind = entry["date"], entry["kind"]
            if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                raise ValueError("Expected YYYY-MM-DD")
            if day[:7] not in costs or kind not in _DATED_KINDS:
                raise ValueError("Cost outside the scenario period or unknown kind")
            amount = _amount(entry["amount"], "amount")
            key = (day, kind, amount)
            if key in seen:
                raise ValueError("Duplicate dated cost")
            seen.add(key)
            costs[day[:7]][kind] += amount
        return _report(period, costs, monthly_goal)
