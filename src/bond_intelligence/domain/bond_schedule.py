"""Immutable bond coupon, amortization and offer events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from .source_metadata import SourceMetadata
from .validators import (
    _to_decimal_finite,
    validate_calendar_date,
    validate_currency,
    validate_nonempty_string,
    validate_nonnegative_decimal,
)


class BondScheduleEventType(StrEnum):
    """Kinds of events commonly exposed by an ISS bondization response."""

    COUPON = "COUPON"
    AMORTIZATION = "AMORTIZATION"
    OFFER = "OFFER"


@dataclass(frozen=True, slots=True)
class BondScheduleEvent:
    """One dated or date-unknown bond schedule event.

    Offer dates may be unknown when a source uses a sentinel such as
    ``0000-00-00``. Coupon and amortization dates are required because those
    events cannot be ordered or reconciled without a payment date.
    """

    secid: str
    event_type: BondScheduleEventType
    event_date: date | None
    amount: Decimal | None
    percent: Decimal | None
    amount_currency: str | None
    metadata: SourceMetadata

    def __post_init__(self) -> None:
        validate_nonempty_string(self.secid, "secid")
        if not isinstance(self.event_type, BondScheduleEventType):
            raise TypeError("event_type must be BondScheduleEventType")
        if self.event_date is not None:
            validate_calendar_date(self.event_date, "event_date")
        if self.event_type is not BondScheduleEventType.OFFER:
            if self.event_date is None:
                raise ValueError("coupon and amortization events require event_date")
        if self.amount is not None:
            validate_nonnegative_decimal(self.amount, "amount")
        if self.percent is not None:
            _to_decimal_finite(self.percent, "percent")
        validate_currency(self.amount_currency)
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")

    @property
    def logical_key(self) -> tuple[object, ...]:
        """Identity used for exact duplicate suppression and conflict checks."""

        return (
            self.metadata.source_id,
            self.secid,
            self.event_type,
            self.event_date,
            self.amount,
            self.percent,
            self.amount_currency,
        )

    @property
    def date_is_known(self) -> bool:
        return self.event_date is not None
