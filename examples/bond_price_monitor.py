"""Build a local price table from verified bond or board archives. No network."""

from __future__ import annotations

import argparse
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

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
from bond_intelligence.infrastructure.market_data.iss_parser import parse_iss_response
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
)
from examples.board_quote_audit import verify_board_report
from examples.board_quote_pilot import (
    BOARD_SCHEMA_V1,
    BOARD_SCHEMA_V2,
    BOARDS,
    _index,
    _outside_git,
    _private_root,
)
from examples.board_quote_storage_audit import load_verified_cycle
from examples.bond_data_collector import _json_object, _read_report_bytes
from examples.bond_price_view import render_html

PROFILE = MoexIssSourceProfile()


def _read(path):
    return _json_object(_read_report_bytes(path.parent, path.name), allow_bom=True)


def _summary(path):
    data = _read(path)
    results = data.get("results")
    if (
        set(data) != {"results"}
        or not isinstance(results, list)
        or len(results) != 1
        or not isinstance(results[0], dict)
    ):
        raise ValueError("expected one collector result per summary")
    return results[0]


def _key(record):
    if not isinstance(record, dict):
        raise ValueError("invalid collector record")
    return record["boardid"], record["secid"]


def _board_records(board, identifier, snapshot, status):
    metadata = snapshot.metadata
    if (
        metadata.source_id != "moex_iss"
        or metadata.dataset_id != f"board-current:{board}"
        or metadata.schema_version not in (BOARD_SCHEMA_V1, BOARD_SCHEMA_V2)
        or metadata.provenance != PROFILE.current_endpoint(board=board)
    ):
        raise ValueError("unexpected board source")

    # Archived v1 reports omit LOW/HIGH. Read the verified original bytes,
    # leaving report replay and the persisted projection strictly unchanged.
    def block(name):
        return _index(parse_iss_response(snapshot.payload, block=name).table, board)

    markets, securities = block("marketdata"), block("securities")
    for secid in markets.keys() | securities.keys():
        yield {
            "boardid": board,
            "secid": secid,
            "marketdata": markets.get(secid),
            "securities": securities.get(secid),
            "bronze_snapshot_id": identifier,
            "board_status": status,
            "retrieved_at": metadata.retrieved_at.isoformat(),
        }


def _boards(args):
    if not (args.journal or args.board_report):
        return
    root = _private_root(args.board_root or args.root)
    if args.journal:
        cycle = load_verified_cycle(root, args.journal)
        for board in BOARDS:
            identifier = cycle.journal["boards"][board]["snapshot_id"]
            # Load by immutable ID from the checked journal, never by latest mtime.
            snapshot = load_quote_snapshot(root / "bronze", identifier)
            yield from _board_records(board, identifier, snapshot, "OBSERVED")
    else:
        for board, name in args.board_report:
            if board not in BOARDS:
                raise ValueError("unsupported board")
            raw = _read_report_bytes(root / "reports", name)
            verified, snapshot = verify_board_report(root, raw, board)
            yield from _board_records(
                board, verified["snapshot_id"], snapshot, verified["status"]
            )


def _inputs(args):
    bronze, silver = args.root / "bronze", args.root / "silver"
    quotes, histories = {}, {}

    def add_quote(record):
        key = _key(record)
        if key in quotes:
            raise ValueError("duplicate quote for the same SECID and BOARDID")
        quotes[key] = record

    def add_history(record):
        key = _key(record)
        if key in histories:
            raise ValueError("duplicate history for the same SECID and BOARDID")
        meta, dataset = verify_history_record(record, bronze, silver, PROFILE)
        histories[key] = meta, dataset.sessions

    def add_pair(current, history):
        if _key(current) != _key(history):
            raise ValueError("mismatched quote and history keys")
        add_quote(
            verify_current_record(current, bronze, PROFILE, include_market_context=True)
        )
        add_history(history)

    for quote in _boards(args):
        add_quote(quote)
    if (args.board_report or args.journal) and not quotes:
        raise ValueError("empty board selection")
    for current, history in args.pair:
        add_pair(_summary(current), _summary(history))
    for path in args.refresh:
        data = _read(path)
        add_pair(data["quote"], data["history"])
    for path in args.current_summary:
        add_quote(
            verify_current_record(
                _summary(path), bronze, PROFILE, include_market_context=True
            )
        )
    for path in args.history_summary:
        add_history(_summary(path))
    if quotes and histories.keys() - quotes.keys():
        raise ValueError("history without a matching quote in the selected inputs")
    if not quotes and not histories:
        raise ValueError("select at least one bond, history, board report or cycle")
    return quotes, histories


def build_report(args, now: datetime):
    day = args.date or now.astimezone(MOSCOW).date()
    quotes, histories = _inputs(args)
    keys = sorted(quotes.keys() | histories.keys())
    if args.security:
        wanted = set(args.security)
        if wanted - {secid for _, secid in keys}:
            raise ValueError("requested SECID missing from selected inputs")
        keys = [key for key in keys if key[1] in wanted]
    if args.target_price is not None and len(keys) != 1:
        raise ValueError("a target price requires exactly one board and security")
    rows = []
    for key in keys:
        history, sessions = histories.get(key, (None, ()))
        rows.append(
            price_observation(
                boardid=key[0],
                secid=key[1],
                now=now,
                day=day,
                current=quotes.get(key),
                history=history,
                sessions=sessions,
                target=args.target_price,
                comparable_prices=args.comparable_prices,
            )
        )
    return make_report(
        rows, day=day, now=now, activity_filter=args.activity, rub_only=args.rub_only
    )


def publish_html(target, body):
    """Expose a complete private file, without replacing an earlier report."""
    if target.suffix.lower() != ".html" or target.is_symlink():
        raise ValueError("choose a new local HTML file")
    target = _outside_git(target)
    stream = NamedTemporaryFile(dir=target.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(body.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        target.hardlink_to(temp)
    finally:
        temp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("data"),
        help="Directory containing bronze and silver",
    )
    parser.add_argument("--board-root", type=Path, help="Defaults to --root")
    board = parser.add_mutually_exclusive_group()
    board.add_argument("--journal", help="Verified cycle filename under reports")
    board.add_argument(
        "--board-report", nargs=2, action="append", metavar=("BOARD", "FILENAME")
    )
    parser.add_argument(
        "--pair",
        nargs=2,
        action="append",
        default=[],
        type=Path,
        metavar=("CURRENT", "HISTORY"),
    )
    for flag in ("--refresh", "--current-summary", "--history-summary"):
        parser.add_argument(flag, type=Path, action="append", default=[])
    parser.add_argument("--date", type=date.fromisoformat, help="Default Moscow date")
    parser.add_argument("--security", action="append", help="Filter by exact SECID")
    parser.add_argument(
        "--rub-only", action="store_true", help="RUB/SUR face and settlement only"
    )
    parser.add_argument(
        "--activity",
        choices=("exclude_zero", "positive", "all"),
        default="exclude_zero",
        help="Activity for the report date only",
    )
    parser.add_argument(
        "--target-price", type=target_price, help="Single pair, in historical LOW units"
    )
    parser.add_argument(
        "--comparable-prices",
        action="store_true",
        help="Confirm LAST and historical LOW have matching price units",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--summary-only",
        action="store_true",
        help="Counts without per-security details",
    )
    output.add_argument(
        "--html", type=Path, help="New file outside Git instead of JSON"
    )
    args = parser.parse_args(argv)
    try:
        report = build_report(args, datetime.now(timezone.utc))
        if args.html:
            publish_html(args.html, render_html(report))
            print(f"Saved HTML ({len(report['rows'])} rows)")
        else:
            if args.summary_only:
                del report["rows"]
            print(json.dumps(report, sort_keys=True))
    except FileExistsError:
        parser.error("output already exists, choose another name")
    except FileNotFoundError:
        parser.error("missing summary, archive or output directory")
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        parser.error(f"invalid input or output ({type(exc).__name__}): {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
