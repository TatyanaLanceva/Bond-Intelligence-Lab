"""Bounded local current-quote pilot; no history or schedule requests."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from time import sleep
from uuid import uuid4

from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_quote_mapper import (
    parse_iss_quote_response,
)
from examples.bond_data_collector import (
    _LIVE_CONFIRMATION,
    BondCurrentQuoteRequest,
    BondDataCollector,
    _write_json_atomic,
)

# Retain the original projection for replay of archived v1 board reports.
MARKET_FIELDS_V1 = (
    "LAST",
    "BID",
    "OFFER",
    "ASK",
    "MARKETPRICE",
    "PREVPRICE",
    "YIELD",
    "DURATION",
    "NUMTRADES",
    "VOLTODAY",
    "VALTODAY",
    "TIME",
    "UPDATETIME",
    "SYSTIME",
    "TRADEDATE",
    "TRADINGSTATUS",
)
MARKET_FIELDS = MARKET_FIELDS_V1 + ("LOW", "HIGH", "TRADINGSESSION")
SECURITY_FIELDS = (
    "ISIN",
    "FACEVALUE",
    "FACEUNIT",
    "CURRENCYID",
    "ACCINT",
    "ACCRUEDINT",
    "PREVPRICE",
    "PREVWAPRICE",
    "LOTSIZE",
    "SETTLEDATE",
    "FACEVALUEONSETTLEDATE",
    "LOTVALUE",
    "MINSTEP",
    "COUPONVALUE",
    "COUPONPERCENT",
    "COUPONPERIOD",
    "NEXTCOUPON",
    "MATDATE",
    "OFFERDATE",
    "CALLOPTIONDATE",
    "PUTOPTIONDATE",
    "BONDTYPE",
    "BONDSUBTYPE",
    "COUPON_DETAILS",
    "FACEVALUE_TYPE",
    "STATUS",
    "PREVDATE",
    "LISTLEVEL",
)
YIELD_FIELDS = ("YIELD", "EFFECTIVEYIELD", "DURATION", "TRADEDATE", "SYSTIME")


def _matching_row(table, secid, board):
    """Only use an exact board key, or a uniquely boardless reference row."""
    if table is None:
        return None
    exact = [
        row
        for row in table.rows
        if row.get("SECID") == secid and row.get("BOARDID") == board
    ]
    if len(exact) > 1:
        raise ValueError("duplicate exact board rows")
    if exact:
        return exact[0]
    candidates = [row for row in table.rows if row.get("SECID") == secid]
    if len(candidates) == 1 and "BOARDID" not in table.columns:
        return candidates[0]
    return None


def _fields(row, names):
    if row is None:
        return None
    return {
        name: str(row[name]) if isinstance(row[name], Decimal) else row[name]
        for name in names
        if name in row
    }


def inspect_quote(payload, *, secid, board, retrieved_at):
    """Report source fields without assuming monetary or timestamp semantics."""
    if retrieved_at.tzinfo is None or retrieved_at.utcoffset() is None:
        raise ValueError("retrieval timestamp must be timezone aware")
    tables = parse_iss_quote_response(payload)
    market = _matching_row(tables.marketdata, secid, board)
    if market is None or market.get("BOARDID") != board:
        raise ValueError("requested market row missing")
    security = _matching_row(tables.securities, secid, board)
    yields = _matching_row(tables.marketdata_yields, secid, board)
    return {
        "secid": secid,
        "boardid": board,
        "retrieved_at": retrieved_at.isoformat(),
        "marketdata": _fields(market, MARKET_FIELDS),
        "securities": _fields(security, SECURITY_FIELDS),
        "marketdata_yields": _fields(yields, YIELD_FIELDS),
        "freshness": "UNKNOWN",
        "event_age_seconds": None,
        "semantics_confirmed": False,
        "executable_price": False,
    }


def run_pilot(root, requests, collector, *, pause=sleep):
    """Collect independently and save a unique report, even on partial failure."""
    requests = tuple(requests)
    keys = [(r.secid, r.boardid) for r in requests]
    if not 1 <= len(keys) <= 3 or len(set(keys)) != len(keys):
        raise ValueError("provide one to three unique security/board pairs")
    started = datetime.now(timezone.utc)
    rows = []
    for index, request in enumerate(requests):
        if index:
            pause(1)
        result = None
        try:
            result = collector.collect_current_quote(request)
            if result.bronze_snapshot_id is None:
                raise ValueError("missing Bronze snapshot")
            snapshot = load_quote_snapshot(
                collector.bronze_root, result.bronze_snapshot_id
            )
            row = inspect_quote(
                snapshot.payload,
                secid=request.secid,
                board=request.boardid,
                retrieved_at=snapshot.metadata.retrieved_at,
            )
            row.update(status="OBSERVED", snapshot_id=result.bronze_snapshot_id)
        except (ValueError, TypeError, OSError) as exc:
            row = {
                "secid": request.secid,
                "boardid": request.boardid,
                "status": "ERROR",
                "error_type": type(exc).__name__,
                "freshness": "UNKNOWN",
                "snapshot_id": (
                    result.bronze_snapshot_id if result is not None else None
                ),
            }
        rows.append(row)
    report = {
        "started_at": started.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "scope": "requested_pairs_only",
        "status": (
            "OBSERVED"
            if all(row["status"] == "OBSERVED" for row in rows)
            else "PARTIAL_OR_FAILED"
        ),
        "rows": rows,
    }
    target = root / "reports" / f"pilot-{uuid4().hex}.json"
    _write_json_atomic(target, report)
    return target, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--pair", nargs=2, action="append", required=True)
    parser.add_argument("--confirm-live", action="store_true")
    args = parser.parse_args()
    evidence = os.getenv("MOEX_ISS_PERMISSION_EVIDENCE", "").strip()
    if (
        not args.confirm_live
        or not evidence
        or os.getenv("MOEX_ISS_LIVE_CONFIRM") != _LIVE_CONFIRMATION
    ):
        parser.error("live access requires explicit confirmation and evidence")
    repo = Path(__file__).resolve().parents[1]
    root = args.root.resolve()
    if root == repo or repo in root.parents:
        parser.error("store live data outside the repository")
    requests = tuple(BondCurrentQuoteRequest(*pair) for pair in args.pair)
    collector = BondDataCollector(
        permission_evidence=evidence, bronze_root=root / "bronze"
    )
    target, report = run_pilot(root, requests, collector)
    print(json.dumps({"report": str(target), "status": report["status"]}))
    return 0 if report["status"] == "OBSERVED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
