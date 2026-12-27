"""Create a complete watchlist package from five declared finished sessions."""

import csv
import json
import re
from collections import Counter
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import StringIO

from bond_intelligence.domain.daily_market_session import DailyMarketSession
from bond_intelligence.domain.validators import (
    validate_aware_datetime,
    validate_calendar_date,
)
from bond_intelligence.infrastructure.market_data.iss_gold import build_gold_activity
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset

FORMAT = "bond-market-export-v1"
MAX_WATCH = 50
_MOSCOW = timezone(timedelta(hours=3))
_COLUMNS = (
    "secid",
    "boardid",
    "trade_date",
    "source_id",
    "retrieved_at_utc",
    "snapshot_id",
    "delay_seconds",
    "trading_status",
    "price_unit",
    "settlement_currency",
    "close_price",
    "weighted_avg_price",
    "low_price",
    "high_price",
    "nominal",
    "accrued_interest",
    "volume",
    "volume_unit",
    "turnover",
    "num_trades",
)


def _identifier(value: str, pattern: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
        raise ValueError("Invalid identifier in export")
    return value


def _number(value: Decimal | None) -> str:
    if value is None:
        return ""
    if not -20 <= value.as_tuple().exponent <= 20 or len(value.as_tuple().digits) > 40:
        raise ValueError("Number outside the supported CSV representation")
    return format(value, "f")


def _row(session: DailyMarketSession, snapshot_id: str) -> tuple:
    metadata = session.metadata
    return (
        _identifier(session.secid, r"[A-Z0-9][A-Z0-9_.-]{0,31}"),
        _identifier(session.boardid, r"[A-Z0-9]{1,16}"),
        session.trade_date.isoformat(),
        _identifier(metadata.source_id, r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"),
        metadata.retrieved_at.astimezone(UTC).isoformat(),
        snapshot_id,
        metadata.delay_seconds,
        session.trading_status.value,
        session.price_unit.value,
        _identifier(session.settlement_currency, r"[A-Z]{3}"),
        _number(session.close_price),
        _number(session.weighted_avg_price),
        _number(session.low_price),
        _number(session.high_price),
        _number(session.nominal),
        _number(session.accrued_interest),
        _number(session.volume),
        session.volume_unit.value if session.volume_unit is not None else None,
        _number(session.turnover),
        session.num_trades,
    )


def _csv(entries: list[tuple[str, DailyMarketSession]]) -> bytes:
    stream = StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(_COLUMNS)
    writer.writerows(_row(row, snapshot_id) for snapshot_id, row in entries)
    return stream.getvalue().encode("utf-8")


def _observations(
    datasets: dict[str, SilverDataset],
    dates: tuple[date, ...],
    generated_at: datetime,
    synthetic: bool,
) -> list[tuple[str, DailyMarketSession]]:
    underlying = set()
    observations = []
    for snapshot_id, dataset in datasets.items():
        if not isinstance(snapshot_id, str) or not re.fullmatch(
            r"[a-f0-9]{64}", snapshot_id
        ):
            raise ValueError("Invalid Silver ID")
        activity = build_gold_activity(dataset)
        if len(activity.summaries) != 1:
            raise ValueError("Use one Silver snapshot per SECID and BOARDID")
        series = activity.summaries[0]
        key = series.secid, series.boardid
        if key in underlying:
            raise ValueError("Conflicting Silver snapshots for one listing")
        underlying.add(key)
        metadata = dataset.metadata
        if (metadata.source_id == "synthetic") != synthetic:
            raise ValueError("Synthetic and real datasets cannot be mixed")
        if (
            metadata.retrieved_at > generated_at
            or metadata.retrieved_at.astimezone(_MOSCOW).date() < dates[-1]
        ):
            raise ValueError(
                "Snapshot retrieval date is incompatible with export dates"
            )
        selected = {
            row.trade_date: row for row in dataset.sessions if row.trade_date in dates
        }
        if tuple(sorted(selected)) != dates:
            raise ValueError("Missing watchlist row in one of the requested sessions")
        observations.extend((snapshot_id, selected[day]) for day in dates)
    return sorted(
        observations,
        key=lambda entry: (entry[1].trade_date, entry[1].secid, entry[1].boardid),
    )


def build_market_bundle(
    snapshots: dict[str, SilverDataset],
    *,
    session_dates: tuple[date, ...],
    generated_at: datetime,
    synthetic: bool,
) -> dict[str, bytes]:
    """Publish only a full date/listing grid. Preserve unavailable observations."""
    validate_aware_datetime(generated_at, "generated_at")
    if type(synthetic) is not bool:
        raise TypeError("Expected a synthetic marker")
    if not 1 <= len(snapshots) <= MAX_WATCH:
        raise ValueError("Expected 1..50 Silver datasets")
    if type(session_dates) is not tuple or len(session_dates) != 5:
        raise ValueError("Expected five session dates")
    for day in session_dates:
        validate_calendar_date(day, "session_date")
    if tuple(sorted(set(session_dates))) != session_dates:
        raise ValueError("Session dates must be distinct and increasing")
    if session_dates[-1] > generated_at.astimezone(_MOSCOW).date():
        raise ValueError("A declared session date is in the future")

    history = _observations(snapshots, session_dates, generated_at, synthetic)
    latest = [
        (snapshot, row)
        for snapshot, row in history
        if row.trade_date == session_dates[-1]
    ]
    payloads = {"latest.csv": _csv(latest), "history.csv": _csv(history)}
    manifest = {
        "format_version": FORMAT,
        "status": "complete",
        "scope": "provided_watchlist_and_declared_sessions",
        "synthetic": synthetic,
        "generated_at": generated_at.astimezone(UTC).isoformat(),
        "session_date": session_dates[-1].isoformat(),
        "session_dates": [day.isoformat() for day in session_dates],
        "latest_status_counts": dict(
            sorted(Counter(row.trading_status for _, row in latest).items())
        ),
        "latest_missing_close": sum(row.close_price is None for _, row in latest),
        "files": {
            name: {
                "sha256": sha256(raw).hexdigest(),
                "bytes": len(raw),
                "rows": len(latest) if name == "latest.csv" else len(history),
            }
            for name, raw in payloads.items()
        },
    }
    payloads["manifest.json"] = (
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    return payloads
