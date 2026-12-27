"""Synthetic IZI get_paper exports. No live calls or private fixtures."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal, Inexact, localcontext
from hashlib import sha256

import pytest

from bond_intelligence.domain.bond_schedule import BondScheduleEventType
from bond_intelligence.domain.daily_market_session import PriceUnit
from bond_intelligence.infrastructure.market_data.izi_bundle import (
    MAX_BYTES,
    parse_izi_bundle,
)

RETRIEVED = datetime(2030, 1, 10, 15, tzinfo=UTC)


def _item(**overrides):
    return {
        "uid": "DEMO-A:moex",
        "name": "Synthetic A",
        "type": "bond",
        "currency": "RUR",
        "price_unit": "percent",
        "price": 98.625,
        "price_money": 986.25,
        "price_at_date": 98.25,
        "prices": {"2030-01-08": 98.25, "2030-01-07": None},
        "yield_to_maturity": 12.35,
        "facevalue": 1000,
        "maturity": "2031-01-10",
        "payments": {
            "coupons": {
                "past": [{"date": "2029-01-10", "coupon": 15, "facevalue": 1000}],
                "future": [
                    {"date": "2030-07-10", "coupon": 0, "facevalue": 1000},
                    {
                        "date": "2031-01-10",
                        "coupon": 12.345,
                        "facevalue": 1000,
                        "amortization": 1000,
                    },
                ],
            }
        },
        **overrides,
    }


def _bundle(*items, **overrides):
    return json.dumps(
        {"date": "2030-01-08", "count": len(items), "items": items, **overrides}
    ).encode()


def _parse(payload):
    return parse_izi_bundle(payload, retrieved_at=RETRIEVED)


def test_card_price_is_undated_and_separate_from_request():
    payload = _bundle(_item(), _item(uid="DEMO-B:moex", price_at_date=None))
    first, second = _parse(payload)
    assert (first.secid, second.secid) == ("DEMO-A", "DEMO-B")
    card = first.snapshot
    assert card.metadata == second.snapshot.metadata
    assert card.metadata.dataset_id == sha256(payload).hexdigest()
    assert card.metadata.retrieved_at == RETRIEVED
    assert card.metadata.source_id == "izi-invest"
    assert card.quote_date is None and card.metadata.data_date is None
    assert card.price_unit is PriceUnit.PERCENT_OF_NOMINAL
    assert card.price == Decimal("98.625")
    assert card.accrued_interest is None
    assert card.yield_to_maturity == Decimal("12.35")
    assert first.price_money == Decimal("986.25")
    assert first.request_date == date(2030, 1, 8)
    assert first.price_at_date == Decimal("98.25")
    assert first.prices == (
        (date(2030, 1, 7), None),
        (date(2030, 1, 8), Decimal("98.25")),
    )
    assert second.price_at_date is None


def test_future_cash_preserves_exact_amount_and_separate_principal():
    payload = _bundle(_item()).replace(b"12.345,", b"12.345678901234,")
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.traps[Inexact] = True
        (bond,) = _parse(payload)
    zero, coupon, repayment = bond.events
    assert zero.amount == Decimal(0)
    assert coupon.event_type is BondScheduleEventType.COUPON
    assert isinstance(coupon.amount, Decimal)
    assert coupon.amount == Decimal("12.345678901234")
    assert repayment.event_type is BondScheduleEventType.AMORTIZATION
    assert repayment.amount == Decimal(1000)
    assert coupon.event_date == repayment.event_date == bond.maturity
    assert coupon.metadata == repayment.metadata == bond.snapshot.metadata
    assert coupon.amount_currency == repayment.amount_currency == "RUR"
    assert coupon.secid == repayment.secid == bond.secid


@pytest.mark.parametrize(
    "overrides",
    [
        {"count": True},
        {"count": 2},
        {"date": "2030-01-11"},
        {"date": "20300108"},
        {"items": [None]},
    ],
)
def test_invalid_envelope(overrides):
    with pytest.raises(ValueError):
        _parse(_bundle(_item(), **overrides))


def test_duplicate_keys_duplicate_items_and_limits():
    payload = _bundle(_item())
    with pytest.raises(ValueError):
        parse_izi_bundle(payload, retrieved_at=RETRIEVED.replace(tzinfo=None))
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        _parse(payload.replace(b'"price":', b'"price": 25, "price":'))
    with pytest.raises(ValueError, match="Duplicate IZI security"):
        _parse(_bundle(_item(), _item(price=101, price_money=1010)))
    with pytest.raises(ValueError):
        _parse(payload.ljust(MAX_BYTES + 1))
    with pytest.raises(ValueError):
        _parse(_bundle(*(_item(uid=f"DEMO-{i}:moex") for i in range(11))))


@pytest.mark.parametrize(
    "change",
    [
        {"uid": "DEMO-A:elsewhere"},
        {"type": "share"},
        {"price_unit": "money"},
        {"price": None},
        {"price": True},
        {"price": "98.625"},
        {"LAST": 90},
        {"nominal": 2000},
        {"FACEUNIT": "USD"},
        {"price_at_date": 96},
        {"prices": {"2030-01-11": 90}},
        {"prices": []},
        {"facevalue": 0},
        {"payments": None},
        {"payments": {"coupons": {"future": []}}},
    ],
)
def test_bad_card_invalidates_whole_bundle(change):
    with pytest.raises((TypeError, ValueError)):
        _parse(_bundle(_item(uid="DEMO-B:moex"), _item(**change)))


@pytest.mark.parametrize(
    "change",
    [
        {"date": "2030-01-10"},
        {"date": "2031-01-11"},
        {"date": "2030-07-10"},
        {"date": "2030-12-10"},
        {"coupon": None},
        {"facevalue": 900},
        {"amortization": None},
        {"amortization": 0},
        {"amortization": 999.999999},
        {"amortization": 1001},
        {"unknown": 10},
    ],
)
def test_incomplete_or_conflicting_future_payment(change):
    item = _item()
    item["payments"]["coupons"]["future"][-1].update(change)
    with pytest.raises(ValueError):
        _parse(_bundle(item))


def test_principal_is_not_inferred_from_face_value():
    item = _item()
    rows = item["payments"]["coupons"]["future"]
    rows[-1].pop("amortization")
    with pytest.raises(ValueError):
        _parse(_bundle(item))
    rows[0]["amortization"] = 1000
    with pytest.raises(ValueError):
        _parse(_bundle(item))
