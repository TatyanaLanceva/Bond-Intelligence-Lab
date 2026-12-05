"""Financial mathematics functions for bond intelligence.

Pure Python implementation using ``decimal.Decimal`` for exact monetary arithmetic.
Independent from databases, file storage, and external APIs (ADR-001).

Conventions
-----------
- All rates are expressed as decimals (e.g., 15% = Decimal("0.15")).
- Periodic functions (discount_factor, present_value, future_value, npv)
  use a number of periods and a corresponding periodic rate.
- In NPV, the first payment is at the end of the first period.
- Dated functions (xnpv, xirr) use Actual/365 Fixed day count.
- Base date for dated functions is the earliest cash flow date.
- Intermediate results are not rounded to cents.
- A local :class:`decimal.Context` is used for all calculations;
  the global context is not modified.
"""

from __future__ import annotations

from datetime import date
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)

from .cashflows import CashFlow

__all__ = [
    "discount_factor",
    "present_value",
    "future_value",
    "npv",
    "xnpv",
    "xirr",
]


def _calculation_context(precision: int = 28) -> Context:
    """Return a fresh context independent of the caller and DefaultContext."""
    return Context(
        prec=precision,
        rounding=ROUND_HALF_EVEN,
        Emin=-999999,
        Emax=999999,
        capitals=1,
        clamp=0,
        flags=[],
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )


def _to_decimal(value, name: str) -> Decimal:
    """Convert *value* to Decimal, rejecting bool, float and non-finite values."""
    if isinstance(value, bool):
        raise TypeError(f"{name} must not be bool")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, (int, str)):
        try:
            with localcontext(_calculation_context()):
                dec = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"{name} must be a valid decimal, got {value!r}") from exc
    elif isinstance(value, float):
        raise TypeError(
            f"{name} must be Decimal, int, or str; float is not allowed (got {value!r})"
        )
    else:
        raise TypeError(
            f"{name} must be Decimal, int, or str, got {type(value).__name__}"
        )

    if not dec.is_finite():
        raise ValueError(f"{name} must be finite (no NaN or Infinity)")
    return dec


def _check_rate(rate: Decimal, name: str = "rate") -> None:
    """Validate that *rate* is strictly greater than -1."""
    if rate <= Decimal("-1"):
        raise ValueError(f"{name} must be strictly greater than -1")


def _check_periods(periods, name: str = "periods") -> int:
    """Validate *periods* is a non-negative integer."""
    if isinstance(periods, bool) or not isinstance(periods, int):
        raise TypeError(f"{name} must be a non-negative integer")
    if periods < 0:
        raise ValueError(f"{name} must be non-negative")
    return periods


# ── Discount factor ────────────────────────────────────────────────────────


def discount_factor(rate: Decimal, periods: int) -> Decimal:
    """Return the discount factor for *periods* at periodic *rate*.

    Formula::

        DF = 1 / (1 + rate) ** periods

    Parameters
    ----------
    rate : Decimal
        Periodic discount rate as a decimal (e.g., Decimal("0.10") for 10%).
    periods : int
        Number of periods (non-negative integer).

    Returns
    -------
    Decimal
        Discount factor.

    Raises
    ------
    TypeError
        If ``rate`` is a float or ``periods`` is not an int.
    ValueError
        If ``rate`` <= -1, ``periods`` < 0, or results are non-finite.

    Examples
    --------
    >>> from decimal import Decimal
    >>> discount_factor(Decimal("0.10"), 2)
    Decimal('0.8264462809917355371900826445')
    """
    rate = _to_decimal(rate, "rate")
    periods = _check_periods(periods, "periods")
    _check_rate(rate, "rate")

    with localcontext(_calculation_context()):
        factor = (Decimal("1") + rate) ** periods
        if factor == Decimal("0"):
            raise ValueError("discount factor is undefined (division by zero)")
        df = Decimal("1") / factor
        if not df.is_finite():
            raise ValueError("discount factor is non-finite")
        return +df


# ── Present value ──────────────────────────────────────────────────────────


def present_value(amount: Decimal, rate: Decimal, periods: int) -> Decimal:
    """Return the present value of a single future amount.

    Formula::

        PV = amount / (1 + rate) ** periods

    Parameters
    ----------
    amount : Decimal
        Future cash amount.
    rate : Decimal
        Periodic discount rate as a decimal.
    periods : int
        Number of periods (non-negative integer).

    Returns
    -------
    Decimal
        Present value.

    Raises
    ------
    TypeError
        If ``amount`` or ``rate`` is a float, or ``periods`` is not an int.
    ValueError
        If ``rate`` <= -1, ``periods`` < 0, or results are non-finite.

    Examples
    --------
    >>> from decimal import Decimal
    >>> present_value(Decimal("1210"), Decimal("0.10"), 2)
    Decimal('1000.0000000000000000000000000000')
    """
    amount = _to_decimal(amount, "amount")
    rate = _to_decimal(rate, "rate")
    periods = _check_periods(periods, "periods")
    _check_rate(rate, "rate")

    df = discount_factor(rate, periods)
    with localcontext(_calculation_context()):
        pv = amount * df
        if not pv.is_finite():
            raise ValueError("present value is non-finite")
        return +pv


# ── Future value ───────────────────────────────────────────────────────────


def future_value(amount: Decimal, rate: Decimal, periods: int) -> Decimal:
    """Return the future value of a single present amount.

    Formula::

        FV = amount * (1 + rate) ** periods

    Parameters
    ----------
    amount : Decimal
        Present cash amount.
    rate : Decimal
        Periodic rate as a decimal.
    periods : int
        Number of periods (non-negative integer).

    Returns
    -------
    Decimal
        Future value.

    Raises
    ------
    TypeError
        If ``amount`` or ``rate`` is a float, or ``periods`` is not an int.
    ValueError
        If ``rate`` <= -1, ``periods`` < 0, or results are non-finite.

    Examples
    --------
    >>> from decimal import Decimal
    >>> future_value(Decimal("1000"), Decimal("0.10"), 2)
    Decimal('1210.0000000000000000000000000000')
    """
    amount = _to_decimal(amount, "amount")
    rate = _to_decimal(rate, "rate")
    periods = _check_periods(periods, "periods")
    _check_rate(rate, "rate")

    with localcontext(_calculation_context()):
        factor = (Decimal("1") + rate) ** periods
        fv = amount * factor
        if not fv.is_finite():
            raise ValueError("future value is non-finite")
        return +fv


# ── Net present value (periodic) ───────────────────────────────────────────


def npv(rate: Decimal, amounts: list[Decimal]) -> Decimal:
    """Return the net present value of a series of periodic cash flows.

    The first payment is assumed to occur at the end of the first period
    (period index 1).  Amounts may be positive (inflow) or negative
    (outflow).

    Formula::

        NPV = sum_{i=1}^{n} amount_i / (1 + rate) ** i

    Parameters
    ----------
    rate : Decimal
        Periodic discount rate as a decimal.
    amounts : list[Decimal]
        Cash flows per period, starting at period 1.

    Returns
    -------
    Decimal
        Net present value.

    Raises
    ------
    TypeError
        If ``rate`` is a float, or any element of ``amounts`` is not a
        Decimal.
    ValueError
        If ``rate`` <= -1, ``amounts`` is empty, or results are non-finite.

    Examples
    --------
    >>> from decimal import Decimal
    >>> npv(Decimal("0.10"), [Decimal("110"), Decimal("121")])
    Decimal('200.0000000000000000000000000000')
    """
    rate = _to_decimal(rate, "rate")
    _check_rate(rate, "rate")

    if not isinstance(amounts, list) or len(amounts) == 0:
        raise ValueError("amounts must be a non-empty list")

    with localcontext(_calculation_context()):
        total = Decimal("0")
        for i, amount in enumerate(amounts, start=1):
            amount_dec = _to_decimal(amount, f"amounts[{i - 1}]")
            df = discount_factor(rate, i)
            total += amount_dec * df
        if not total.is_finite():
            raise ValueError("NPV is non-finite")
        return +total


# ── Extended net present value (dated, Actual/365 Fixed) ───────────────────


def xnpv(rate: Decimal, cashflows: list[CashFlow]) -> Decimal:
    """Return the net present value of dated cash flows (Actual/365 Fixed).

    The base date is the earliest cash flow date.  Each cash flow is
    discounted using its actual day difference from the base date divided
    by 365.

    Formula::

        XNPV = sum_i amount_i / (1 + rate) ** (days_i / 365)

    where ``days_i`` is the number of days from the base date to the date
    of cash flow *i*.

    Parameters
    ----------
    rate : Decimal
        Annual discount rate as a decimal (Actual/365 Fixed).
    cashflows : list[CashFlow]
        Dated cash flows.  Must be non-empty.

    Returns
    -------
    Decimal
        Extended net present value.

    Raises
    ------
    TypeError
        If ``rate`` is a float, or any element is not a :class:`CashFlow`.
    ValueError
        If ``rate`` <= -1, ``cashflows`` is empty, or results are non-finite.
    """
    rate = _to_decimal(rate, "rate")
    _check_rate(rate, "rate")

    if not isinstance(cashflows, list) or len(cashflows) == 0:
        raise ValueError("cashflows must be a non-empty list")

    for i, cf in enumerate(cashflows):
        if not isinstance(cf, CashFlow):
            raise TypeError(f"cashflows[{i}] must be CashFlow, got {type(cf).__name__}")

    base_date = min(cf.date for cf in cashflows)

    with localcontext(_calculation_context()):
        total = Decimal("0")
        for cf in cashflows:
            days = (cf.date - base_date).days
            t = Decimal(days) / Decimal("365")
            df = (Decimal("1") + rate) ** t
            if df == Decimal("0"):
                raise ValueError("discount factor is undefined (division by zero)")
            total += cf.amount / df
        if not total.is_finite():
            raise ValueError("XNPV is non-finite")
        return +total


def _combine_same_date_flows(cashflows: list[CashFlow]) -> list[tuple[date, Decimal]]:
    """Combine amounts for cash flows on the same date, sorted by date."""
    combined: dict[date, Decimal] = {}
    for cf in cashflows:
        combined[cf.date] = combined.get(cf.date, Decimal("0")) + cf.amount
    return sorted(combined.items())


def _check_unambiguous_investment(
    combined: list[tuple[date, Decimal]],
) -> None:
    """Reject cash flow sequences that are not an unambiguous investment.

    An unambiguous investment scenario requires:
    - Negative net flow on the first date (initial investment).
    - All subsequent net flows are non-negative.
    - At least one strictly positive inflow on a later date.

    Parameters
    ----------
    combined : list[tuple[date, Decimal]]
        Date-amount pairs sorted by date.

    Raises
    ------
    ValueError
        If the sequence is ambiguous or invalid.
    """
    if len(combined) < 2:
        raise ValueError("at least two distinct dates are required")

    first_date, first_amount = combined[0]
    if first_amount >= Decimal("0"):
        raise ValueError("first cash flow must be negative (initial investment outlay)")

    has_positive_later = False
    for _d, amount in combined[1:]:
        if amount < Decimal("0"):
            raise ValueError(
                "subsequent cash flows must be non-negative "
                "(unambiguous investment scenario only)"
            )
        if amount > Decimal("0"):
            has_positive_later = True

    if not has_positive_later:
        raise ValueError("at least one positive cash flow on a later date is required")


def xirr(
    cashflows: list[CashFlow],
    tolerance: Decimal = Decimal("1e-12"),
    max_iterations: int = 100,
) -> Decimal:
    """Return the extended internal rate of return (Actual/365 Fixed).

    Solves for the rate *r* such that :func:`xnpv` equals zero, using the
    bisection method with controlled interval expansion.

    Parameters
    ----------
    cashflows : list[CashFlow]
        Dated cash flows forming an unambiguous investment scenario.
    tolerance : Decimal
        Absolute tolerance for both the rate bracket width and the
        dimensionless normalized XNPV residual (default 1e-12).
        An exact zero at a trial rate also terminates the search.
    max_iterations : int
        Maximum number of bisection iterations (default 100).

    Returns
    -------
    Decimal
        Annual IRR as a decimal (strictly greater than -1).

    Raises
    ------
    TypeError
        If any element is not a :class:`CashFlow`.
    ValueError
        If the sequence is not an unambiguous investment, no rate > -1
        produces a sign change, or convergence is not achieved within
        ``max_iterations`` iterations. Search is bounded by the rates
        -1 + 1e-24 and 1e12; a root outside these bounds is unsupported.
        XIRR arithmetic uses 50 significant digits.
    """
    if not isinstance(cashflows, list) or len(cashflows) == 0:
        raise ValueError("cashflows must be a non-empty list")

    for i, cf in enumerate(cashflows):
        if not isinstance(cf, CashFlow):
            raise TypeError(f"cashflows[{i}] must be CashFlow, got {type(cf).__name__}")

    with localcontext(_calculation_context(50)):
        combined = _combine_same_date_flows(cashflows)
        _check_unambiguous_investment(combined)

        tolerance = _to_decimal(tolerance, "tolerance")
        if tolerance <= Decimal("0"):
            raise ValueError("tolerance must be positive")
        max_iterations = _check_periods(max_iterations, "max_iterations")
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")

        scale = max(abs(amount) for _, amount in combined)
        if scale <= Decimal("0"):
            raise ValueError("cash flow normalization requires a positive scale")
        base_date = combined[0][0]
        normalized = [
            (Decimal((d - base_date).days) / Decimal("365"), amount / scale)
            for d, amount in combined
            if amount != Decimal("0")
        ]
        zero = Decimal("0")
        one = Decimal("1")
        two = Decimal("2")
        ten = Decimal("10")

        def _xnpv_at(rate: Decimal) -> Decimal:
            # This residual is dimensionless. Public xnpv stays monetary.
            return sum(
                (amount / (one + rate) ** t for t, amount in normalized),
                zero,
            )

        # For the supported flow pattern, XNPV is strictly decreasing.
        # Start at zero, expand only in the direction of the root.
        f_zero = _xnpv_at(zero)
        if f_zero == zero:
            return zero

        if f_zero > zero:
            lo = zero
            hi = one
            while True:
                f_hi = _xnpv_at(hi)
                if f_hi == zero:
                    return hi
                if f_hi < zero:
                    break
                if hi >= Decimal("1e12"):
                    raise ValueError("XIRR root exceeds the upper search bound")
                hi *= ten
        else:
            hi = zero
            distance = Decimal("0.1")
            while True:
                lo = -one + distance
                f_lo = _xnpv_at(lo)
                if f_lo == zero:
                    return lo
                if f_lo > zero:
                    break
                if distance <= Decimal("1e-24"):
                    raise ValueError("XIRR root is below the lower search bound")
                distance /= ten

        # The interval brackets a unique root: f(lo) > 0 > f(hi).
        for _iteration in range(max_iterations):
            mid = (lo + hi) / two
            f_mid = _xnpv_at(mid)
            if f_mid == zero:
                return mid
            if hi - lo <= tolerance and abs(f_mid) <= tolerance:
                return mid
            if mid == lo or mid == hi:
                raise ValueError("XIRR precision exhausted before convergence")
            if f_mid > zero:
                lo = mid
            else:
                hi = mid

        raise ValueError(f"XIRR did not converge within {max_iterations} iterations")
