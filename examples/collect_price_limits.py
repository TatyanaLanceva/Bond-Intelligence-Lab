"""One explicitly authorized bond refresh with a local, dated LOW/HIGH report."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import sleep
from uuid import uuid4

from bond_intelligence.application.bond_archive_report import (
    verify_current_record,
    verify_history_record,
)
from bond_intelligence.application.bond_price_monitor import (
    MOSCOW,
    make_report,
    price_observation,
    target_price,
)
from bond_intelligence.infrastructure.market_data.iss_collector import CollectionLimits
from bond_intelligence.infrastructure.market_data.iss_http_transport import HttpPolicy
from examples.board_quote_pilot import BOARDS, _outside_git, _private_root
from examples.bond_data_collector import (
    _LIVE_CONFIRMATION,
    BondCollectionRequest,
    BondCurrentQuoteRequest,
    BondDataCollector,
    _write_json_atomic,
)
from examples.bond_price_monitor import PROFILE, publish_html
from examples.bond_price_view import render_html


def _now():
    return datetime.now(timezone.utc)


def collect_limits(
    root,
    secid,
    board,
    evidence,
    *,
    clock=_now,
    pause=sleep,
    transport_factory=None,
    history_days=14,
    target=None,
    comparable_prices=False,
):
    """Retain the successful history even if the following quote request fails."""
    if board not in BOARDS:
        raise ValueError("unsupported bond board")
    if type(history_days) is not int or not 14 <= history_days <= 60:
        raise ValueError("history days must be between 14 and 60")
    if target is not None:
        target = target_price(target)
    PROFILE.current_endpoint(secid, board=board)
    root = _private_root(root)
    bronze = root / "bronze"
    silver = _outside_git(root / "silver")
    collector = BondDataCollector(
        bronze_root=bronze,
        silver_root=silver,
        permission_evidence=evidence,
        policy=HttpPolicy(max_attempts=1),
        limits=CollectionLimits(max_pages=1, max_rows=100),
        transport_factory=transport_factory,
        clock=clock,
    )
    day = clock().astimezone(MOSCOW).date()
    # Reserve a fresh directory before any requests. Do not mix runs.
    folder = root / "reports" / f"prices-{day}-{uuid4().hex}"
    folder.mkdir(parents=True, mode=0o700)
    history = collector.collect_bond(
        BondCollectionRequest(secid, board, day - timedelta(days=history_days - 1), day)
    ).as_json()
    _write_json_atomic(folder / "history.json", {"results": [history]})
    meta, dataset = verify_history_record(history, bronze, silver, PROFILE)
    pause(1)
    quote = collector.collect_current_quote(BondCurrentQuoteRequest(secid, board))
    current = quote.as_json()
    _write_json_atomic(folder / "current.json", {"results": [current]})
    snapshot = verify_current_record(
        current, bronze, PROFILE, include_market_context=True
    )
    now = clock()
    row = price_observation(
        boardid=board,
        secid=secid,
        day=day,
        now=now,
        current=snapshot,
        history=meta,
        sessions=dataset.sessions,
        target=target,
        comparable_prices=comparable_prices,
    )
    report = make_report([row], day=day, now=now, activity_filter="all")
    _write_json_atomic(folder / "prices.json", report)
    publish_html(folder / "prices.html", render_html(report))
    return {
        "html": str(folder / "prices.html"),
        "report_date": report["report_date"],
        "history_rows": len(dataset.sessions),
        "activity": row["activity"],
        "snapshot_status": row["snapshot_status"],
        "snapshot_low": row["snapshot_low"],
        "day_low": row["day_low"],
        "day_source": row["day_source"],
        "previous_date": row["previous_date"],
        "previous_low": row["previous_low"],
        "previous_status": row["previous_status"],
        "freshness": row["freshness"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--security", required=True)
    parser.add_argument("--board", choices=BOARDS, required=True)
    parser.add_argument(
        "--history-days",
        type=int,
        default=14,
        help="14 to 60 calendar days, including today",
    )
    parser.add_argument(
        "--target-price", type=target_price, help="In historical LOW units"
    )
    parser.add_argument(
        "--comparable-prices",
        action="store_true",
        help="Confirm LAST and historical LOW have matching price units",
    )
    parser.add_argument("--confirm-live", action="store_true")
    args = parser.parse_args(argv)
    evidence = os.getenv("MOEX_ISS_PERMISSION_EVIDENCE", "").strip()
    if (
        not args.confirm_live
        or os.getenv("MOEX_ISS_LIVE_CONFIRM") != _LIVE_CONFIRMATION
        or not evidence
    ):
        parser.error("live access requires explicit confirmation and evidence")
    try:
        summary = collect_limits(
            args.root,
            args.security,
            args.board,
            evidence,
            history_days=args.history_days,
            target=args.target_price,
            comparable_prices=args.comparable_prices,
        )
    except (ValueError, TypeError, OSError, KeyError) as exc:
        parser.error(f"collection or verification failed ({type(exc).__name__})")
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["day_low"] is not None else 3


if __name__ == "__main__":
    raise SystemExit(main())
