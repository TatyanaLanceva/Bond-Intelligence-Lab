"""Date-aware price observations from verified ISS archives, without I/O."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from bond_intelligence.domain.daily_market_session import DailyMarketSession

MOSCOW = timezone(timedelta(hours=3))
_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?")


def _date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return None
    return day if day.isoformat() == value else None


def _numeric(value: object) -> Decimal | None:
    if type(value) not in (int, Decimal, str):
        return None
    text = str(value)
    if len(text) > 80 or not _NUMBER.fullmatch(text):
        return None
    try:
        result = Decimal(text)
    except ArithmeticError:
        return None
    return result if result.is_finite() else None


def _text(number: Decimal | None) -> str | None:
    return str(number) if number is not None else None


def _raw(value: object) -> object:
    return str(value) if isinstance(value, Decimal) else value


def _price(value: object) -> str | None:
    number = _numeric(value)
    return _text(number) if number is not None and number > 0 else None


def _limits(low, high, trades, warnings, label):
    """Keep independent missing cells. Inverted pairs have no usable bounds."""
    if _numeric(trades) == 0:
        warnings.append(f"{label} — NUMTRADES равен нулю.")
        return None, None
    if trades is not None and (type(trades) is not int or trades < 0):
        warnings.append(f"{label} — некорректное число сделок.")
        return None, None
    lower, upper = _price(low), _price(high)
    if lower is not None and upper is not None and Decimal(lower) > Decimal(upper):
        warnings.append(f"{label} — LOW больше HIGH.")
        return None, None
    if (low is not None and lower is None) or (high is not None and upper is None):
        warnings.append(f"{label} — некорректная граница цены.")
    return lower, upper


def _session_row(session: DailyMarketSession, warnings: list[str]):
    low, high = _limits(
        session.low_price,
        session.high_price,
        0 if session.is_no_trades else session.num_trades,
        warnings,
        session.trade_date.isoformat(),
    )
    return {
        "trade_date": session.trade_date.isoformat(),
        "low": low,
        "high": high,
        "close": _price(session.close_price),
        "volume": _text(session.volume),
        "num_trades": session.num_trades,
        "price_unit": session.price_unit,
    }


def _snapshot_status(market, received, day, now):
    if received is None or not market:
        return "NO_QUOTE"
    if received > now:
        return "FUTURE"
    if received.astimezone(MOSCOW).date() != day:
        return "DIFFERENT_DATE"
    raw = market.get("TRADEDATE")
    if raw is None:
        return "UNDATED"
    trade_date = _date(raw)
    if trade_date is None:
        return "INVALID_DATE"
    return "MATCH" if trade_date == day else "DIFFERENT_DATE"


def _previous(raw, day, earlier, applicable):
    """Require the reference date and an exact history row for a match."""
    if not applicable or raw is None:
        return None, "UNCONFIRMED"
    expected = _date(raw)
    if expected is None or expected >= day:
        return None, "CONFLICT"
    if earlier is None or earlier < expected:
        return expected.isoformat(), "MISSING"
    if earlier > expected:
        return expected.isoformat(), "CONFLICT"
    return expected.isoformat(), "MATCH"


def price_observation(
    *,
    secid: str,
    boardid: str,
    day: date,
    now: datetime,
    current: dict[str, Any] | None = None,
    history: dict[str, Any] | None = None,
    sessions: tuple[DailyMarketSession, ...] = (),
) -> dict[str, Any]:
    """Project one matched instrument. The report date is not a backtest cutoff."""
    if now.utcoffset() is None or day > now.astimezone(MOSCOW).date():
        raise ValueError("expected an aware clock and a non-future report date")
    if (current is None and history is None) or (sessions and history is None):
        raise ValueError("missing observation source")
    for record in (current, history):
        if record is not None and (record["boardid"], record["secid"]) != (
            boardid,
            secid,
        ):
            raise ValueError("observation key mismatch")
    warnings: list[str] = []
    current = current or {}
    history = history or {}
    market = current.get("marketdata") or {}
    if current.get("marketdata_matched") is False:
        market = {}
    security = current.get("securities") or {}
    received = datetime.fromisoformat(current["retrieved_at"]) if current else None
    status = _snapshot_status(market, received, day, now)
    trade_session = market.get("TRADINGSESSION")
    low, high = _limits(
        market.get("LOW"),
        market.get("HIGH"),
        market.get("NUMTRADES"),
        warnings,
        "Снимок",
    )
    by_date = {}
    if history:
        collected = datetime.fromisoformat(history["retrieved_at"])
        if collected > now:
            raise ValueError("history retrieval time is in the future")
        for item in sessions:
            if (
                (item.boardid, item.secid) != (boardid, secid)
                or item.trade_date in by_date
                or item.trade_date > collected.astimezone(MOSCOW).date()
            ):
                raise ValueError("inconsistent history date or key")
            by_date[item.trade_date] = item

    # Select a row first, even when its LOW is null. Never walk back for a price.
    dates = sorted((d for d in by_date if d <= day), reverse=True)[:14]
    recent = {d: _session_row(by_date[d], warnings) for d in dates}
    earlier = next((d for d in dates if d < day), None)
    prior = recent.get(earlier, {})
    earlier_low, earlier_high = prior.get("low"), prior.get("high")
    prev_date, prev_status = _previous(
        security.get("PREVDATE"), day, earlier, status in ("MATCH", "UNDATED")
    )
    if prev_status == "CONFLICT":
        warnings.append("PREVDATE противоречит дате отчёта или истории.")
    day_low, day_high, source = None, None, None
    if day in recent:
        day_low, day_high = recent[day]["low"], recent[day]["high"]
        source = "history"
    elif status == "MATCH":
        if type(trade_session) in (str, int) and re.fullmatch(
            r"[0-9]+", str(trade_session)
        ):
            day_low, day_high, source = low, high, "marketdata"
        else:
            warnings.append("Режим TRADINGSESSION не указан или некорректен.")
    if current.get("board_status") == "PARTIAL":
        warnings.append("Неполный ответ по торговой доске.")
    age = (
        int((now - received).total_seconds()) if received and received <= now else None
    )
    return {
        "secid": secid,
        "boardid": boardid,
        "retrieved_at": current.get("retrieved_at"),
        "snapshot_age_seconds": age,
        "snapshot_status": status,
        "trade_date": _raw(market.get("TRADEDATE")),
        "trading_session": _raw(trade_session),
        "trade_time": _raw(market.get("TIME")),
        "update_time": _raw(market.get("UPDATETIME")),
        "system_time": _raw(market.get("SYSTIME")),
        "last": _price(market.get("LAST")),
        "bid": _price(market.get("BID")),
        "offer": _price(market.get("OFFER")),
        "yield_pct": _text(_numeric(market.get("YIELD"))),
        "accrued_interest": _text(_numeric(security.get("ACCRUEDINT"))),
        "volume": _text(_numeric(market.get("VOLTODAY"))),
        "snapshot_low": low,
        "snapshot_high": high,
        "day_source": source,
        "day_low": day_low,
        "day_high": day_high,
        "price_unit": recent[dates[0]]["price_unit"] if dates else "UNKNOWN",
        "recent_sessions": list(recent.values()),
        "previous_date": prev_date,
        "previous_low": earlier_low if prev_status == "MATCH" else None,
        "previous_high": earlier_high if prev_status == "MATCH" else None,
        "previous_status": prev_status,
        "earlier_date": earlier.isoformat() if earlier else None,
        "earlier_low": earlier_low,
        "earlier_high": earlier_high,
        "history_retrieved_at": history.get("retrieved_at"),
        "quote_bronze_id": current.get("bronze_snapshot_id"),
        "history_bronze_id": history.get("bronze_snapshot_id"),
        "history_silver_id": history.get("silver_snapshot_id"),
        "quote_transport": current.get("transport", "unknown"),
        "history_transport": history.get("transport", "unknown"),
        "freshness": "UNKNOWN",
        "executable_price": False,
        "warnings": warnings,
    }
