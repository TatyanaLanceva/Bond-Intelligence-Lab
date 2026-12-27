"""Verify collector outputs and build an offline, single-instrument report."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from os import PathLike
from pathlib import Path
from typing import Any

from bond_intelligence.domain.daily_market_session import TradingStatus
from bond_intelligence.infrastructure.market_data.iss_bronze import load_snapshot
from bond_intelligence.infrastructure.market_data.iss_gold_observations import (
    build_gold_observations,
)
from bond_intelligence.infrastructure.market_data.iss_mapper import MappingContext
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_silver import (
    SilverDataset,
    map_bronze_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    load_silver_dataset,
)
from bond_intelligence.infrastructure.market_data.moex_iss_audit import (
    ArchiveAnalysisError,
    audit_source,
    validate_history,
    validate_quote,
)
from bond_intelligence.infrastructure.market_data.moex_iss_quote import (
    parse_moex_iss_current_quote,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
)

_CURRENT_FIELDS = (
    "SECID",
    "BOARDID",
    "LAST",
    "BID",
    "OFFER",
    "YIELD",
    "YIELDATPREVWAPRICE",
)
_REFERENCE_FIELDS = (
    "FACEVALUE",
    "FACEUNIT",
    "ACCRUEDINT",
    "COUPONVALUE",
    "NEXTCOUPON",
    "MATDATE",
)


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ArchiveAnalysisError("Duplicate summary field")
    return value


def _summary(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArchiveAnalysisError(f"Cannot read summary: {path}") from exc
    if not isinstance(value, dict) or set(value) != {"results"}:
        raise ArchiveAnalysisError(f"Invalid summary structure: {path}")
    results = value["results"]
    if not isinstance(results, list) or len(results) != 1:
        raise ArchiveAnalysisError(f"Summary must contain exactly one result: {path}")
    result = results[0]
    if not isinstance(result, dict) or result.get("error") is not None:
        raise ArchiveAnalysisError("Invalid or failed collection result")
    return result


def _required_text(result: Mapping[str, Any], name: str) -> str:
    value = result.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ArchiveAnalysisError(f"Summary field {name!r} is missing or invalid")
    return value


def _check_count(summary: Mapping[str, Any], field: str, actual: int | None) -> None:
    if (
        field not in summary
        or type(summary[field]) is not type(actual)
        or summary[field] != actual
    ):
        raise ArchiveAnalysisError(f"Summary {field} does not match archive")


def _number(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def _fields(row: Mapping[str, object], fields: tuple[str, ...]) -> dict[str, object]:
    result = {}
    for name in fields:
        value = row.get(name)
        result[name] = str(value) if isinstance(value, Decimal) else value
    return result


def verify_current_record(
    summary: dict[str, Any],
    bronze_root: Path,
    profile: MoexIssSourceProfile,
    *,
    include_market_context: bool = False,
) -> dict[str, Any]:
    """Verify one collector record before projecting its board-matched fields."""
    if summary.get("error") is not None or profile.market != "bonds":
        raise ArchiveAnalysisError("Expected a successful bond quote")
    secid = _required_text(summary, "secid")
    boardid = _required_text(summary, "boardid")
    bronze_id = _required_text(summary, "bronze_snapshot_id")
    snapshot = load_quote_snapshot(bronze_root, bronze_id)
    source, _ = audit_source(
        snapshot.metadata,
        summary,
        dataset_id=f"current:{secid}:{boardid}",
        endpoint=profile.current_endpoint(secid, board=boardid),
    )
    quote = parse_moex_iss_current_quote(snapshot.payload)
    rows = validate_quote(quote, secid=secid, boardid=boardid)
    _check_count(summary, "response_bytes", len(quote.raw))
    result: dict[str, Any] = {
        "secid": secid,
        "boardid": boardid,
        **source,
        "bronze_snapshot_id": bronze_id,
        "response_bytes": len(quote.raw),
    }
    for name in ("securities", "marketdata", "marketdata_yields"):
        table = getattr(quote, name)
        count = len(table.rows) if table is not None else None
        _check_count(summary, f"{name}_rows", count)
        result[f"{name}_rows"] = count
        fields = _CURRENT_FIELDS
        if name == "securities":
            fields += _REFERENCE_FIELDS
            if include_market_context:
                fields += ("PREVDATE", "CURRENCYID")
        if include_market_context and name == "marketdata":
            fields += (
                "LOW",
                "HIGH",
                "NUMTRADES",
                "VOLTODAY",
                "VALTODAY",
                "TRADEDATE",
                "TRADINGSESSION",
                "TIME",
                "UPDATETIME",
                "SYSTIME",
            )
        result[f"{name}_matched"] = name in rows
        result[name] = _fields(rows.get(name, {}), fields)
    return result


def _legacy_context(silver: SilverDataset) -> MappingContext:
    """Reuse the stored unit labels, without claiming to verify their meaning."""
    if not silver.sessions:
        return MappingContext(metadata=silver.metadata)
    sample = silver.sessions[0]
    return MappingContext(
        metadata=silver.metadata,
        price_unit=sample.price_unit,
        volume_unit=sample.volume_unit,
        settlement_currency=sample.settlement_currency,
        trade_count_semantics_confirmed=any(
            item.trading_status is not TradingStatus.UNKNOWN for item in silver.sessions
        ),
    )


def _observations(silver: SilverDataset) -> dict[str, Any]:
    groups = build_gold_observations(silver)
    if not groups:
        return {
            "session_count": 0,
            "first_trade_date": None,
            "last_trade_date": None,
            "nonzero_close_price": 0,
            "nonzero_volume": 0,
            "missing_close_price": 0,
            "missing_volume": 0,
            "latest_session": None,
        }
    # validate_history has already checked every row against the single request.
    (item,) = groups
    activity = item.activity
    latest = item.latest
    return {
        "session_count": activity.session_count,
        "first_trade_date": activity.first_trade_date.isoformat(),
        "last_trade_date": latest.trade_date.isoformat(),
        "nonzero_close_price": item.nonzero_close_price,
        "nonzero_volume": item.nonzero_volume,
        "missing_close_price": activity.session_count
        - activity.close_price_observation_count,
        "missing_volume": activity.session_count - activity.volume_observation_count,
        "latest_session": {
            "trade_date": latest.trade_date.isoformat(),
            "close_price": _number(latest.close_price),
            "weighted_avg_price": _number(latest.weighted_avg_price),
            "volume": _number(latest.volume),
            "turnover": _number(latest.turnover),
            "num_trades": latest.num_trades,
            "nominal": _number(latest.nominal),
            "accrued_interest": _number(latest.accrued_interest),
            "price_unit": latest.price_unit,
            "volume_unit": latest.volume_unit,
            "settlement_currency": latest.settlement_currency,
            "trading_status": latest.trading_status,
        },
    }


def verify_history_record(
    summary: dict[str, Any],
    bronze_root: Path,
    silver_root: Path,
    profile: MoexIssSourceProfile,
) -> tuple[dict[str, Any], SilverDataset]:
    """Return the audited metadata and precisely the sessions replayed below."""
    if summary.get("error") is not None or profile.market != "bonds":
        raise ArchiveAnalysisError("Expected a successful bond history")
    secid = _required_text(summary, "secid")
    boardid = _required_text(summary, "boardid")
    start = _required_text(summary, "from_date")
    end = _required_text(summary, "till_date")
    endpoint = profile.history_endpoint(
        secid, board=boardid, from_date=start, till_date=end
    )
    bronze_id = _required_text(summary, "bronze_snapshot_id")
    silver_id = _required_text(summary, "silver_snapshot_id")
    bronze = load_snapshot(bronze_root, bronze_id)
    source, context = audit_source(
        bronze.metadata,
        summary,
        dataset_id=f"history:{secid}:{boardid}:{start}:{end}",
        endpoint=endpoint,
    )
    silver = load_silver_dataset(silver_root, silver_id)
    _check_count(summary, "row_count", len(silver.sessions))
    if bronze.metadata != silver.metadata:
        raise ArchiveAnalysisError("History Bronze and Silver metadata differ")
    validate_history(
        silver,
        secid=secid,
        boardid=boardid,
        from_date=date.fromisoformat(start),
        till_date=date.fromisoformat(end),
    )
    replay = map_bronze_snapshot(bronze, context=context or _legacy_context(silver))
    if replay != silver:
        raise ArchiveAnalysisError("Silver sessions do not match Bronze history")
    return {
        "secid": secid,
        "boardid": boardid,
        **source,
        "bronze_snapshot_id": bronze_id,
        "silver_snapshot_id": silver_id,
        "page_count": len(bronze.pages.payloads),
        "mapping_source": "manifest" if context else "legacy_silver",
    }, silver


def analyze_archives(
    *,
    current_summary_path: str | PathLike[str],
    history_summary_path: str | PathLike[str],
    bronze_root: str | PathLike[str] = "data/bronze",
    silver_root: str | PathLike[str] = "data/silver",
    profile: MoexIssSourceProfile | None = None,
) -> dict[str, Any]:
    """Resolve and reconcile one pair of summaries and all three snapshots."""
    current = _summary(Path(current_summary_path))
    history = _summary(Path(history_summary_path))
    if profile is None:
        profile = MoexIssSourceProfile()
    if profile.market != "bonds":
        raise ArchiveAnalysisError("Expected a bond profile")
    if any(current.get(key) != history.get(key) for key in ("secid", "boardid")):
        raise ArchiveAnalysisError(
            "Current and history summaries identify different instruments"
        )
    quote = verify_current_record(current, Path(bronze_root), profile)
    record, silver = verify_history_record(
        history, Path(bronze_root), Path(silver_root), profile
    )
    return {"current": quote, "history": {**record, **_observations(silver)}}
