"""Offline one-step CLOSE backtest for a single verified Silver archive."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date
from pathlib import Path

from bond_intelligence.application.bond_archive_report import (
    _check_count,
    _required_text,
    _summary,
)
from bond_intelligence.application.close_backtest import run_close_backtest
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    load_silver_dataset,
)
from bond_intelligence.infrastructure.market_data.moex_iss_audit import (
    audit_source,
    validate_history,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
)


def _date(value: str) -> date:
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return result


def _from_summary(root: Path, path: Path) -> tuple[str, SilverDataset]:
    summary = _summary(path)
    snapshot_id = _required_text(summary, "silver_snapshot_id")
    dataset = load_silver_dataset(root, snapshot_id)
    _check_count(summary, "row_count", len(dataset.sessions))
    secid = _required_text(summary, "secid")
    boardid = _required_text(summary, "boardid")
    start = _required_text(summary, "from_date")
    end = _required_text(summary, "till_date")
    validate_history(
        dataset,
        secid=secid,
        boardid=boardid,
        from_date=_date(start),
        till_date=_date(end),
    )
    audit_source(
        dataset.metadata,
        summary,
        dataset_id=f"history:{secid}:{boardid}:{start}:{end}",
        endpoint=MoexIssSourceProfile().history_endpoint(
            secid, board=boardid, from_date=start, till_date=end
        ),
    )
    return snapshot_id, dataset


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare two next-CLOSE forecasts on one local Silver series.",
        epilog="Errors are in CLOSE units. No returns or execution are modeled.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot-id")
    source.add_argument("--history-summary", type=Path)
    parser.add_argument("--silver-root", type=Path, default=Path("data/silver"))
    parser.add_argument("--train-end", required=True, type=_date, metavar="YYYY-MM-DD")
    parser.add_argument(
        "--validation-end", required=True, type=_date, metavar="YYYY-MM-DD"
    )
    args = parser.parse_args(argv)
    try:
        if args.history_summary is not None:
            snapshot_id, dataset = _from_summary(args.silver_root, args.history_summary)
        else:
            snapshot_id = args.snapshot_id
            dataset = load_silver_dataset(args.silver_root, snapshot_id)
        result = run_close_backtest(
            dataset, train_end=args.train_end, validation_end=args.validation_end
        )
    except OSError as exc:
        parser.error(f"Cannot read local summary or archive ({type(exc).__name__})")
    except ValueError as exc:
        parser.error(str(exc))

    report = {
        "algorithm": "next-observed-close-v1",
        "silver_snapshot_id": snapshot_id,
        "retrieved_at": dataset.metadata.retrieved_at.isoformat(),
        "session_count": len(dataset.sessions),
        **asdict(result),
    }
    print(json.dumps(report, default=str, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
