"""One bounded board-wide ISS diagnostic snapshot, never a market census."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from bond_intelligence.domain import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    SourcePermission,
)
from bond_intelligence.infrastructure.market_data.iss_parser import (
    parse_iss_response,
)
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
    save_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
    MoexIssTransport,
)
from examples.bond_data_collector import (
    _LIVE_CONFIRMATION,
    _json_object,
    _write_json_atomic,
)
from examples.fast_quote_pilot import (
    MARKET_FIELDS,
    MARKET_FIELDS_V1,
    SECURITY_FIELDS,
    YIELD_FIELDS,
    _fields,
)

BOARDS = ("TQOB", "TQCB")
BOARD_SCHEMA_V1 = "iss-board-pilot-v1"
BOARD_SCHEMA_V2 = "iss-board-pilot-v2"
MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 10000


def _index(table, board, *, allow_boardless=False):
    if "SECID" not in table.columns:
        raise ValueError(f"{table.name}: SECID missing")
    if "BOARDID" not in table.columns and not allow_boardless:
        raise ValueError(f"{table.name}: BOARDID missing")
    result = {}
    for row in table.rows:
        secid = row.get("SECID")
        if not isinstance(secid, str) or not secid or secid != secid.strip():
            raise ValueError(f"{table.name}: invalid SECID")
        if "BOARDID" in table.columns and row["BOARDID"] != board:
            raise ValueError(f"{table.name}: unexpected BOARDID")
        if secid in result:
            raise ValueError(f"{table.name}: duplicate SECID")
        result[secid] = row
    return result


def inspect_board(payload, *, board, retrieved_at, schema_version=BOARD_SCHEMA_V2):
    """Report observed coverage; absent cursors do not establish completeness."""
    if schema_version not in (BOARD_SCHEMA_V1, BOARD_SCHEMA_V2):
        raise ValueError("unsupported board schema")
    legacy = schema_version == BOARD_SCHEMA_V1
    fields = MARKET_FIELDS_V1 if legacy else MARKET_FIELDS
    if board not in BOARDS:
        raise ValueError("unsupported pilot board")
    if retrieved_at.tzinfo is None or retrieved_at.utcoffset() is None:
        raise ValueError("retrieval timestamp must be timezone aware")
    if type(payload) is not bytes or len(payload) > MAX_BYTES:
        raise ValueError("invalid or oversized response")
    document = _json_object(payload)
    indexes = {}
    blocks = {}
    for name in ("securities", "marketdata", "marketdata_yields"):
        if name == "marketdata_yields" and name not in document:
            indexes[name] = {}
            blocks[name] = None
            continue
        page = parse_iss_response(payload, block=name)
        if len(page.table.rows) > MAX_ROWS:
            raise ValueError(f"{name}: row budget exceeded")
        indexes[name] = _index(
            page.table, board, allow_boardless=name == "marketdata_yields"
        )
        cursor = page.cursor
        blocks[name] = {
            "rows": len(page.table.rows),
            "columns": list(page.table.columns),
            "cursor": (
                None
                if cursor is None
                else {
                    "index": cursor.index,
                    "total": cursor.total,
                    "page_size": cursor.page_size,
                }
            ),
        }
    securities = indexes["securities"]
    market = indexes["marketdata"]
    yields = indexes["marketdata_yields"]
    missing_market = sorted(securities.keys() - market.keys())
    missing_reference = sorted(market.keys() - securities.keys())
    orphan_yields = sorted(yields.keys() - market.keys())
    truncated = any(
        block is not None
        and block["cursor"] is not None
        and (block["cursor"]["index"] != 0 or block["rows"] != block["cursor"]["total"])
        for block in blocks.values()
    )
    rows = [
        {
            "secid": secid,
            "boardid": board,
            "marketdata": _fields(market.get(secid), fields),
            "securities": _fields(securities.get(secid), SECURITY_FIELDS),
            "marketdata_yields": _fields(yields.get(secid), YIELD_FIELDS),
            "freshness": "UNKNOWN",
            "executable_price": False,
        }
        for secid in sorted(securities.keys() | market.keys())
    ]
    return {
        **({} if legacy else {"schema_version": schema_version}),
        "boardid": board,
        "retrieved_at": retrieved_at.isoformat(),
        "scope": "single_board_response",
        "coverage": "UNKNOWN",
        "status": (
            "PARTIAL"
            if (
                truncated
                or missing_market
                or missing_reference
                or orphan_yields
                or not rows
            )
            else "OBSERVED"
        ),
        "blocks": blocks,
        "missing_market": missing_market,
        "missing_reference": missing_reference,
        "orphan_yields": orphan_yields,
        "truncated_cursor": truncated,
        "rows": rows,
    }


def run_board(
    root, board, evidence, *, transport_factory=MoexIssTransport, compress_report=False
):
    """One bounded fetch, preserving the original response outside Git."""
    if board not in BOARDS:
        raise ValueError("unsupported pilot board")
    root = _private_root(Path(root))
    endpoint = MoexIssSourceProfile().current_endpoint(board=board)
    transport = transport_factory(
        endpoint,
        permission=SourcePermission(endpoint, evidence),
        policy=HttpPolicy(max_page_bytes=MAX_BYTES, max_attempts=1),
    )
    started = datetime.now(timezone.utc)
    payload = transport.fetch_current()
    retrieved = datetime.now(timezone.utc)
    if type(payload) is not bytes or len(payload) > MAX_BYTES:
        raise ValueError("invalid or oversized response")
    metadata = SourceMetadata(
        "moex_iss",
        f"board-current:{board}",
        retrieved,
        schema_version=BOARD_SCHEMA_V2,
        provenance=endpoint,
    )
    bronze = root / "bronze"
    snapshot_id = save_quote_snapshot(bronze, payload, metadata, compress=True)
    snapshot = load_quote_snapshot(bronze, snapshot_id)
    try:
        report = inspect_board(snapshot.payload, board=board, retrieved_at=retrieved)
    except (ValueError, TypeError) as exc:
        report = {
            "schema_version": BOARD_SCHEMA_V2,
            "boardid": board,
            "status": "ERROR",
            "coverage": "UNKNOWN",
            "error_type": type(exc).__name__,
        }
    report.update(
        snapshot_id=snapshot_id,
        response_bytes=len(payload),
        started_at=started.isoformat(),
        retrieved_at=retrieved.isoformat(),
        finished_at=datetime.now(timezone.utc).isoformat(),
    )
    suffix = ".json.gz" if compress_report else ".json"
    target = root / "reports" / f"board-{board}-{uuid4().hex}{suffix}"
    _write_json_atomic(target, report)
    return target, report


def _outside_git(path):
    path = Path(path).resolve()
    if any((p / ".git").exists() for p in (path, *path.parents)):
        raise ValueError(
            "store live data and configuration outside all Git working trees"
        )
    return path


def _private_root(root):
    root = _outside_git(root)
    _outside_git(root / "bronze")
    _outside_git(root / "reports")
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--board", required=True, choices=BOARDS)
    parser.add_argument("--confirm-live", action="store_true")
    args = parser.parse_args()
    evidence = os.getenv("MOEX_ISS_PERMISSION_EVIDENCE", "").strip()
    if (
        not args.confirm_live
        or not evidence
        or os.getenv("MOEX_ISS_LIVE_CONFIRM") != _LIVE_CONFIRMATION
    ):
        parser.error("live access requires explicit confirmation and evidence")
    try:
        root = _private_root(args.root)
    except ValueError as exc:
        parser.error(str(exc))
    target, report = run_board(root, args.board, evidence)
    print(
        json.dumps(
            {
                "report": str(target),
                "status": report["status"],
                "coverage": report["coverage"],
                "rows": len(report.get("rows", [])),
                "response_bytes": report["response_bytes"],
            }
        )
    )
    return 0 if report["status"] == "OBSERVED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
