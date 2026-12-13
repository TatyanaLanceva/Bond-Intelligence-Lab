"""Read a local IZI get_paper export. Never send requests or read holdings."""

import argparse
import json
from collections.abc import Sequence
from datetime import date, datetime
from decimal import DecimalException
from pathlib import Path

from bond_intelligence.application.izi_report import build_izi_report
from bond_intelligence.infrastructure.market_data.izi_bundle import (
    MAX_BYTES,
    parse_izi_bundle,
)
from bond_intelligence.interfaces.bond_plan import _write_html
from bond_intelligence.interfaces.planning_dashboard import render_dashboard


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read local IZI get_paper JSON for a one-bond-each scenario."
    )
    parser.add_argument("export", type=Path)
    parser.add_argument("--retrieved-at", type=datetime.fromisoformat, required=True)
    parser.add_argument("--train-end", type=date.fromisoformat)
    parser.add_argument("--validation-end", type=date.fromisoformat)
    parser.add_argument("--html", type=Path, help="New file in reports/")
    args = parser.parse_args(argv)
    try:
        with args.export.open("rb") as stream:
            payload = stream.read(MAX_BYTES + 1)
        bonds = parse_izi_bundle(payload, retrieved_at=args.retrieved_at)
    except OSError:
        parser.error("Cannot read local IZI export")
    except (ValueError, TypeError, DecimalException):
        parser.error(
            "Invalid IZI export. Check date and timezone, bond type, price units, "
            "future coupons and explicit repayments matching face value."
        )
    try:
        report = build_izi_report(
            bonds, train_end=args.train_end, validation_end=args.validation_end
        )
    except (ValueError, TypeError, DecimalException):
        parser.error(
            "Cannot build report. Supply both cutoffs and usable observations "
            "in all three periods for every bond, or omit both cutoffs."
        )
    if args.html is None:
        print(json.dumps(report, default=str, sort_keys=True))
    else:
        try:
            _write_html(args.html, render_dashboard(report))
        except (OSError, RuntimeError, ValueError, DecimalException):
            parser.error("Cannot create report. Use a new reports/NAME.html file.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
