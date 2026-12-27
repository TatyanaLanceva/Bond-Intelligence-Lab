"""Offline aggregate audit of verified board snapshots; no market requests."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
)
from examples.board_quote_pilot import BOARD_SCHEMA_V1, BOARDS, inspect_board
from examples.bond_data_collector import _json_object, _read_report_bytes

RUB_CODES = {"SUR", "RUB"}


def _number(value):
    if type(value) not in (int, str, Decimal):
        return None
    try:
        result = Decimal(value)
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def _positive(value):
    result = _number(value)
    return result is not None and result > 0


def _nonnegative(value):
    result = _number(value)
    return result is not None and result >= 0


def _date(value):
    try:
        result = date.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return result if result.isoformat() == value else None


def _wall_clock_gap(market):
    """Same-calendar-day field difference, not a certified quote age."""
    try:
        system = datetime.fromisoformat(market["SYSTIME"])
        update = time.fromisoformat(market["UPDATETIME"])
        if system.tzinfo is not None or update.tzinfo is not None:
            return None
        delta = (system - datetime.combine(system.date(), update)).total_seconds()
    except (KeyError, ValueError, TypeError):
        return None
    return int(delta) if delta >= 0 else None


def summarize(report):
    """Keep availability, validity and coverage as separate concepts."""
    counts = Counter()
    currencies = Counter()
    faceunits = Counter()
    statuses = Counter()
    gaps = Counter()
    isins = Counter()
    for row in report["rows"]:
        sec = row["securities"] or {}
        market = row["marketdata"] or {}
        currencies[str(sec.get("CURRENCYID"))] += 1
        faceunits[str(sec.get("FACEUNIT"))] += 1
        statuses[str(market.get("TRADINGSTATUS"))] += 1
        isin = sec.get("ISIN")
        if isinstance(isin, str) and isin.strip():
            isins[isin] += 1
        rub = sec.get("CURRENCYID") in RUB_CODES and sec.get("FACEUNIT") in RUB_CODES
        counts["rub_both_currencies"] += rub
        for key in ("LAST", "BID", "OFFER", "YIELD", "DURATION"):
            counts[f"{key}_present"] += market.get(key) is not None
            counts[f"{key}_positive"] += _positive(market.get(key))
        bid = _number(market.get("BID"))
        offer = _number(market.get("OFFER"))
        counts["crossed_positive_quotes"] += (
            bid is not None and offer is not None and bid > offer > 0
        )
        nominal = _positive(sec.get("FACEVALUEONSETTLEDATE"))
        accrued = _nonnegative(sec.get("ACCRUEDINT"))
        settle = _date(sec.get("SETTLEDATE"))
        maturity = _date(sec.get("MATDATE"))
        lot = sec.get("LOTSIZE")
        valid_dates = settle is not None and maturity is not None and settle < maturity
        counts["positive_settlement_nominal"] += nominal
        counts["nonnegative_accrued"] += accrued
        counts["valid_settlement_and_maturity"] += valid_dates
        counts["rub_cost_inputs_present"] += (
            rub
            and nominal
            and accrued
            and valid_dates
            and type(lot) is int
            and lot > 0
            and _positive(offer)
        )
        gap = _wall_clock_gap(market)
        gaps[str(gap)] += 1
    return {
        "board": report["boardid"],
        "observed_rows": len(report["rows"]),
        "status": report["status"],
        "coverage": "UNKNOWN",
        "counts": dict(counts),
        "settlement_currencies": dict(currencies),
        "face_currencies": dict(faceunits),
        "trading_statuses": dict(statuses),
        "unique_nonblank_isins": len(isins),
        "duplicate_isin_keys": sum(n > 1 for n in isins.values()),
        "same_day_wall_clock_gap_seconds": {
            "900": gaps["900"],
            "unknown": gaps["None"],
            "other": sum(gaps.values()) - gaps["900"] - gaps["None"],
        },
        "cursors": {
            name: block["cursor"] if block else None
            for name, block in report["blocks"].items()
        },
        "missing_market": len(report["missing_market"]),
        "missing_reference": len(report["missing_reference"]),
        "orphan_yields": len(report["orphan_yields"]),
        "semantics_confirmed": False,
        "executable_price": False,
    }, set(isins)


def load_verified_report(root, filename, board):
    """Rebuild the observation from its checksum-verified raw archive."""
    report, _ = verify_board_report(
        root, _read_report_bytes(root / "reports", filename), board
    )
    return report


def _same_json(left, right):
    """Compare JSON fields without accepting booleans as integer values."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _same_json(left[key], right[key]) for key in left
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _same_json(a, b) for a, b in zip(left, right, strict=True)
        )
    return left == right


def verify_board_report(root, raw, board):
    """Return the rebuilt report and the exact Bronze snapshot used for it."""
    saved = _json_object(raw)
    snapshot = load_quote_snapshot(root / "bronze", saved["snapshot_id"])
    if (
        snapshot.metadata.source_id != "moex_iss"
        or snapshot.metadata.dataset_id != f"board-current:{board}"
    ):
        raise ValueError("unexpected archive dataset")
    # Only the verified Bronze manifest selects the projection. V1 reports
    # predate the schema marker and must never carry a v2 marker.
    schema = snapshot.metadata.schema_version
    rebuilt = inspect_board(
        snapshot.payload,
        board=board,
        retrieved_at=snapshot.metadata.retrieved_at,
        schema_version=schema,
    )
    if (schema == BOARD_SCHEMA_V1 and "schema_version" in saved) or any(
        key not in saved or not _same_json(saved[key], value)
        for key, value in rebuilt.items()
    ):
        raise ValueError("report differs from verified archive")
    return {**rebuilt, "snapshot_id": saved["snapshot_id"]}, snapshot


def audit_saved(root, filename, board):
    """Summarize a verified report."""
    return summarize(load_verified_report(root, filename, board))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--tqob", required=True)
    parser.add_argument("--tqcb", required=True)
    args = parser.parse_args()
    reports = []
    identifiers = []
    for board, filename in zip(BOARDS, (args.tqob, args.tqcb), strict=True):
        report, isins = audit_saved(args.root, filename, board)
        reports.append(report)
        identifiers.append(isins)
    print(
        json.dumps(
            {
                "boards": reports,
                "cross_board_isin_overlap": len(identifiers[0] & identifiers[1]),
                "unique_nonblank_isins": len(identifiers[0] | identifiers[1]),
                "coverage": "UNKNOWN",
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
