"""Offline report for one local current-quote and history pair.

The command reads only already published Bronze/Silver archives.  It never
opens a network connection and never prints the raw response bytes.  Values
from the current ISS tables are reported exactly as parsed; missing fields stay
``null`` and are not inferred from another table.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from os import PathLike
from pathlib import Path
from typing import Any

from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    load_silver_dataset,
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


class ArchiveAnalysisError(ValueError):
    """Local summary or archive contents cannot be analyzed safely."""


def _summary(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArchiveAnalysisError(f"Cannot read summary: {path}") from exc
    if not isinstance(value, dict) or set(value) != {"results"}:
        raise ArchiveAnalysisError(f"Invalid summary structure: {path}")
    results = value["results"]
    if not isinstance(results, list) or len(results) != 1:
        raise ArchiveAnalysisError(f"Summary must contain exactly one result: {path}")
    result = results[0]
    if not isinstance(result, dict):
        raise ArchiveAnalysisError(f"Invalid summary result: {path}")
    return result


def _required_text(result: Mapping[str, Any], name: str) -> str:
    value = result.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ArchiveAnalysisError(f"Summary field {name!r} is missing or invalid")
    return value


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    raise ArchiveAnalysisError(f"Unsupported parsed value type: {type(value).__name__}")


def _table_row(table: Any, *, secid: str, boardid: str) -> Mapping[str, Any] | None:
    for row in table.rows:
        if row.get("SECID") == secid and row.get("BOARDID") == boardid:
            return row
    return None


def _selected_fields(row: Mapping[str, Any] | None) -> dict[str, Any]:
    if row is None:
        return {name: None for name in _CURRENT_FIELDS}
    return {name: _json_value(row.get(name)) for name in _CURRENT_FIELDS}


def _nonzero(value: Decimal | None) -> bool:
    return value is not None and value != 0


def _verified_endpoint(result: Mapping[str, Any], *, expected: str, name: str) -> str:
    value = result.get("endpoint")
    if value is None:
        # Summaries created before endpoint attestation remain readable.  The
        # deterministic profile route is returned as an auditable expectation.
        return expected
    if not isinstance(value, str) or not value.strip():
        raise ArchiveAnalysisError(f"Summary field {name!r} is invalid")
    if value != expected:
        raise ArchiveAnalysisError(f"Summary field {name!r} does not match request")
    return value


def analyze_archives(
    *,
    current_summary_path: str | PathLike[str],
    history_summary_path: str | PathLike[str],
    bronze_root: str | PathLike[str] = "data/bronze",
    silver_root: str | PathLike[str] = "data/silver",
) -> dict[str, Any]:
    """Load and report one current quote plus one verified history dataset."""

    current_summary = _summary(Path(current_summary_path))
    history_summary = _summary(Path(history_summary_path))
    secid = _required_text(current_summary, "secid")
    boardid = _required_text(current_summary, "boardid")
    if (
        history_summary.get("secid") != secid
        or history_summary.get("boardid") != boardid
    ):
        raise ArchiveAnalysisError(
            "Current and history summaries identify different instruments"
        )

    profile = MoexIssSourceProfile(market="bonds")
    current_endpoint = _verified_endpoint(
        current_summary,
        expected=profile.current_endpoint(secid, board=boardid),
        name="endpoint",
    )
    from_date = _required_text(history_summary, "from_date")
    till_date = _required_text(history_summary, "till_date")
    history_endpoint = _verified_endpoint(
        history_summary,
        expected=profile.history_endpoint(
            secid,
            board=boardid,
            from_date=from_date,
            till_date=till_date,
        ),
        name="endpoint",
    )

    bronze_id = _required_text(current_summary, "bronze_snapshot_id")
    quote_snapshot = load_quote_snapshot(Path(bronze_root), bronze_id)
    quote = parse_moex_iss_current_quote(quote_snapshot.payload)
    securities_row = _table_row(quote.securities, secid=secid, boardid=boardid)
    marketdata_row = _table_row(quote.marketdata, secid=secid, boardid=boardid)
    yields_row = (
        _table_row(quote.marketdata_yields, secid=secid, boardid=boardid)
        if quote.marketdata_yields is not None
        else None
    )

    silver_id = _required_text(history_summary, "silver_snapshot_id")
    silver = load_silver_dataset(Path(silver_root), silver_id)
    sessions = tuple(sorted(silver.sessions, key=lambda session: session.trade_date))
    expected_rows = history_summary.get("row_count")
    if type(expected_rows) is not int or expected_rows != len(sessions):
        raise ArchiveAnalysisError("History summary row_count does not match Silver")
    dates = [session.trade_date for session in sessions]

    return {
        "current": {
            "secid": secid,
            "boardid": boardid,
            "endpoint": current_endpoint,
            "bronze_snapshot_id": bronze_id,
            "response_bytes": len(quote.raw),
            "marketdata_rows": quote.marketdata_rows,
            "securities_rows": (
                len(quote.securities.rows) if quote.securities is not None else None
            ),
            "marketdata_yields_rows": (
                len(quote.marketdata_yields.rows)
                if quote.marketdata_yields is not None
                else None
            ),
            "securities": _selected_fields(securities_row),
            "marketdata": _selected_fields(marketdata_row),
            "marketdata_yields": _selected_fields(yields_row),
        },
        "history": {
            "secid": secid,
            "boardid": boardid,
            "endpoint": history_endpoint,
            "bronze_snapshot_id": _required_text(history_summary, "bronze_snapshot_id"),
            "silver_snapshot_id": silver_id,
            "session_count": len(sessions),
            "first_trade_date": dates[0].isoformat() if dates else None,
            "last_trade_date": dates[-1].isoformat() if dates else None,
            "nonzero_close_price": sum(
                _nonzero(session.close_price) for session in sessions
            ),
            "nonzero_volume": sum(_nonzero(session.volume) for session in sessions),
        },
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Analyze local MOEX Bronze/Silver archives without network access."
    )
    parser.add_argument("--current-summary", required=True)
    parser.add_argument("--history-summary", required=True)
    parser.add_argument("--bronze-root", default="data/bronze")
    parser.add_argument("--silver-root", default="data/silver")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    report = analyze_archives(
        current_summary_path=args.current_summary,
        history_summary_path=args.history_summary,
        bronze_root=args.bronze_root,
        silver_root=args.silver_root,
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
