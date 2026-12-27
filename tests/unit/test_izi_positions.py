"""Synthetic IZI portfolio controls and position reconciliation."""

import json
from datetime import date
from decimal import Decimal, Inexact, Rounded, localcontext
from hashlib import sha256

import pytest

from bond_intelligence.infrastructure.market_data.izi_positions import (
    MAX_BYTES,
    Holding,
    parse_positions,
)


@pytest.fixture
def export():
    return {
        "summary": {"date": "2030-01-03", "currency": "RUR"},
        "positions": {
            "count": 3,
            "by_type": {"bond": 1491, "etf": 10},
            "items": [
                {
                    "type": "bond",
                    "uid": "DEMO-A:moex",
                    "cnt": 10,
                    "price_pc": 98.1,
                    "summa": 991,
                    "raw_price": 98.1,
                    "facevalue": 100,
                    "nkd_pc": 1,
                    "nkd": 1,
                },
                {"type": "etf", "uid": "FUND:moex", "summa": 10},
                {
                    "type": "bond",
                    "uid": "DEMO-B:moex",
                    "cnt": 2,
                    "price_pc": 250,
                    "summa": 500,
                    "raw_price": 125,
                    "facevalue": 200,
                    "nkd_pc": 0,
                },
            ],
        },
        "reference": {
            "papers": {
                "DEMO-A:moex": {"type": "bond", "currency": "RUR"},
                "DEMO-B:moex": {"type": "bond", "currency": "RUR"},
            },
        },
        "events_future": {
            "count": 7,
            "shown": 1,
            "totals": {"coupons": 10.37, "amortizations": 1400},
            "items": [{"type": "coupon", "s_pc": 1.15}],
        },
        "synthetic": True,
    }


def _encode(data):
    return json.dumps(data).encode()


def test_bonds_keep_per_unit_amounts_and_portfolio_control_totals(export):
    payload = _encode(export)
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.Emax = 1
        ctx.traps[Inexact] = ctx.traps[Rounded] = True
        snapshot = parse_positions(payload)
    assert snapshot.as_of == date(2030, 1, 3)
    assert snapshot.currency == "RUR"
    assert snapshot.synthetic
    assert snapshot.digest == sha256(payload).hexdigest()
    a, b = snapshot.positions
    assert a == Holding(
        "DEMO-A:moex", 10, Decimal(100), Decimal("98.1"), Decimal(1), Decimal(991)
    )
    assert b.accrued == 0 and b.dirty_value == 500
    assert snapshot.event_count == 7
    assert snapshot.coupon_total == Decimal("10.37")
    assert snapshot.principal_total == 1400


def test_zero_category_convention_only_for_totals(export):
    export.pop("synthetic")
    export["events_future"]["totals"].pop("coupons")
    result = parse_positions(_encode(export))
    assert not result.synthetic
    assert result.coupon_total == 0
    export["positions"]["items"][2].pop("nkd_pc")
    with pytest.raises(ValueError):
        parse_positions(_encode(export))


@pytest.mark.parametrize(
    "change",
    [
        {"cnt": 0},
        {"cnt": -1},
        {"cnt": True},
        {"cnt": 1.25, "summa": 123.875},
        {"cnt": "10"},
        {"cnt": 10**12},
        {"nkd_pc": 0},
        {"nkd_pc": -1, "nkd": -1},
        {"nkd": 1.01},
        {"raw_price": 98.10000001},
        {"price_pc": 98.1001},
        {"facevalue": 110},
        {"summa": 991.006},
        {"summa": None},
        {"curs": 0.9},
        {"curs": True},
        {"currency": "USD"},
        {"type": "share"},
        {"uid": "DEMO-B:moex"},
        {"uid": "unknown:moex"},
    ],
)
def test_inconsistent_holding_rejected(export, change):
    export["positions"]["items"][0].update(change)
    with pytest.raises((TypeError, ValueError)):
        parse_positions(_encode(export))


@pytest.mark.parametrize("difference", [0.005, -0.005])
def test_half_cent_limit_for_individual_position(export, difference):
    export["positions"]["items"][0]["summa"] += difference
    export["positions"]["by_type"]["bond"] += difference
    assert len(parse_positions(_encode(export)).positions) == 2


@pytest.mark.parametrize(
    ("path", "replacement"),
    [
        ("summary.date", "20300103"),
        ("summary.currency", "rur"),
        ("synthetic", 1),
        ("positions.count", 2),
        ("positions.count", 3.0),
        ("positions.by_type.bond", 1491.006),
        ("positions.by_type.bond", 1501),
        ("positions.items", None),
        ("reference.papers.DEMO-A:moex.type", "etf"),
        ("reference.papers.DEMO-A:moex.currency", "USD"),
        ("reference.papers", {}),
        ("events_future.count", True),
        ("events_future.count", -1),
        ("events_future.totals", None),
        ("events_future.totals.coupons", None),
        ("events_future.totals.amortizations", -10),
        ("events_future.totals.coupons", 1e-13),
    ],
)
def test_invalid_controls_rejected(export, path, replacement):
    target = export
    *keys, key = path.split(".")
    for part in keys:
        target = target[part]
    target[key] = replacement
    with pytest.raises((TypeError, ValueError)):
        parse_positions(_encode(export))


def test_duplicate_ignored_security_still_rejected(export):
    positions = export["positions"]
    positions["items"].append(positions["items"][1])
    positions["count"] += 1
    with pytest.raises(ValueError):
        parse_positions(_encode(export))


def test_limits_duplicate_keys_and_invalid_dates_redacted(export):
    export["summary"]["date"] = "PRIVATE"
    for payload in [
        b"X" * (MAX_BYTES + 1),
        b'{"PRIVATE": 1, "PRIVATE": 2}',
        b'{"value": NaN}',
        _encode(export),
    ]:
        with pytest.raises(ValueError) as exc:
            parse_positions(payload)
        assert "PRIVATE" not in str(exc.value)
