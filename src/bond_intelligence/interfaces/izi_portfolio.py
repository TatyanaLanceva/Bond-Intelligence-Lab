"""Private, read-only portfolio reconciliation from authorized IZI exports."""

import argparse
import json
from collections.abc import Sequence
from datetime import datetime
from decimal import DecimalException
from pathlib import Path

from bond_intelligence.application.izi_portfolio import build_portfolio_report
from bond_intelligence.infrastructure.market_data.izi_bundle import MAX_BYTES, _number
from bond_intelligence.infrastructure.market_data.izi_paper_mapper import _decode
from bond_intelligence.interfaces.bond_plan import _write_html
from bond_intelligence.interfaces.portfolio_dashboard import render_portfolio


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("File exceeds 2 MiB")
    return data


def _batch(paths: list[Path]) -> tuple[bytes, ...]:
    if len(paths) > 100:
        raise ValueError("Too many files")
    remaining = 16 * 1024 * 1024
    files = []
    for path in paths:
        data = _read(path)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError("Files exceed 16 MiB")
        files.append(data)
    return tuple(files)


def _scenario(path: Path) -> dict:
    data = dict(_decode(_read(path)))
    required = {"start_month", "end_month", "monthly_goal"}
    if data.keys() == required | {"entries"}:
        if not isinstance(data["entries"], list):
            raise ValueError("Expected dated costs")
        for item in data["entries"]:
            if not isinstance(item, dict):
                raise ValueError("Expected an object")
            item["amount"] = _number(item, "amount", zero=True)
    elif data.keys() == required | {"coupon_tax_pct", "monthly_fee"}:
        for key in ("coupon_tax_pct", "monthly_fee"):
            data[key] = _number(data, key, zero=True)
    else:
        raise ValueError("Choose one explicit scenario")
    data["monthly_goal"] = _number(data, "monthly_goal", zero=True)
    return data


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile local IZI bond holdings, event windows and card dates.",
        allow_abbrev=False,
    )
    parser.add_argument("portfolio", type=Path)
    parser.add_argument("--cards", type=Path, nargs="+", required=True)
    parser.add_argument("--windows", type=Path, nargs="+", default=[])
    parser.add_argument("--retrieved-at", type=datetime.fromisoformat, required=True)
    parser.add_argument("--ladder", type=int, nargs=2, metavar=("FIRST", "LAST"))
    parser.add_argument("--scenario", type=Path, help="Local assumptions JSON")
    parser.add_argument("--html", type=Path, help="New file in reports/")
    args = parser.parse_args(argv)
    try:
        scenario = _scenario(args.scenario) if args.scenario else None
        report = build_portfolio_report(
            _read(args.portfolio),
            card_files=_batch(args.cards),
            event_files=_batch(args.windows),
            retrieved_at=args.retrieved_at,
            ladder=tuple(args.ladder) if args.ladder else None,
            scenario=scenario,
        )
    except OSError:
        parser.error("Cannot open a local input")
    except (ValueError, TypeError, DecimalException):
        parser.error(
            "Cannot reconcile this snapshot. Verify the as-of date, all positions, "
            "full event windows, matching cards and explicit scenario inputs."
        )
    if args.html is None:
        print(json.dumps(report, sort_keys=True))
    else:
        try:
            _write_html(args.html, render_portfolio(report))
        except (OSError, RuntimeError, ValueError, DecimalException):
            parser.error("Cannot create report. Use a new reports/NAME.html file.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
