"""Synthetic payment calendar checks."""

import json
import subprocess
import sys
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from bond_intelligence.application.payment_calendar import payment_calendar
from bond_intelligence.domain import (
    BondScheduleEvent,
    BondScheduleEventType,
    SourceMetadata,
)

DAY = date(2027, 1, 1)
BASE = BondScheduleEvent(
    "A",
    BondScheduleEventType.COUPON,
    DAY,
    Decimal("1.23"),
    None,
    "RUB",
    SourceMetadata(
        "test",
        "schedule",
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        schema_version="1",
    ),
)


def test_calendar():
    events = [
        BASE,
        BASE,
        replace(BASE, event_type=BondScheduleEventType.OFFER, event_date=None),
        replace(BASE, secid="X"),
        replace(BASE, event_date=date(2026, 12, 31)),
        replace(BASE, event_type=BondScheduleEventType.AMORTIZATION, amount=Decimal(0)),
        replace(BASE, secid="B", amount=None, event_date=date(2027, 1, 2)),
    ]
    result = payment_calendar(events, {"A": 3, "B": 2}, DAY, date(2027, 1, 2))
    assert [r.gross for r in result] == [Decimal(0), Decimal("3.69"), None]
    assert result[1].event == BASE


@pytest.mark.parametrize("quantity", [True, 0, -1, 1.5])
def test_bad_quantity(quantity):
    with pytest.raises(ValueError):
        payment_calendar([BASE], {"A": quantity}, DAY, DAY)


def test_conflict():
    with pytest.raises(ValueError, match="conflicting"):
        payment_calendar([BASE, replace(BASE, amount=None)], {"A": 1}, DAY, DAY)


def test_period():
    with pytest.raises(ValueError, match="precedes"):
        payment_calendar([], {}, DAY, date(2026, 1, 1))


def test_file(tmp_path):
    source = tmp_path / "synthetic.json"
    source.write_text(
        '{"coupons":{"columns":["SECID","COUPONDATE","COUPONVALUE"],'
        '"data":[["A","2027-01-01",1.23]]}}',
        encoding="utf-8",
    )
    script = Path(__file__).resolve().parents[2] / "examples/payment_calendar.py"
    args = [
        sys.executable,
        str(script),
        str(source),
        "--position",
        "A",
        "3",
        "--start",
        str(DAY),
        "--end",
        str(DAY),
        "--currency",
        "RUB",
        "--retrieved-at",
        "2026-01-01T00:00:00Z",
        "--confirm-units",
    ]
    result = subprocess.run(args, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        dict(
            date=str(DAY),
            secid="A",
            units=3,
            kind="COUPON",
            gross="3.69",
            currency="RUB",
        )
    ]
