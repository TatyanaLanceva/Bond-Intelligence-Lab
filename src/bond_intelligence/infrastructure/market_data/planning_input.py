"""Read local, explicitly confirmed payment schedules without provider access."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path

from bond_intelligence.domain.financial_math import _calculation_context
from bond_intelligence.domain.planning import PlannedPosition
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_bondization_mapper import (
    BondizationMappingContext,
    BondizationTables,
    map_bondization_tables,
)
from .iss_parser import parse_compact_bundle

_SCHEMA = {
    "plan": (
        "VERSION",
        "KIND",
        "RETRIEVED_AT",
        "SETTLEMENT",
        "CURRENCY",
        "FULL_FIXED_SCHEDULE_PER_BOND",
    ),
    "positions": (
        "SECID",
        "QUANTITY",
        "MATURITY",
        "OUTSTANDING",
        "CLEAN_PRICE_PCT",
        "ACCRUED",
        "COUPON_COUNT",
    ),
    "coupons": ("SECID", "COUPONDATE", "VALUE", "CURRENCY"),
    "amortizations": ("SECID", "AMORTDATE", "VALUE", "CURRENCY"),
    "offers": ("SECID", "OFFERDATE", "VALUE", "CURRENCY"),
}
MAX_BYTES = 2 * 1024 * 1024


def _date(value: str) -> date:
    result = date.fromisoformat(value)
    if value != result.isoformat():
        raise ValueError("Expected a date in YYYY-MM-DD format")
    return result


def _money(value: object) -> Decimal:
    if type(value) is int:
        return Decimal(value)
    if isinstance(value, Decimal):
        return value
    raise ValueError("Expected an explicit JSON number for a monetary input")


def read_plan(path: Path) -> tuple[PlannedPosition, ...]:
    with path.open("rb") as source:
        return parse_plan(source.read(MAX_BYTES + 1))


def parse_plan(payload: bytes) -> tuple[PlannedPosition, ...]:
    """One local file per currency. The hash identifies the exact input bytes."""
    if len(payload) > MAX_BYTES:
        raise ValueError("Plan exceeds 2 MiB")
    tables = parse_compact_bundle(payload, schema=_SCHEMA)
    if len(tables["plan"].rows) != 1:
        raise ValueError("Exactly one plan header is required")
    header = tables["plan"].rows[0]
    if header["VERSION"] != "1" or header["KIND"] not in ("synthetic", "local"):
        raise ValueError("Unsupported plan version or source kind")
    if header["FULL_FIXED_SCHEDULE_PER_BOND"] is not True:
        raise ValueError("Confirm a complete fixed schedule per bond before planning")
    metadata = SourceMetadata(
        source_id=header["KIND"],
        dataset_id=sha256(payload).hexdigest(),
        retrieved_at=datetime.fromisoformat(header["RETRIEVED_AT"]),
        schema_version="local-plan-v1",
    )
    currency = header["CURRENCY"]
    settlement = _date(header["SETTLEMENT"])
    rows = tables["positions"].rows
    if not 1 <= len(rows) <= 100:
        raise ValueError("Expected 1..100 positions")
    ids = {row["SECID"] for row in rows}
    if len(ids) != len(rows):
        raise ValueError("Duplicate position SECID")
    if tables["offers"].rows:
        raise ValueError("Offers require a separate exercise scenario")
    schedule = tables["coupons"].rows + tables["amortizations"].rows
    if len(schedule) > 4000:
        raise ValueError("At most 4000 events per file")
    for row in schedule:
        if row["SECID"] not in ids or row["CURRENCY"] != currency:
            raise ValueError("Unexpected payment SECID or currency")
        amount = _money(row["VALUE"])
        if not amount.is_finite() or not -8 <= amount.as_tuple().exponent <= 11:
            raise ValueError("Unsupported payment precision")
    with localcontext(_calculation_context(50)):
        events = map_bondization_tables(
            BondizationTables(
                coupons=(tables["coupons"],),
                amortizations=(tables["amortizations"],),
            ),
            context=BondizationMappingContext(
                metadata=metadata,
                amount_currency=currency,
                amount_semantics_confirmed=True,
            ),
        )
    if len(events) != len(schedule):
        raise ValueError("Repeated payment in confirmed schedule")
    grouped = defaultdict(list)
    for event in events:
        grouped[event.secid].append(event)
    return tuple(
        PlannedPosition(
            secid=row["SECID"],
            currency=currency,
            settlement=settlement,
            maturity=_date(row["MATURITY"]),
            quantity=row["QUANTITY"],
            outstanding=_money(row["OUTSTANDING"]),
            clean_price_pct=_money(row["CLEAN_PRICE_PCT"]),
            accrued=_money(row["ACCRUED"]),
            coupon_count=row["COUPON_COUNT"],
            events=tuple(grouped[row["SECID"]]),
            metadata=metadata,
        )
        for row in rows
    )
