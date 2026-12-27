"""Build a local flat staging table from verified board reports, without I/O to ISS."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from uuid import uuid4

from examples.board_quote_audit import (
    RUB_CODES,
    _date,
    _nonnegative,
    _number,
    _positive,
    _wall_clock_gap,
    load_verified_report,
)
from examples.board_quote_pilot import BOARD_SCHEMA_V2, BOARDS, _private_root
from examples.bond_data_collector import _write_json_atomic

SECURITY_NUMBERS = {
    "FACEVALUE": "face_value",
    "FACEVALUEONSETTLEDATE": "settlement_face_value",
    "ACCRUEDINT": "accrued_interest",
    "ACCINT": "accint",
    "MINSTEP": "min_price_step",
    "COUPONVALUE": "coupon_value",
    "COUPONPERCENT": "coupon_rate",
}
MARKET_NUMBERS = {
    "LAST": "last",
    "BID": "bid",
    "OFFER": "offer",
    "MARKETPRICE": "market_price",
    "YIELD": "last_yield",
    "DURATION": "last_duration",
    "NUMTRADES": "num_trades",
    "VOLTODAY": "volume_today",
    "VALTODAY": "value_today",
}


def _decimal_text(value):
    result = _number(value)
    return str(result) if result is not None else None


def stage_row(report, row):
    """Preserve provider units and explicit missing values; never price an order."""
    sec = row["securities"] or {}
    market = row["marketdata"] or {}
    yields = row["marketdata_yields"] or {}
    isin = sec.get("ISIN")
    settle = _date(sec.get("SETTLEDATE"))
    maturity = _date(sec.get("MATDATE"))
    lot = sec.get("LOTSIZE")
    rub = sec.get("FACEUNIT") in RUB_CODES and sec.get("CURRENCYID") in RUB_CODES
    reasons = []
    if not rub:
        reasons.append("NON_RUB_OR_UNKNOWN_CURRENCY")
    if not _positive(sec.get("FACEVALUEONSETTLEDATE")):
        reasons.append("INVALID_SETTLEMENT_NOMINAL")
    if not _nonnegative(sec.get("ACCRUEDINT")):
        reasons.append("INVALID_ACCRUED_INTEREST")
    if settle is None or maturity is None or settle >= maturity:
        reasons.append("INVALID_SETTLEMENT_OR_MATURITY")
    if type(lot) is not int or lot <= 0:
        reasons.append("INVALID_LOT_SIZE")
    if not _positive(market.get("OFFER")):
        reasons.append("MISSING_OR_NONPOSITIVE_OFFER")
    cost_inputs_present = not reasons
    if not isinstance(isin, str) or not isin.strip():
        reasons.append("MISSING_ISIN")
    bid = _number(market.get("BID"))
    offer = _number(market.get("OFFER"))
    if bid is not None and offer is not None and bid > offer > 0:
        reasons.append("CROSSED_QUOTES")
    if not _positive(market.get("DURATION")):
        reasons.append("MISSING_OR_NONPOSITIVE_DURATION")
    if not _positive(market.get("YIELD")):
        reasons.append("MISSING_OR_NONPOSITIVE_LAST_YIELD")
    if report["status"] != "OBSERVED":
        reasons.append("PARTIAL_SOURCE_OBSERVATION")
    result = {
        "source": "moex_iss",
        "source_snapshot_id": report["snapshot_id"],
        "source_retrieved_at": report["retrieved_at"],
        "source_status": report["status"],
        "secid": row["secid"],
        "boardid": row["boardid"],
        "isin": isin,
        "face_currency_raw": sec.get("FACEUNIT"),
        "settlement_currency_raw": sec.get("CURRENCYID"),
        "rub_both_currencies": rub,
        "settlement_date": settle.isoformat() if settle else None,
        "maturity_date": maturity.isoformat() if maturity else None,
        "lot_size": lot if type(lot) is int and lot > 0 else None,
        "next_coupon_date_raw": sec.get("NEXTCOUPON"),
        "offer_date_raw": sec.get("OFFERDATE"),
        "coupon_type_raw": sec.get("COUPON_DETAILS"),
        "reference_status_raw": sec.get("STATUS"),
        "trading_status_raw": market.get("TRADINGSTATUS"),
        "time_raw": market.get("TIME"),
        "update_time_raw": market.get("UPDATETIME"),
        "system_time_raw": market.get("SYSTIME"),
        "trade_date_raw": market.get("TRADEDATE"),
        "wall_clock_gap_seconds": _wall_clock_gap(market),
        "effective_yield_raw": _decimal_text(yields.get("EFFECTIVEYIELD")),
        "effective_duration_raw": _decimal_text(yields.get("DURATION")),
        "yield_system_time_raw": yields.get("SYSTIME"),
        **{
            f"{name}_raw": _decimal_text(sec.get(key))
            for key, name in SECURITY_NUMBERS.items()
        },
        **{
            f"{name}_raw": _decimal_text(market.get(key))
            for key, name in MARKET_NUMBERS.items()
        },
        "rub_cost_inputs_present": cost_inputs_present,
        "diagnostics": reasons,
        "freshness": "UNKNOWN",
        "event_age_seconds": None,
        "semantics_confirmed": False,
        "coverage": "UNKNOWN",
        "executable_price": False,
        "purchase_admitted": False,
    }
    if report.get("schema_version") == BOARD_SCHEMA_V2:
        result.update(
            low_raw=_decimal_text(market.get("LOW")),
            high_raw=_decimal_text(market.get("HIGH")),
            trading_session_raw=market.get("TRADINGSESSION"),
            prev_date_raw=sec.get("PREVDATE"),
        )
    return result


def build_stage(reports):
    """Keep distinct board keys, flag duplicate ISINs without selecting a board."""
    reports = tuple(reports)
    versions = {report.get("schema_version") for report in reports}
    if len(versions) > 1 or not versions <= {None, BOARD_SCHEMA_V2}:
        raise ValueError("mixed or unsupported board report versions")
    rows = []
    keys = set()
    for report in reports:
        for row in report["rows"]:
            key = (row["boardid"], row["secid"])
            if key in keys:
                raise ValueError("duplicate board/security observation")
            keys.add(key)
            rows.append(stage_row(report, row))
    isins = Counter(
        row["isin"]
        for row in rows
        if isinstance(row["isin"], str) and row["isin"].strip()
    )
    for row in rows:
        if isinstance(row["isin"], str) and isins[row["isin"]] > 1:
            row["diagnostics"].append("DUPLICATE_ISIN")
    return {
        "schema_version": (
            "iss-board-staging-v2"
            if BOARD_SCHEMA_V2 in versions
            else "iss-board-staging-v1"
        ),
        "scope": "verified_observed_rows_only",
        "coverage": "UNKNOWN",
        "semantics_confirmed": False,
        "executable_price": False,
        "rows": rows,
        "summary": {
            "rows": len(rows),
            "unique_nonblank_isins": len(isins),
            "rub_both_currencies": sum(row["rub_both_currencies"] for row in rows),
            "rub_cost_inputs_present": sum(
                row["rub_cost_inputs_present"] for row in rows
            ),
            "diagnostics": dict(
                Counter(reason for row in rows for reason in row["diagnostics"])
            ),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--tqob", required=True)
    parser.add_argument("--tqcb", required=True)
    args = parser.parse_args()
    root = _private_root(args.root)
    reports = [
        load_verified_report(root, filename, board)
        for board, filename in zip(BOARDS, (args.tqob, args.tqcb), strict=True)
    ]
    dataset = build_stage(reports)
    target = root / "reports" / f"staging-{uuid4().hex}.json"
    _write_json_atomic(target, dataset)
    print(json.dumps({"path": str(target), "summary": dataset["summary"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
