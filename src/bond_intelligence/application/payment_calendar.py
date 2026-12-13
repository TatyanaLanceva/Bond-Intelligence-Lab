"""Project scheduled gross payments for constant positions."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from bond_intelligence.domain.bond_schedule import (
    BondScheduleEvent,
    BondScheduleEventType,
)
from bond_intelligence.domain.validators import validate_calendar_date


@dataclass(frozen=True, slots=True)
class Payment:
    event: BondScheduleEvent
    units: int
    gross: Decimal | None


def payment_calendar(
    events: Iterable[BondScheduleEvent],
    positions: Mapping[str, int],
    start: date,
    end: date,
) -> tuple[Payment, ...]:
    """Include both boundaries. Reject competing records for one payment."""
    validate_calendar_date(start, "start")
    validate_calendar_date(end, "end")
    if end < start:
        raise ValueError("end precedes start")
    for key, units in positions.items():
        if not isinstance(key, str) or not key or key.strip() != key:
            raise ValueError("invalid SECID")
        if type(units) is not int or units <= 0:
            raise ValueError("units must be positive integers")
    rows: dict[tuple[date, str, BondScheduleEventType], Payment] = {}
    for event in events:
        if (
            event.event_type == BondScheduleEventType.OFFER
            or event.secid not in positions
        ):
            continue
        day = event.event_date
        if day is None or not start <= day <= end:
            continue
        key = (day, event.secid, event.event_type)
        if key in rows:
            if rows[key].event != event:
                raise ValueError(f"conflicting payment for {key}")
            continue
        units = positions[event.secid]
        gross = None
        if event.amount is not None:
            amount = Decimal(str(event.amount))
            with localcontext() as ctx:
                ctx.prec = max(
                    ctx.prec, len(amount.as_tuple().digits) + len(str(units))
                )
                gross = amount * units
        rows[key] = Payment(event, units, gross)
    return tuple(rows[key] for key in sorted(rows))
