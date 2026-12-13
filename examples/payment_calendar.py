"""Print scheduled payments from a local, single-currency ISS file."""

import argparse
import json
from datetime import date, datetime
from pathlib import Path

from bond_intelligence.application.payment_calendar import payment_calendar
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_bondization_mapper import (
    BondizationMappingContext,
    map_bondization_tables,
    parse_iss_bondization_response,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument(
        "--position",
        nargs=2,
        metavar=("SECID", "UNITS"),
        action="append",
        required=True,
    )
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--retrieved-at", type=datetime.fromisoformat, required=True)
    parser.add_argument("--currency", required=True)
    parser.add_argument(
        "--confirm-units",
        action="store_true",
        required=True,
        help="Amounts are per bond in the specified currency and rates are percentages",
    )
    args = parser.parse_args()
    positions = {}
    for secid, count in args.position:
        if secid in positions or not count.isdecimal():
            parser.error("Use a unique SECID and integer quantity")
        positions[secid] = int(count)
    metadata = SourceMetadata(
        source_id="local-iss",
        dataset_id="bondization",
        retrieved_at=args.retrieved_at,
        schema_version="local-v1",
        provenance="local file",
    )
    events = map_bondization_tables(
        parse_iss_bondization_response(args.file.read_text(encoding="utf-8")),
        context=BondizationMappingContext(
            metadata=metadata,
            amount_currency=args.currency,
            amount_semantics_confirmed=args.confirm_units,
            percent_semantics_confirmed=args.confirm_units,
        ),
    )
    missing = set(positions) - {e.secid for e in events}
    if missing:
        parser.error(f"No schedule for {sorted(missing)}")
    rows = payment_calendar(events, positions, args.start, args.end)
    print(
        json.dumps(
            [
                dict(
                    date=r.event.event_date,
                    secid=r.event.secid,
                    kind=r.event.event_type,
                    units=r.units,
                    gross=r.gross,
                    currency=r.event.amount_currency,
                )
                for r in rows
            ],
            default=str,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
