"""Single-bond valuation for a known, fixed schedule in one currency."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, DecimalException, localcontext

from .cashflows import CashFlow
from .financial_math import _calculation_context, xirr, xnpv
from .validators import _to_decimal_finite, validate_calendar_date


@dataclass(frozen=True, slots=True)
class BondValuation:
    """Unrounded amounts per bond and sensitivities to annual effective yield."""

    clean_amount: Decimal
    dirty_amount: Decimal
    annual_yield: Decimal
    modified_duration: Decimal
    convexity: Decimal
    shocked_amount: Decimal


def value_bond(
    *,
    settlement: date,
    outstanding: Decimal,
    clean_price_pct: Decimal,
    accrued: Decimal,
    payments: tuple[CashFlow, ...],
    shock_bps: int,
) -> BondValuation:
    """Price future receipts on ACT/365 Fixed with annual compounding.

    The caller verifies the schedule's completeness, currency and entitlements.
    Clean price is a percentage of outstanding principal. Accrued interest
    is a cash amount. Yield is a fraction. Duration and convexity are -P'/P
    and P''/P for dirty price P. The shock reprices the same payments in full.
    """
    validate_calendar_date(settlement, "settlement")
    for name, value in (
        ("outstanding", outstanding),
        ("clean_price_pct", clean_price_pct),
    ):
        if _to_decimal_finite(value, name) <= 0:
            raise ValueError(f"{name} must be positive")
    if _to_decimal_finite(accrued, "accrued") < 0:
        raise ValueError("accrued must be non-negative")
    if type(shock_bps) is not int:
        raise TypeError("shock_bps must be an integer")
    if not 1 <= shock_bps <= 10_000:
        raise ValueError("shock_bps must be between 1 and 10000")
    if not isinstance(payments, tuple):
        raise TypeError("payments must be a tuple of CashFlow")
    for flow in payments:
        if not isinstance(flow, CashFlow):
            raise TypeError("payments must contain CashFlow values")
        if flow.date <= settlement:
            raise ValueError("payments must be after settlement")
        if flow.amount < 0:
            raise ValueError("payments must be non-negative")
    receipts = [flow for flow in payments if flow.amount > 0]
    if not receipts:
        raise ValueError("at least one positive payment is required")

    try:
        with localcontext(_calculation_context(50)):
            clean = outstanding * clean_price_pct / 100
            dirty = clean + accrued
            annual_yield = xirr(
                [CashFlow(settlement, -dirty), *receipts],
                tolerance=Decimal("1e-20"),
                max_iterations=160,
            )
            growth = 1 + annual_yield
            present = first = second = Decimal(0)
            for flow in receipts:
                years = Decimal((flow.date - settlement).days) / 365
                pv = flow.amount / growth**years
                present += pv
                first += years * pv
                second += years * (years + 1) * pv
            if abs(present - dirty) > dirty * Decimal("1e-14"):
                raise ValueError("Yield does not reproduce the dirty price")

            # Anchor XNPV at settlement, including no purchase cost in the PV.
            shocked = xnpv(
                annual_yield + Decimal(shock_bps) / 10_000,
                [CashFlow(settlement, Decimal(0)), *receipts],
            )
            if clean <= 0 or shocked <= 0:
                raise ValueError("Bond valuation underflow")
            return BondValuation(
                clean_amount=clean,
                dirty_amount=dirty,
                annual_yield=annual_yield,
                modified_duration=first / (dirty * growth),
                convexity=second / (dirty * growth**2),
                shocked_amount=shocked,
            )
    except DecimalException as exc:
        raise ValueError("Bond valuation exceeds the supported numeric range") from exc
