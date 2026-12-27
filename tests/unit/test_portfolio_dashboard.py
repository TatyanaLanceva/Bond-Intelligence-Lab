"""Synthetic IZI portfolio dashboard checks."""

from decimal import Decimal, Inexact, localcontext

import pytest

from bond_intelligence.application.cash_scenario import apply_cash_scenario
from bond_intelligence.interfaces.portfolio_dashboard import render_portfolio


@pytest.fixture
def report():
    amounts = {"coupon": "35", "amortization": "130", "redemption": "700"}
    return {
        "as_of": "2030-01-01",
        "synthetic": True,
        "currency": "RUB",
        "position_count": 1,
        "units": 2,
        "dirty_value": "1020.115",
        "accrued": "15.5",
        "outstanding": "1000",
        "unmatched_principal": "170",
        "event_count": 4,
        "undetermined_coupons": 1,
        "different_dates": 2,
        "excluded_coupons": "9.45",
        "excluded_principal": "135",
        "positions": [
            {
                "secid": "DEMO",
                "quantity": 2,
                "maturity": "2030-02-15",
                "dirty_value": "1020.115",
                "accrued": "15.5",
                "unmatched_principal": "170",
                "undetermined_coupons": 1,
                "excluded_events": 2,
            }
        ],
        "calendar": {
            **amounts,
            "years": [{"year": "2030", **amounts}],
            "months": [{"month": "2030-02", **amounts}],
            "payments": [
                {
                    "date": "2030-02-15",
                    "secid": "DEMO",
                    "amount": amount,
                    "category": key,
                }
                for key, amount in amounts.items()
            ],
        },
        "scenario": None,
    }


def test_dates_coverage_and_separate_categories(report):
    html = render_portfolio(report)
    for snippet in (
        "СИНТЕТИЧЕСКИЙ ПРИМЕР",
        "01.01.2030",
        "RUB",
        "DEMO",
        "15.02.2030",
        "Поступления по годам",
        "Амортизация",
        "Погашение",
        "Купоны",
        "2030-02",
        "Даты расходятся у 2",
        "нулевой или неизвестной суммой — 1",
        "возврата 170,00",
        "9,45",
        "135,00",
        "до налогов и комиссий",
    ):
        assert snippet in html
    assert "Сценарий дохода" not in html


def test_scenario_with_shortfall_and_empty_month(report):
    report["scenario"] = apply_cash_scenario(
        report["calendar"],
        start_month="2030-01",
        end_month="2030-02",
        coupon_tax_pct=Decimal("10.625"),
        monthly_fee=Decimal("2"),
        monthly_goal=Decimal("50"),
    )
    html = render_portfolio(report)
    assert "10,625 %" in html and "2030-01 — 2030-02" in html
    assert "Остаток купонов" in html and "<strong>27,28</strong>" in html
    assert "<strong>-72,72</strong>" in html
    assert "Особенности ИИС" in html and "Возврат капитала цель не покрывает" in html


def test_empty_calendar(report):
    report["calendar"].update(
        months=[], years=[], payments=[], coupon="0", amortization="0", redemption="0"
    )
    report.update(different_dates=0, excluded_coupons="0", excluded_principal="0")
    html = render_portfolio(report)
    assert "Нет сопоставленных выплат" in html
    assert "Даты расходятся" not in html
    assert "дополнительные купоны" not in html


def test_private_offline_html_escapes_all_source_text(report):
    report["synthetic"] = False
    report["currency"] = report["positions"][0]["secid"] = "<script>unsafe</script>"
    report["calendar"]["payments"][0]["secid"] = "<img onerror=alert()>"
    html = render_portfolio(report)
    assert "Личные данные" in html
    assert html.count("&lt;script&gt;unsafe&lt;/script&gt;") == 2
    assert "&lt;img onerror=alert()&gt;" in html
    assert "default-src 'none'" in html and "https:" not in html
    assert "<script" not in html and "<img" not in html


def test_rounding_is_isolated_and_finite(report):
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.traps[Inexact] = True
        assert "1\u202f020,12" in render_portfolio(report)
    report["dirty_value"] = "Infinity"
    with pytest.raises(ValueError):
        render_portfolio(report)
