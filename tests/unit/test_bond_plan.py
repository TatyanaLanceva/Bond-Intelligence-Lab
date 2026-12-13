"""Portfolio aggregation and risk over confirmed local schedules."""

from decimal import Decimal, Inexact, localcontext
from pathlib import Path

import pytest

from bond_intelligence.application.bond_plan import build_plan
from bond_intelligence.infrastructure.market_data.planning_input import parse_plan

PAYLOAD = (Path(__file__).parents[2] / "examples" / "synthetic_plan.json").read_bytes()


def test_gross_schedule_reconciles_income_and_capital():
    plan = build_plan(parse_plan(PAYLOAD), shock_bps=100)
    assert plan["kind"] == "synthetic"
    assert plan["settlement"] == "2027-01-15"
    (group,) = plan["currencies"]
    assert group["coupon"] == "1668"
    assert group["amortization"] == "2400"
    assert group["redemption"] == "13600"
    assert group["years"] == [
        {
            "year": "2027",
            "coupon": "1368",
            "amortization": "2400",
            "redemption": "3600",
        },
        {"year": "2028", "coupon": "300", "amortization": "0", "redemption": "10000"},
    ]
    assert group["months"][1] == {
        "month": "2027-07",
        "coupon": "480",
        "amortization": "2400",
        "redemption": "0",
    }
    assert len(group["payments"]) == 10
    dates = [row["date"] for row in group["payments"]]
    assert dates == sorted(dates)
    for category in ("coupon", "amortization", "redemption"):
        assert sum(Decimal(row[category]) for row in group["months"]) == Decimal(
            group[category]
        )
        assert sum(
            Decimal(row["amount"])
            for row in group["payments"]
            if row["category"] == category
        ) == Decimal(group[category])


def test_pricing_uses_dirty_weights_and_full_repricing():
    positions = parse_plan(PAYLOAD)
    result = build_plan(positions, shock_bps=100)
    (group,) = result["currencies"]
    assert Decimal(group["dirty_value"]) == Decimal("16002.5")
    assert Decimal(group["shocked_value"]).quantize(Decimal(".01")) == Decimal(
        "15885.03"
    )
    assert Decimal(group["shock_change"]) < 0
    a, b = group["positions"]
    assert Decimal(a["dirty_value"]) == Decimal("9912.5")
    assert Decimal(a["clean_value"]) == 9850 and Decimal(a["accrued"]) == Decimal(
        "62.5"
    )
    assert Decimal(b["dirty_value"]) == 6090
    assert Decimal(a["weight_pct"]) + Decimal(b["weight_pct"]) == 100
    for metric in ("convexity", "modified_duration"):
        expected = (
            Decimal(a[metric]) * Decimal("9912.5") + Decimal(b[metric]) * 6090
        ) / Decimal("16002.5")
        assert abs(Decimal(group[metric]) - expected) < Decimal("1e-25")
    larger = build_plan(positions, shock_bps=200)["currencies"][0]
    assert Decimal(larger["shocked_value"]) < Decimal(group["shocked_value"])
    assert larger["payments"] == group["payments"]
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.traps[Inexact] = True
        assert build_plan(positions[::-1], shock_bps=100) == result


def test_separate_currencies_and_distinct_origins():
    usd = PAYLOAD.replace(b"RUB", b"USD").replace(b"DEMO-", b"USD-")
    positions = parse_plan(PAYLOAD) + parse_plan(usd)
    result = build_plan(positions, shock_bps=1)
    assert len(result["inputs"]) == 2
    assert "dirty_value" not in result
    rubles, dollars = result["currencies"]
    assert [rubles["currency"], dollars["currency"]] == ["RUB", "USD"]
    assert rubles["coupon"] == dollars["coupon"] == "1668"
    for extra in (
        PAYLOAD,
        usd.replace(b"synthetic", b"local"),
        usd.replace(b"2027-01-15", b"2027-01-16"),
    ):
        with pytest.raises(ValueError):
            build_plan(parse_plan(PAYLOAD) + parse_plan(extra), shock_bps=100)
    with pytest.raises(ValueError):
        build_plan((), shock_bps=100)
