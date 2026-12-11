"""Explicitly confirmed manual MOEX ISS history/current probe.

This module provides an opt-in command-line entry point for a local, manually
approved request. It never runs in tests or CI unless the caller explicitly
sets both confirmation controls. The probe reports only collection metadata;
it does not write raw market data to the repository.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence

from bond_intelligence.infrastructure.market_data.iss_collector import (
    CollectionLimits,
    collect_pages,
)
from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    SourcePermission,
)
from bond_intelligence.infrastructure.market_data.moex_iss_quote import (
    MoexIssCurrentQuoteService,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
    MoexIssTransport,
)

_LIVE_CONFIRMATION = "I_UNDERSTAND_MOEX_LIVE_REQUESTS"
_EVIDENCE_ENV = "MOEX_ISS_PERMISSION_EVIDENCE"


def _positive_int(value: str) -> int:
    try:
        result = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a positive integer") from exc
    if result <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run one explicitly confirmed MOEX ISS history/current probe."
    )
    parser.add_argument("--security", required=True, help="ISS security identifier")
    parser.add_argument("--engine", default="stock")
    parser.add_argument("--market", required=True, help="ISS market, e.g. shares/bonds")
    parser.add_argument("--board", required=True, help="ISS board, e.g. TQBR/TQOB")
    parser.add_argument(
        "--mode",
        choices=("history", "current"),
        default="history",
        help="history uses dates/pagination; current fetches one quote response",
    )
    parser.add_argument("--from-date", dest="from_date")
    parser.add_argument("--till-date", dest="till_date")
    parser.add_argument("--max-pages", type=_positive_int, default=1)
    parser.add_argument("--max-rows", type=_positive_int, default=10_000)
    parser.add_argument("--max-attempts", type=_positive_int, default=3)
    parser.add_argument("--max-page-bytes", type=_positive_int, default=4 * 1024 * 1024)
    parser.add_argument(
        "--max-total-bytes", type=_positive_int, default=64 * 1024 * 1024
    )
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="also require MOEX_ISS_LIVE_CONFIRM environment confirmation",
    )
    parser.add_argument(
        "--permission-evidence",
        default=os.environ.get(_EVIDENCE_ENV),
        help=f"non-secret permission evidence (or ${_EVIDENCE_ENV})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the manually confirmed probe and print a non-sensitive summary."""

    parser = _parser()
    args = parser.parse_args(argv)
    if not args.confirm_live:
        parser.error("live mode requires --confirm-live")
    if os.environ.get("MOEX_ISS_LIVE_CONFIRM") != _LIVE_CONFIRMATION:
        parser.error(
            f"set MOEX_ISS_LIVE_CONFIRM={_LIVE_CONFIRMATION} for a manual live request"
        )
    if (
        not isinstance(args.permission_evidence, str)
        or not args.permission_evidence.strip()
    ):
        parser.error(
            "provide non-secret permission evidence via "
            f"--permission-evidence or ${_EVIDENCE_ENV}"
        )
    if args.mode == "history" and (args.from_date is None or args.till_date is None):
        parser.error("history mode requires --from-date and --till-date")
    if args.mode == "current" and (
        args.from_date is not None or args.till_date is not None
    ):
        parser.error("current mode does not accept --from-date or --till-date")

    profile = MoexIssSourceProfile(
        engine=args.engine,
        market=args.market,
        board=args.board,
    )
    if args.mode == "history":
        endpoint = profile.history_endpoint(
            args.security,
            from_date=args.from_date,
            till_date=args.till_date,
        )
    else:
        endpoint = profile.current_endpoint(args.security)
    permission = SourcePermission(endpoint=endpoint, evidence=args.permission_evidence)
    page_bytes = min(args.max_page_bytes, args.max_total_bytes)
    fetch = MoexIssTransport(
        endpoint,
        permission=permission,
        policy=HttpPolicy(
            max_attempts=args.max_attempts,
            max_page_bytes=page_bytes,
        ),
    )
    if args.mode == "history":
        pages = collect_pages(
            fetch,
            key_columns=("SECID", "BOARDID", "TRADEDATE"),
            limits=CollectionLimits(
                max_pages=args.max_pages,
                max_rows=args.max_rows,
                max_page_bytes=page_bytes,
                max_total_bytes=args.max_total_bytes,
            ),
        )
        summary = {
            "mode": args.mode,
            "pages": len(pages.payloads),
            "rows": pages.row_count,
            "total_bytes": pages.total_bytes,
        }
    else:
        quote = MoexIssCurrentQuoteService(
            fetch.fetch_current,
            max_rows=args.max_rows,
        ).fetch()
        summary = {
            "mode": args.mode,
            "marketdata_rows": quote.marketdata_rows,
            "securities_rows": (
                len(quote.securities.rows) if quote.securities is not None else None
            ),
            "total_bytes": len(quote.raw),
        }
    print(
        json.dumps(
            {
                "endpoint": endpoint,
                **summary,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
