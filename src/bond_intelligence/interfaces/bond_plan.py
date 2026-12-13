"""Print a local fixed-payment scenario or save a private HTML dashboard."""

import argparse
import json
from collections.abc import Sequence
from decimal import DecimalException
from pathlib import Path

from bond_intelligence.application.bond_plan import build_plan
from bond_intelligence.infrastructure.market_data.planning_input import read_plan
from bond_intelligence.interfaces.planning_dashboard import render_dashboard


def _write_html(path: Path, content: str) -> None:
    root = Path.cwd() / "reports"
    if (
        path.absolute().parent != root
        or path.suffix.lower() != ".html"
        or ":" in path.name
        or path.is_reserved()
        or root.resolve() != root
    ):
        raise ValueError("Invalid report destination")
    root.mkdir(mode=0o700, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        output.write(content)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a local fixed-payment scenario, grouped by currency."
    )
    parser.add_argument("plans", type=Path, nargs="+", help="Confirmed JSON bundles")
    parser.add_argument(
        "--shock-bps", type=int, required=True, help="Increase 1..10000"
    )
    parser.add_argument(
        "--html", type=Path, help="Create reports/NAME.html instead of printing JSON"
    )
    args = parser.parse_args(argv)
    if not 1 <= args.shock_bps <= 10_000:
        parser.error("--shock-bps must be between 1 and 10000")
    if len(args.plans) > 100:
        parser.error("At most 100 input files")

    positions = []
    event_count = 0
    for index, path in enumerate(args.plans, start=1):
        try:
            batch = read_plan(path)
        except OSError:
            parser.error(f"Cannot read input {index}")
        except (ValueError, TypeError, DecimalException):
            parser.error(
                f"Invalid input {index}. Check the schema, currency, dates, "
                "fixed schedule confirmation, coupon count and principal total."
            )
        positions.extend(batch)
        event_count += sum(len(p.events) for p in batch)
        if len(positions) > 100 or event_count > 4000:
            parser.error("At most 100 positions and 4000 events across all inputs")
    try:
        report = build_plan(tuple(positions), shock_bps=args.shock_bps)
    except (ValueError, DecimalException):
        parser.error(
            "Cannot value this scenario. Check unique SECIDs, origin, "
            "settlement and supported valuation range."
        )
    if args.html is None:
        print(json.dumps(report, sort_keys=True))
    else:
        try:
            _write_html(args.html, render_dashboard(report))
        except FileExistsError:
            parser.error("Output already exists. Choose a new reports/NAME.html.")
        except (OSError, RuntimeError, ValueError, DecimalException):
            parser.error(
                "Cannot create report. Use a new file under reports/NAME.html."
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
