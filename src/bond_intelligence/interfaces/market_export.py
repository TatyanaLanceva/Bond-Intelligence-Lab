"""Build, verify and plan retention for offline market report packages."""

import argparse
import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path

from bond_intelligence.application.market_export import MAX_WATCH, build_market_bundle
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    load_silver_dataset,
)
from bond_intelligence.infrastructure.market_data.market_export_storage import (
    plan_market_cleanup,
    read_market_bundle,
    save_market_bundle,
)

_MAX_SILVER_BYTES = 16 * 1024 * 1024


def _day(value: str) -> date:
    result = date.fromisoformat(value)
    if value != result.isoformat():
        raise ValueError("Expected YYYY-MM-DD")
    return result


def _watch_dataset(root: Path, watch: list[list[str]]) -> dict:
    if not 1 <= len(watch) <= MAX_WATCH:
        raise ValueError("Expected 1..50 watchlist entries")
    datasets = {}
    seen = set()
    remaining = 64 * 1024 * 1024
    for secid, boardid, snapshot_id in watch:
        if (
            not re.fullmatch(r"[a-f0-9]{64}", snapshot_id)
            or snapshot_id in datasets
            or (secid, boardid) in seen
        ):
            raise ValueError("Invalid snapshot ID or repeated watchlist entry")
        archive = root / f"{snapshot_id}.zip"
        size = archive.stat().st_size
        if size > min(_MAX_SILVER_BYTES, remaining):
            raise ValueError("Silver archive input limit exceeded")
        remaining -= size
        dataset = load_silver_dataset(root, snapshot_id)
        if {(row.secid, row.boardid) for row in dataset.sessions} != {(secid, boardid)}:
            raise ValueError("Watchlist identity does not match the archive")
        datasets[snapshot_id] = dataset
        seen.add((secid, boardid))
    return datasets


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("build", help="Build one complete offline package")
    pack.add_argument("--silver-root", type=Path, default=Path("data/silver"))
    pack.add_argument(
        "--watch",
        nargs=3,
        action="append",
        required=True,
        metavar=("SECID", "BOARDID", "SNAPSHOT_ID"),
    )
    pack.add_argument("--sessions", type=_day, nargs=5, required=True, metavar="DATE")
    pack.add_argument("--generated-at", type=datetime.fromisoformat)
    pack.add_argument("--synthetic", action="store_true")
    pack.add_argument("--output-root", type=Path, required=True)
    verify = commands.add_parser("verify", help="Check all files of a local package")
    verify.add_argument("package", type=Path)
    verify.add_argument("--expected-session", type=_day)
    cleanup = commands.add_parser(
        "plan-cleanup", help="List expired packages, read-only"
    )
    cleanup.add_argument("output_root", type=Path)
    cleanup.add_argument("--keep-days", type=int, default=30)
    cleanup.add_argument("--now", type=datetime.fromisoformat)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "plan-cleanup":
            result = {
                "dry_run": True,
                "keep_days": args.keep_days,
                "candidates": plan_market_cleanup(
                    args.output_root,
                    now=args.now or datetime.now(UTC),
                    keep_days=args.keep_days,
                ),
            }
        else:
            if args.command == "build":
                package = save_market_bundle(
                    args.output_root,
                    build_market_bundle(
                        _watch_dataset(args.silver_root, args.watch),
                        session_dates=tuple(args.sessions),
                        generated_at=args.generated_at or datetime.now(UTC),
                        synthetic=args.synthetic,
                    ),
                )
            else:
                package = args.package
            result = {
                "package": str(package),
                **json.loads(read_market_bundle(package)["manifest.json"]),
            }
            if (
                args.command == "verify"
                and args.expected_session is not None
                and result["session_date"] != args.expected_session.isoformat()
            ):
                raise ValueError("Report does not cover the expected session")
    except (OSError, ValueError, TypeError, RuntimeError):
        parser.error(
            "Cannot process local market package. Check watchlist identity, "
            "session coverage, timestamps, synthetic marker and file integrity."
        )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
