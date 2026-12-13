"""Only synthetic local bundles, never provider calls."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path

import pytest

from bond_intelligence.infrastructure.market_data.planning_input import (
    MAX_BYTES,
    parse_plan,
    read_plan,
)

EXAMPLE = Path(__file__).parents[2] / "examples" / "synthetic_plan.json"


def encoded(doc):
    return json.dumps(doc).encode()


def test_source_and_amounts_are_preserved():
    with localcontext() as ctx:
        ctx.prec = 2
        a, b = read_plan(EXAMPLE)
    assert a.metadata == b.metadata
    assert a.metadata.source_id == "synthetic"
    assert a.metadata.dataset_id == sha256(EXAMPLE.read_bytes()).hexdigest()
    assert a.quantity == 10 and a.accrued == Decimal("6.25")
    assert a.events[0].event_date == date(2027, 4, 15)
    assert b.events[-1].event_date == b.maturity
    assert len(b.events) == 5
    with pytest.raises(ValueError, match="identity"):
        replace(a, events=b.events)
    with pytest.raises(ValueError, match="Repeated"):
        replace(a, events=a.events + (a.events[0],))


@pytest.mark.parametrize(
    ("block", "column", "value"),
    [
        ("plan", "FULL_FIXED_SCHEDULE_PER_BOND", 1),
        ("plan", "RETRIEVED_AT", "2027-01-15T10:00:00"),
        ("plan", "KIND", "live"),
        ("plan", "CURRENCY", "USD"),
        ("plan", "SETTLEMENT", "2027-04-15"),
        ("positions", "SECID", "DEMO-B"),
        ("positions", "QUANTITY", True),
        ("positions", "QUANTITY", 1.5),
        ("positions", "QUANTITY", 0),
        ("positions", "ACCRUED", -1),
        ("positions", "ACCRUED", None),
        ("positions", "OUTSTANDING", 990),
        ("positions", "MATURITY", "2028-01-16"),
        ("positions", "MATURITY", "2028-01-14"),
        ("positions", "CLEAN_PRICE_PCT", 0),
        ("positions", "COUPON_COUNT", 5),
        ("coupons", "SECID", "UNKNOWN"),
        ("coupons", "VALUE", 0.000000001),
        ("coupons", "CURRENCY", "USD"),
        ("coupons", "VALUE", None),
        ("coupons", "VALUE", "30"),
        ("amortizations", "VALUE", 0),
        ("amortizations", "VALUE", None),
        ("amortizations", "VALUE", 999.99999999),
    ],
)
def test_inconsistent_plan_rejected(block, column, value):
    doc = json.loads(EXAMPLE.read_bytes())
    table = doc[block]
    table["data"][0][table["columns"].index(column)] = value
    with pytest.raises(ValueError):
        parse_plan(encoded(doc))


def test_require_full_fixed_schedule_even_without_coupons():
    doc = json.loads(EXAMPLE.read_bytes())
    doc["coupons"]["data"] = []
    with pytest.raises(ValueError, match="count"):
        parse_plan(encoded(doc))
    for pos in doc["positions"]["data"]:
        pos[-1] = 0
    assert len(parse_plan(encoded(doc))[0].events) == 1
    doc["offers"]["data"] = [["DEMO-A", "0000-00-00", None, "RUB"]]
    with pytest.raises(ValueError, match="Offers"):
        parse_plan(encoded(doc))


def test_partial_or_ambiguous_data_rejected():
    doc = json.loads(EXAMPLE.read_bytes())
    doc["coupons.cursor"] = {
        "columns": ["INDEX", "TOTAL", "PAGESIZE"],
        "data": [[0, 9, 7]],
    }
    with pytest.raises(ValueError, match="Partial"):
        parse_plan(encoded(doc))
    doc["coupons.cursor"]["data"] = [[2, 9, 7]]
    with pytest.raises(ValueError, match="Partial"):
        parse_plan(encoded(doc))
    doc["coupons.cursor"]["data"] = [[0, 7, 10]]
    assert len(parse_plan(encoded(doc))) == 2
    doc.pop("coupons.cursor")
    doc["coupons"]["data"].append(doc["coupons"]["data"][0])
    with pytest.raises(ValueError, match="Repeated"):
        parse_plan(encoded(doc))
    doc["coupons"] = None
    with pytest.raises(ValueError):
        parse_plan(encoded(doc))


def test_closed_schema_and_input_size(tmp_path):
    payload = EXAMPLE.read_bytes()
    for broken in (
        payload.replace(b'"plan":', b'"plan": {}, "plan":'),
        payload.replace(b'"positions":', b'"position":'),
        payload.replace(b'"SECID"', b'"secid"'),
        payload.replace(b'"ACCRUED"', b'"ACCRUED", "COST"'),
        payload.replace(b"6.25", b"NaN"),
    ):
        with pytest.raises(ValueError):
            parse_plan(broken)
    path = tmp_path / "oversized.json"
    path.write_bytes(payload.ljust(MAX_BYTES + 1))
    with pytest.raises(ValueError, match="2 MiB"):
        read_plan(path)
