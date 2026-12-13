"""Synthetic exports exercise the IZI adapter, calendar and price research."""

import json
from pathlib import Path

import pytest

from bond_intelligence.interfaces.izi_report import main

ARGS = ["demo.json", "--retrieved-at", "2030-01-03T11:30:00+03:00"]
SPLITS = ["--train-end", "2028-12-31", "--validation-end", "2029-12-31"]


def test_synthetic_example_is_labelled(tmp_path, monkeypatch):
    example = Path(__file__).parents[2] / "examples" / "synthetic_izi.json"
    monkeypatch.chdir(tmp_path)
    report = Path("reports/demo.html")
    args = [str(example), *ARGS[1:], *SPLITS, "--html", str(report)]
    assert main(args) == 0
    assert "СИНТЕТИЧЕСКИЙ ПРИМЕР" in report.read_text(encoding="utf-8")


def _card(uid, currency):
    return {
        "type": "bond",
        "uid": uid,
        "currency": currency,
        "price": 99.15,
        "price_unit": "percent",
        "price_at_date": 99.01,
        "prices": {
            "2028-12-29": 96,
            "2028-12-30": 97,
            "2029-01-03": 98,
            "2030-01-02": 99.01,
        },
        "facevalue": 500,
        "maturity": "2032-01-31",
        "payments": {
            "coupons": {
                "future": [
                    {
                        "date": "2030-06-30",
                        "coupon": 10.15,
                        "facevalue": 500,
                        "amortization": 100,
                    },
                    {
                        "date": "2032-01-31",
                        "coupon": 8.12,
                        "facevalue": 500,
                        "amortization": 400,
                    },
                ],
            },
        },
    }


@pytest.fixture
def export(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    items = [_card("DEMO-A:moex", "RUR"), _card("DEMO-B:moex", "USD")]
    payload = {"date": "2030-01-02", "count": 2, "items": items}
    Path("demo.json").write_text(json.dumps(payload), encoding="utf-8")
    return payload


def test_source_calendar_and_research(export, capsys):
    assert main(ARGS + SPLITS) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["kind"] == "izi" and report["scenario"] == "one_bond_each"
    assert [g["currency"] for g in report["currencies"]] == ["RUR", "USD"]
    for group in report["currencies"]:
        assert "dirty_value" not in group
        assert group["coupon"] == "18.27"
        assert group["amortization"] == "100"
        assert group["redemption"] == "400"
        assert len(group["payments"]) == 4
        assert group["years"][0]["year"] == "2030"
        assert group["years"][0]["coupon"] == "10.15"
        (p,) = group["positions"]
        assert p["card_price_pct"] == "99.15"
        assert p["price_at_date_pct"] == "99.01"
        assert p["provider_ytm_pct"] is None
        assert p["backtest"]["test"]["mean_change_mae"] == "0.01"
        assert p["backtest"]["test"]["naive_mae"] == "1.01"
        assert p["backtest"]["test"]["unknown_status_pairs"] == 1


def test_standalone_html_and_no_overwrite(export, capsys):
    path = Path("reports/izi.html")
    args = ARGS + SPLITS + ["--html", str(path)]
    assert main(args) == 0
    assert capsys.readouterr().out == ""
    html = path.read_text(encoding="utf-8")
    assert "IZI Invest" in html and "По одной бумаге" in html
    assert "99,01" in html and "99,15" in html
    assert "Ошибка прогноза" in html and "0,0100" in html
    assert "Процентный риск" not in html and "https:" not in html
    assert "По годам" in html
    with pytest.raises(SystemExit):
        main(args)
    assert path.read_text(encoding="utf-8") == html


def test_history_optional_and_no_estimates_for_invalid_inputs(export, capsys):
    for item in export["items"]:
        del item["prices"]
    path = Path("demo.json")
    path.write_text(json.dumps(export), encoding="utf-8")
    assert main(ARGS) == 0
    result = json.loads(capsys.readouterr().out)
    assert "backtest" not in result["currencies"][0]["positions"][0]
    for cutoffs in (SPLITS, SPLITS[:2]):
        with pytest.raises(SystemExit):
            main(ARGS + cutoffs)
    path.write_bytes(b'{"private": 1, "private": 2}')
    with pytest.raises(SystemExit):
        main(ARGS + ["--html", "reports/bad.html"])
    captured = capsys.readouterr()
    assert "private" not in captured.err
    assert captured.out == "" and not Path("reports").exists()
