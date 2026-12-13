"""Synthetic dashboard tests without network, browser or filesystem access."""

from decimal import ROUND_UP, Inexact, localcontext

import pytest

from bond_intelligence.interfaces.planning_dashboard import render_dashboard


def _group(currency: str, secid: str) -> dict:
    return {
        "currency": currency,
        "dirty_value": "1020.115",
        "shocked_value": "1000.885",
        "coupon": "35",
        "amortization": "250",
        "redemption": "750",
        "positions": [
            {
                "secid": secid,
                "quantity": 1,
                "dirty_value": "1020.115",
                "shocked_value": "1000.885",
                "maturity": "2028-07-12",
                "weight_pct": "100",
                "yield_pct": "1.6",
                "modified_duration": "1.2",
                "convexity": "2.7",
            }
        ],
        "months": [
            {
                "month": "2028-01",
                "coupon": "35",
                "amortization": "250",
                "redemption": "0",
            },
            {
                "month": "2028-07",
                "coupon": "0",
                "amortization": "0",
                "redemption": "750",
            },
        ],
        "payments": [
            {
                "date": "2028-01-03",
                "secid": secid,
                "category": "coupon",
                "amount": "35",
            },
            {
                "date": "2028-01-25",
                "secid": secid,
                "category": "amortization",
                "amount": "250",
            },
            {
                "date": "2028-07-12",
                "secid": secid,
                "category": "redemption",
                "amount": "750",
            },
        ],
    }


def _report() -> dict:
    return {
        "kind": "synthetic",
        "settlement": "2027-01-01",
        "shock_bps": 125,
        "currencies": [_group("RUB", "MOCK01"), _group("EUR", "MOCK02")],
    }


def test_dashboard_separates_currencies_and_marks_source():
    report = _report()
    html = render_dashboard(report)
    assert "СИНТЕТИЧЕСКИЙ ПРИМЕР" in html
    assert "01.01.2027" in html and "+125 б. п." in html
    assert 'type="radio"' in html and html.count(" checked>") == 1
    assert html.count("<section") == 2
    rub, eur = html.split('<label for="c1">EUR</label>')
    assert "MOCK01" in rub and "MOCK02" not in rub
    assert "MOCK02" in eur and "MOCK01" not in eur
    assert "Погашение" in rub and "Амортизация" in eur and "Купоны" in eur
    assert "25.01.2028" in rub and "03.01.2028" in rub
    assert "<strong>285,00</strong>" in rub
    assert "width:33.3333%" in rub and "width:100.0000%" in rub
    report["kind"] = "local"
    local = render_dashboard(report)
    assert "Локальный сценарий" in local and "СИНТЕТИЧЕСКИЙ" not in local


def test_dashboard_escapes_text_and_has_no_external_resources():
    report = _report()
    report["currencies"] = [_group("<script>", '</td><img src="bad">')]
    html = render_dashboard(report)
    assert "<img" not in html and "<script" not in html
    assert "&lt;script&gt;" in html and "&lt;/td&gt;&lt;img" in html
    assert "default-src 'none'" in html and "https:" not in html


def test_rounding_is_isolated_from_callers_decimal_context():
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.rounding = ROUND_UP
        ctx.traps[Inexact] = True
        html = render_dashboard(_report())
        assert ctx.prec == 2
    assert "1\u202f020,12" in html and "1\u202f000,88" in html


@pytest.mark.parametrize("value", ["NaN", "Infinity"])
def test_non_finite_values_are_rejected(value):
    report = _report()
    report["currencies"][0]["coupon"] = value
    with pytest.raises(ValueError, match="Non-finite"):
        render_dashboard(report)
