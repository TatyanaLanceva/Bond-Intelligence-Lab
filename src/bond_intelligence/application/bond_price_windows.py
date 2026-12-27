"""Descriptive price levels for one verified series. Never predict execution."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from statistics import median

WINDOWS = (3, 5, 10, 20)


def _decimal(value):
    """Bound arithmetic on untrusted provider fields, including exponents."""
    if value is None:
        return None
    d = Decimal(value)
    if not d.is_finite() or len(d.as_tuple().digits) > 80 or abs(d.adjusted()) > 40:
        return None
    return d


def _mean(values, size):
    if len(values) != size or None in values:
        return None
    return str((sum(values) / size).quantize(Decimal("0.000001")))


def price_windows(
    history: list[dict],
    *,
    last: str | None,
    target: str | None,
) -> list[dict]:
    """Take prior rows newest first, before considering nulls or trade counts."""
    if not history:
        return []
    with localcontext(Context(prec=180, rounding=ROUND_HALF_EVEN)):
        return [
            _window(history[:n], n, _decimal(last), _decimal(target)) for n in WINDOWS
        ]


def _window(rows, size, last, target):
    lows = [_decimal(r["low"]) for r in rows]
    volumes = [_decimal(r["volume"]) for r in rows]
    counts = [_decimal(r["num_trades"]) for r in rows]
    volume_units = {r["volume_unit"] for r in rows}
    price_units = {r["price_unit"] for r in rows}
    currencies = {r["settlement_currency"] for r in rows}
    comparable = len(price_units) == len(currencies) == 1
    volume_known = len(volume_units) == 1 and not volume_units & {None, "UNKNOWN"}
    result = {
        "size": size,
        "observations": len(rows),
        "start_date": rows[-1]["trade_date"],
        "end_date": rows[0]["trade_date"],
        "valid_lows": sum(x is not None for x in lows),
        "unknown_counts": counts.count(None),
        "positive_days": sum(x is not None and x > 0 for x in counts),
        "zero_days": counts.count(0),
        "mean_trades": _mean(counts, size),
        "mean_volume": _mean(volumes, size) if volume_known else None,
        "volume_unit": rows[0]["volume_unit"] if volume_known else None,
        "low": None,
        "low_date": None,
        "mean_low": None,
        "median_low": None,
        "last_minus_low": None,
        "target_hits": None,
    }
    # Keep incomplete windows visible. Never compress away a non-trading day.
    if not comparable or result["valid_lows"] != size:
        return result
    low = min(lows)
    result.update(
        low=str(low),
        low_date=rows[lows.index(low)]["trade_date"],
        mean_low=_mean(lows, size),
        median_low=str(median(lows)),
        last_minus_low=str(last - low) if last is not None else None,
        target_hits=sum(x <= target for x in lows) if target is not None else None,
    )
    return result
