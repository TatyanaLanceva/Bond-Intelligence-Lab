import json
from datetime import date, datetime
from decimal import Inexact, Rounded, localcontext

import pytest

from bond_intelligence.infrastructure.market_data.izi_catalog import (
    MAX_BYTES,
    parse_catalog_cards,
)

REQUEST = date(2030, 3, 5)


def _card(**fields):
    return {"uid": "DEMO-BOND:moex", "type": "bond", **fields}


def _export(*cards, **fields):
    return json.dumps(
        {"date": REQUEST.isoformat(), "count": len(cards), "items": cards, **fields}
    ).encode()


def test_optional_card_fields_and_exact_decimal_values():
    payload = _export(
        _card(
            isin="XS0000000017",
            name="Synthetic bond",
            price_unit="percent",
            price=89.123456789012,
            price_at_date=90.12,
            yield_to_maturity=-1.42,
            currency="RUR",
            facevalue=1000,
            maturity="2032-04-04",
        )
    )
    with localcontext() as context:
        context.prec = 1
        context.traps[Inexact] = True
        context.traps[Rounded] = True
        assert parse_catalog_cards(payload, as_of=REQUEST) == {
            "DEMO-BOND": {
                "isin": "XS0000000017",
                "name": "Synthetic bond",
                "card_price_pct": "89.123456789012",
                "price_at_date_pct": "90.12",
                "provider_ytm_pct": "-1.42",
                "currency": "RUR",
                "nominal": "1000",
                "maturity": "2032-04-04",
                "request_date": "2030-03-05",
            }
        }


def test_sparse_card_does_not_infer_prices_currency_or_maturity():
    payload = _export(_card(price=None, coupon_perc=15, price_money=100))
    result = parse_catalog_cards(payload, as_of=REQUEST)
    assert result == {
        "DEMO-BOND": {
            "isin": None,
            "name": None,
            "card_price_pct": None,
            "price_at_date_pct": None,
            "provider_ytm_pct": None,
            "currency": None,
            "nominal": None,
            "maturity": None,
            "request_date": "2030-03-05",
        }
    }


def test_empty_bundle_and_maximum_batch_size():
    assert parse_catalog_cards(_export(), as_of=REQUEST) == {}
    cards = [_card(uid=f"DEMO-{index}:moex") for index in range(10)]
    assert len(parse_catalog_cards(_export(*cards), as_of=REQUEST)) == 10
    with pytest.raises(ValueError):
        parse_catalog_cards(_export(*cards, _card()), as_of=REQUEST)


@pytest.mark.parametrize(
    "fields",
    [
        {"uid": " demo:moex"},
        {"uid": "demo:moex"},
        {"uid": "DEMO:elsewhere"},
        {"uid": "DEMO"},
        {"type": "share"},
        {"isin": "XS0000000016"},
        {"isin": ""},
        {"currency": "rur"},
        {"maturity": "2030-02-29"},
        {"price": 100},
        {"price_at_date": 100, "price_unit": "money"},
        {"price": "99.25", "price_unit": "percent"},
        {"price_at_date": True, "price_unit": "percent"},
        {"price": -1, "price_unit": "percent"},
        {"yield_to_maturity": float("inf")},
        {"yield_to_maturity": -1e-13},
        {"facevalue": 0},
    ],
)
def test_rejects_bad_card_fields(fields):
    with pytest.raises((TypeError, ValueError)):
        parse_catalog_cards(_export(_card(**fields)), as_of=REQUEST)


@pytest.mark.parametrize(
    "payload",
    [
        _export(_card(), _card()),
        _export(_card(), date="2030-03-04"),
        _export(_card(), count=True),
        _export(_card(), count=2),
        _export(_card(), items={}),
        _export("DEMO-BOND:moex"),
        b'{"date":"2030-03-05","count":1,"count":0,"items":[]}',
    ],
)
def test_rejects_invalid_bundle(payload):
    with pytest.raises(ValueError):
        parse_catalog_cards(payload, as_of=REQUEST)


def test_date_and_input_bytes_contract():
    payload = _export()
    with pytest.raises(TypeError):
        parse_catalog_cards(payload.decode(), as_of=REQUEST)
    with pytest.raises(TypeError):
        parse_catalog_cards(payload, as_of=datetime(2030, 3, 5))
    with pytest.raises(ValueError):
        parse_catalog_cards(payload + b" " * MAX_BYTES, as_of=REQUEST)
