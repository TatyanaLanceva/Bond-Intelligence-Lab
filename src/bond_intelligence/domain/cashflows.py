"""Cash flow model for fixed-income and equity analytics.

Immutable dataclass representing a single dated cash flow.
Independent from databases, file storage, and external APIs (ADR-001).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class CashFlow:
    """Immutable dated cash flow.

    Parameters
    ----------
    date : datetime.date
        Date of the cash flow.
    amount : Decimal
        Cash flow amount. Positive means inflow, negative means outflow,
        zero is allowed.

    Raises
    ------
    TypeError
        If ``date`` is not a ``datetime.date`` or ``amount`` is not a
        ``Decimal``.
    ValueError
        If ``amount`` is NaN or Infinity.
    """

    date: date
    amount: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.date, date) or isinstance(self.date, datetime):
            raise TypeError(
                f"date must be datetime.date, got {type(self.date).__name__}"
            )
        if not isinstance(self.amount, Decimal):
            raise TypeError(f"amount must be Decimal, got {type(self.amount).__name__}")
        if not self.amount.is_finite():
            raise ValueError("amount must be finite (no NaN or Infinity)")

    def __repr__(self) -> str:
        return f"CashFlow(date={self.date.isoformat()}, amount={self.amount})"
