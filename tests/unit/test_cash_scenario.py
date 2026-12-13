"""Synthetic monthly assumptions and explicit exclusion of returned capital."""

from decimal import Decimal, Inexact, Rounded, localcontext
from pathlib import Path

import pytest

from bond_intelligence.application.bond_plan import build_plan
from bond_intelligence.application.cash_scenario import (
    apply_cash_scenario,
    apply_dated_costs,
)
from bond_intelligence.infrastructure.market_data.planning_input import read_plan


def _row(month, coupon="0", amortization="0", redemption="0"):
    return {
        "month": month,
        "coupon": coupon,
        "amortization": amortization,
        "redemption": redemption,
    }


def _run(calendar, **kwargs):
    params = {
        "start_month": "2030-12",
        "end_month": "2031-02",
        "coupon_tax_pct": Decimal("10"),
        "monthly_fee": Decimal("1.20"),
        "monthly_goal": Decimal("4.50"),
    }
    return apply_cash_scenario(calendar, **(params | kwargs))


def test_calendar_rollover_rounding_and_shortfall():
    calendar = {
        "months": [
            _row("2031-02", "1.05", "40", "1000"),
            _row("2031-03", "100"),
            _row("2030-11", "500"),
            _row("2030-12", "10.05"),
        ]
    }
    scenario = _run(calendar)
    assert scenario["coupon_tax_pct"] == "10"
    assert scenario["monthly_goal"] == "4.50"
    assert scenario["monthly_fee"] == "1.20"
    dec, jan, feb = scenario["months"]
    assert dec["month"] == scenario["start_month"] == "2030-12"
    assert dec["tax"] == "1.01"
    assert dec["gap"] == "3.34"
    assert jan == {
        "month": "2031-01",
        "gross_coupon": "0",
        "tax": "0.00",
        "fee": "1.20",
        "net_coupon": "-1.20",
        "capital": "0",
        "goal": "4.50",
        "gap": "-5.70",
    }
    assert feb["month"] == scenario["end_month"] == "2031-02"
    assert feb["tax"] == "0.11"
    assert feb["gap"] == "-4.76"
    assert scenario["totals"] == {
        "gross_coupon": "11.10",
        "tax": "1.12",
        "fee": "3.60",
        "net_coupon": "6.38",
        "capital": "1040",
        "goal": "13.50",
        "gap": "-7.12",
    }


def test_scenario_with_planning_calendar_and_adverse_decimal_context():
    path = Path(__file__).parents[2] / "examples" / "synthetic_plan.json"
    (calendar,) = build_plan(read_plan(path), shock_bps=1)["currencies"]
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.Emax = 1
        ctx.traps[Inexact] = ctx.traps[Rounded] = True
        ctx.clear_flags()
        result = _run(calendar, start_month="2027-07", end_month="2027-07")
        assert not any(ctx.flags.values())
    assert len(result["months"]) == 1
    assert result["totals"]["gross_coupon"] == "480"
    assert result["totals"]["tax"] == "48.00"
    assert result["totals"]["gap"] == "426.30"
    assert result["totals"]["capital"] == "2400"


@pytest.mark.parametrize("rate, net", [("0", "5.00"), ("100", "0.00")])
def test_explicit_bounds(rate, net):
    result = _run(
        {"months": [_row("2031-02", "5")]},
        coupon_tax_pct=Decimal(rate),
        monthly_fee=Decimal(0),
        monthly_goal=Decimal(0),
    )
    assert result["totals"]["net_coupon"] == result["totals"]["gap"] == net


@pytest.mark.parametrize(
    "calendar",
    [
        None,
        {},
        {"months": None},
        {"months": [None]},
        {"months": [{}]},
        {"months": [_row("2030-11"), _row("2030-11")]},
        {"months": [_row("2030-11", "-1")]},
        {"months": [_row("2031-00")]},
        {"months": [_row("2030-12", None)]},
        {"months": [_row("2030-12", "1", "NaN")]},
        {"months": [_row("2030-12", "1", "2", "-0.1")]},
        {"months": [_row("2030-12", "1", "2", False)]},
        {"months": [_row("2030-12", "1E-13")]},
        {"months": [_row("2030-12", "1e1000")]},
        {"months": [{"month": "2031-02", "coupon": "9", "amortization": "1"}]},
        {"months": [], "coupon": "1", "amortization": "0", "redemption": "0"},
        {"months": [], "coupon": "0"},
    ],
)
def test_invalid_calendar_rejected_even_outside_selected_period(calendar):
    with pytest.raises(ValueError):
        _run(calendar)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start_month": "0000-01"},
        {"start_month": "2031-1"},
        {"start_month": None},
        {"start_month": "2031-03"},
        {"end_month": "2031-13"},
        {"end_month": "2130-12"},
        {"coupon_tax_pct": Decimal("100.01")},
        {"coupon_tax_pct": Decimal("-0.01")},
        {"coupon_tax_pct": Decimal("sNaN")},
        {"monthly_fee": Decimal("Infinity")},
        {"monthly_fee": Decimal(-1)},
        {"monthly_goal": Decimal(-1)},
        {"monthly_goal": Decimal("1E+100000000")},
        {"monthly_fee": 1.5},
        {"monthly_goal": "2"},
        {"coupon_tax_pct": False},
    ],
)
def test_reject_invalid_assumptions(kwargs):
    with pytest.raises((ValueError, TypeError)):
        _run({"months": []}, **kwargs)


def _dated(entries, **kwargs):
    params = {
        "start_month": "2030-12",
        "end_month": "2031-02",
        "monthly_goal": Decimal("4.50"),
    }
    return apply_dated_costs(
        {"months": [_row("2030-12", "10.05"), _row("2031-02", "1.05", "40", "1000")]},
        entries=entries,
        **(params | kwargs),
    )


def _entry(day, kind, amount):
    return {"date": day, "kind": kind, "amount": Decimal(amount)}


def test_dated_reserve_is_separate_and_actual_costs_are_charged_once():
    entries = [
        _entry("2031-02-28", "tax", "2.75"),
        _entry("2030-12-01", "reserve", "2.75"),
        _entry("2031-01-15", "fee", "1.30"),
        _entry("2031-01-16", "fee", "1.30"),
        _entry("2031-01-15", "fee", "0.005"),
        _entry("2031-01-15", "reserve", "1.30"),
    ]
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.Emax = 1
        ctx.traps[Inexact] = ctx.traps[Rounded] = True
        ctx.clear_flags()
        report = _dated(entries)
        assert not any(ctx.flags.values())
    assert report == _dated(entries[::-1])
    assert set(report) == {
        "start_month",
        "end_month",
        "monthly_goal",
        "months",
        "totals",
    }
    dec, jan, feb = report["months"]
    assert dec["reserve"] == "2.75"
    assert dec["net_coupon"] == "10.05"
    assert dec["gap"] == "5.55"
    assert jan["fee"] == "2.605"
    assert jan["net_coupon"] == "-2.605"
    assert feb["tax"] == "2.75"
    assert feb["capital"] == "1040"
    assert feb["gap"] == "-6.20"
    assert report["totals"] == {
        "gross_coupon": "11.10",
        "tax": "2.75",
        "fee": "2.605",
        "reserve": "4.05",
        "net_coupon": "5.745",
        "capital": "1040",
        "goal": "13.50",
        "gap": "-7.755",
    }


def test_no_implied_costs_or_reserve_and_valid_leap_day():
    report = _dated([])
    assert report["totals"]["net_coupon"] == "11.10"
    for row in [*report["months"], report["totals"]]:
        assert row["tax"] == row["fee"] == row["reserve"] == "0"
    leap = _dated(
        [_entry("2032-02-29", "fee", "0.01")],
        start_month="2032-02",
        end_month="2032-02",
    )
    assert leap["totals"]["gap"] == "-4.51"


@pytest.mark.parametrize(
    "entries",
    [
        None,
        {},
        (),
        [None],
        [{}],
        [{"date": "2031-01-01", "amount": Decimal(1)}],
        [_entry("2031-01-01", "tax", 1) | {"extra": True}],
        [_entry("2031-01-01", "tax", 1) | {"amount": 1}],
        [_entry("2031-01-01", "tax", 1) | {"amount": "1"}],
        [_entry("2031-01-01", "tax", 1) | {"date": None}],
        [_entry("2031-02-29", "tax", 1)],
        [_entry("20310101", "tax", 1)],
        [_entry("2030-11-30", "tax", 1)],
        [_entry("2031-03-01", "tax", 1)],
        [_entry("2031-01-01", "charge", 1)],
        [_entry("2031-01-01", "reserve", -1)],
        [_entry("2031-01-01", "fee", "NaN")],
        [_entry("2031-01-01", "tax", 1), _entry("2031-01-01", "tax", "1.00")],
    ],
)
def test_invalid_or_duplicate_dated_costs(entries):
    with pytest.raises((TypeError, ValueError)):
        _dated(entries)
