"""Strict input for a fixed, unconditional future cash-flow scenario."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from .bond_schedule import BondScheduleEvent, BondScheduleEventType
from .financial_math import _calculation_context
from .source_metadata import SourceMetadata
from .validators import validate_calendar_date


def _check_amount(value: Decimal, field: str, *, positive: bool = False) -> None:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value < 0
        or (positive and value == 0)
        or value >= 10**12
        or value.as_tuple().exponent < -8
        or value.as_tuple().exponent > 11
    ):
        raise ValueError(f"{field} is missing, invalid or outside the supported range")


@dataclass(frozen=True, slots=True)
class PlannedPosition:
    """One position. All price and schedule inputs are per security."""

    secid: str
    currency: str
    settlement: date
    maturity: date
    quantity: int
    outstanding: Decimal
    clean_price_pct: Decimal
    accrued: Decimal
    coupon_count: int
    events: tuple[BondScheduleEvent, ...]
    metadata: SourceMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.secid, str) or not re.fullmatch(
            r"[A-Z0-9][A-Z0-9_.-]{0,31}", self.secid
        ):
            raise ValueError("Invalid SECID")
        if not isinstance(self.currency, str) or not re.fullmatch(
            r"[A-Z]{3}", self.currency
        ):
            raise ValueError("Expected a three-letter currency")
        validate_calendar_date(self.settlement, "settlement")
        validate_calendar_date(self.maturity, "maturity")
        if self.settlement >= self.maturity:
            raise ValueError("Maturity must be after settlement")
        if type(self.quantity) is not int or not 1 <= self.quantity <= 10**9:
            raise ValueError("Quantity must be 1..1000000000 individual securities")
        if type(self.coupon_count) is not int or self.coupon_count < 0:
            raise ValueError("Expected a nonnegative coupon count")
        _check_amount(self.outstanding, "outstanding", positive=True)
        _check_amount(self.clean_price_pct, "clean price", positive=True)
        _check_amount(self.accrued, "accrued interest")
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("Expected source metadata")
        if not isinstance(self.events, tuple):
            raise TypeError("Expected immutable events")
        with localcontext(_calculation_context(50)):
            self._check_schedule()

    def _check_schedule(self) -> None:
        seen = set()
        principal = Decimal(0)
        coupons = 0
        for event in self.events:
            if (
                event.secid != self.secid
                or event.amount_currency != self.currency
                or event.metadata != self.metadata
            ):
                raise ValueError("Mismatched schedule identity, currency or source")
            if event.event_type is BondScheduleEventType.OFFER:
                raise ValueError("Offers require a separate exercise scenario")
            when = event.event_date
            if when is None or not self.settlement < when <= self.maturity:
                raise ValueError("Payment outside (settlement, maturity]")
            key = (event.event_type, when)
            if key in seen:
                raise ValueError("Repeated payment type and date")
            seen.add(key)
            repayment = event.event_type is BondScheduleEventType.AMORTIZATION
            _check_amount(event.amount, "payment", positive=repayment)
            if repayment:
                principal += event.amount
            else:
                coupons += 1
        if coupons != self.coupon_count:
            raise ValueError("Coupon count does not match the confirmed schedule")
        if (BondScheduleEventType.AMORTIZATION, self.maturity) not in seen:
            raise ValueError("Explicit final redemption at maturity is required")
        if principal != self.outstanding:
            raise ValueError("Principal repayments must equal outstanding principal")
