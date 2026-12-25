"""One scheduled ISS refresh. Run with python -m examples.refresh_bonds."""

import argparse
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from time import sleep

from bond_intelligence.application.payment_calendar import payment_calendar
from bond_intelligence.domain import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_bondization_mapper import (
    BondizationMappingContext,
    BondizationTables,
    map_bondization_tables,
)
from bond_intelligence.infrastructure.market_data.iss_collector import CollectionLimits
from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    SourcePermission,
)
from bond_intelligence.infrastructure.market_data.iss_parser import parse_iss_response
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
    MoexIssTransport,
)
from examples.board_quote_pilot import _outside_git
from examples.bond_data_collector import (
    _LIVE_CONFIRMATION,
    BondCollectionRequest,
    BondCurrentQuoteRequest,
    BondDataCollector,
    _write_json_atomic,
)

PROFILE = MoexIssSourceProfile()
BOARDS = ("TQOB", "TQCB")
_LIMITS = CollectionLimits()


def pages(fetch, block):
    offset = 0
    size = 0
    previous = None
    seen = set()
    for _ in range(_LIMITS.max_pages):
        if size >= _LIMITS.max_total_bytes:
            raise ValueError("response budget exhausted")
        raw = fetch(offset)
        size += len(raw)
        if size > _LIMITS.max_total_bytes:
            raise ValueError("response budget exceeded")
        page = parse_iss_response(raw, block=block)
        table = page.table
        cursor = page.cursor
        signature = (table.columns, cursor.total if cursor else None)
        if previous is not None and signature != previous:
            raise ValueError("schema or cursor changed")
        previous = signature
        if cursor and cursor.index != offset:
            raise ValueError("unexpected offset")
        if not table.rows:
            if cursor and offset < cursor.total:
                raise ValueError("incomplete page")
            return
        fingerprint = sha256(repr(table.rows).encode()).digest()
        if fingerprint in seen:
            raise ValueError("repeated page")
        seen.add(fingerprint)
        columns = tuple(k.upper() for k in table.columns)
        if len(set(columns)) != len(columns):
            raise ValueError("ambiguous columns")
        yield replace(
            table,
            columns=columns,
            rows=tuple({k.upper(): v for k, v in row.items()} for row in table.rows),
        )
        offset += len(table.rows)
        if cursor and offset == cursor.total:
            return
    raise ValueError("page limit exceeded")


def refresh(root, today, evidence, position=None):
    root = _outside_git(root)
    raw_root = _outside_git(root / "raw")
    bronze = _outside_git(root / "bronze")
    silver = _outside_git(root / "silver")

    def read(url, block, folder=None):
        directory = _outside_git(archive / (folder or block))
        permission = SourcePermission(url, evidence)
        remaining = _LIMITS.max_total_bytes

        def fetch(start):
            nonlocal remaining
            limit = min(_LIMITS.max_page_bytes, remaining)
            transport = MoexIssTransport(
                url,
                permission=permission,
                policy=HttpPolicy(max_page_bytes=limit, max_attempts=1),
            )
            sleep(1)
            raw = transport(start)
            if type(raw) is not bytes or len(raw) > limit:
                raise ValueError("response budget exceeded")
            remaining -= len(raw)
            path = directory / f"{start}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as file:
                file.write(raw)
            _write_json_atomic(
                path.with_suffix(".meta.json"),
                dict(
                    endpoint=url,
                    start=start,
                    retrieved_at=datetime.now(timezone.utc).isoformat(),
                    sha256=sha256(raw).hexdigest(),
                ),
            )
            return raw

        return tuple(pages(fetch, block))

    stamp = datetime.now(timezone.utc)
    archive = raw_root / stamp.strftime("%Y%m%dT%H%M%S%fZ")
    report = {"started": stamp.isoformat(), "archive": str(archive)}
    if position is None:
        for board in BOARDS:
            url = PROFILE.reference_endpoint(board=board)
            ids = set()
            for table in read(url, "securities", board):
                for row in table.rows:
                    secid = row["SECID"]
                    PROFILE.current_endpoint(secid)
                    if row["BOARDID"] != board or secid in ids:
                        raise ValueError("invalid board or repeated SECID")
                    ids.add(secid)
            if not ids:
                raise ValueError("empty board")
            report[board] = sorted(ids)
        target = root / "boards.json"
    else:
        secid, board, units, currency = position
        if board not in BOARDS or type(units) is not int or units < 1:
            raise ValueError("invalid position")
        PROFILE.current_endpoint(secid)
        collector = BondDataCollector(
            permission_evidence=evidence,
            bronze_root=bronze,
            silver_root=silver,
        )
        history = collector.collect_bond(
            BondCollectionRequest(
                secid, board, today - timedelta(days=365), today - timedelta(days=1)
            )
        )
        if not history.row_count:
            raise ValueError("empty history")
        sleep(1)
        quote = collector.collect_current_quote(BondCurrentQuoteRequest(secid, board))
        if not quote.marketdata_rows:
            raise ValueError("empty quote")
        blocks = {
            name: read(PROFILE.schedule_endpoint(secid, name), name)
            for name in ("coupons", "amortizations", "offers")
        }
        for tables in blocks.values():
            for table in tables:
                for row in table.rows:
                    for key in ("FACEUNIT", "CURRENCYID", "CURRENCY"):
                        if row.get(key) not in (None, currency):
                            raise ValueError("currency mismatch")
        metadata = SourceMetadata(
            "moex_iss",
            f"bondization:{secid}",
            datetime.now(timezone.utc),
            schema_version="candidate-v1",
            provenance=str(archive),
        )
        events = map_bondization_tables(
            BondizationTables(**blocks),
            context=BondizationMappingContext(
                metadata=metadata,
                default_secid=secid,
                amount_currency=currency,
                amount_semantics_confirmed=True,
                percent_semantics_confirmed=True,
            ),
        )
        if not events:
            raise ValueError("empty schedule")
        payments = payment_calendar(
            events, {secid: units}, today, today + timedelta(days=364)
        )
        report.update(
            history=history.as_json(),
            quote=quote.as_json(),
            units=units,
            currency=currency,
            payments=[
                dict(
                    day=p.event.event_date.isoformat(),
                    kind=p.event.event_type,
                    gross=None if p.gross is None else str(p.gross),
                )
                for p in payments
            ],
            offers=[
                e.event_date.isoformat() if e.event_date else None
                for e in events
                if e.event_type == "OFFER"
            ],
        )
        target = root / f"{board}-{secid}.json"
    _write_json_atomic(target, report)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--position", nargs=4, metavar=("SECID", "BOARD", "UNITS", "CURRENCY")
    )
    parser.add_argument("--confirm-units", action="store_true")
    parser.add_argument("--confirm-live", action="store_true")
    args = parser.parse_args()
    evidence = os.getenv("MOEX_ISS_PERMISSION_EVIDENCE", "").strip()
    if (
        not args.confirm_live
        or not evidence
        or os.getenv("MOEX_ISS_LIVE_CONFIRM") != _LIVE_CONFIRMATION
    ):
        parser.error("live access requires explicit confirmation and evidence")
    position = None
    if args.position:
        secid, board, count, currency = args.position
        if (
            not args.confirm_units
            or not count.isdecimal()
            or not (
                currency.isascii()
                and currency.isalpha()
                and len(currency) == 3
                and currency.isupper()
            )
        ):
            parser.error("confirm per-bond amounts, currency and percent semantics")
        position = (secid, board, int(count), currency)
    today = datetime.now(timezone(timedelta(hours=3))).date()
    print(refresh(args.root, today, evidence, position))


if __name__ == "__main__":
    main()
