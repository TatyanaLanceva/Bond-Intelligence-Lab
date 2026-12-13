"""Only the committed, artificial portfolio and generated variants."""

import json
from datetime import datetime
from decimal import Decimal, Inexact, localcontext
from pathlib import Path

import pytest

from bond_intelligence.application.izi_portfolio import build_portfolio_report
from bond_intelligence.interfaces.izi_portfolio import main

DEMO = Path(__file__).parents[2] / "examples" / "synthetic_portfolio"
STAMP = "2030-01-03T11:00:00+03:00"


def _file(name):
    return str(DEMO / f"{name}.json")


def _read(name):
    return json.loads(Path(_file(name)).read_bytes())


def _pack(obj):
    return json.dumps(obj).encode()


@pytest.fixture
def bundle():
    return [_read(name) for name in ("portfolio", "cards", "window-a", "window-b")]


def _report(bundle, **kwargs):
    portfolio, cards, *windows = bundle
    return build_portfolio_report(
        _pack(portfolio),
        card_files=(_pack(cards),),
        event_files=tuple(map(_pack, windows)),
        retrieved_at=datetime.fromisoformat(STAMP),
        **kwargs,
    )


def test_whole_export_and_split_windows_match(bundle):
    split = _report(bundle, ladder=(2031, 2032))
    assert split["units"] == 3 and split["position_count"] == 1
    assert split["dirty_value"] == "599.4" and split["accrued"] == "3.6"
    assert split["different_months"] == split["different_dates"] == 1
    assert split["unmatched_principal"] == "0"
    assert split["undetermined_coupons"] == 0
    assert split["calendar"]["coupon"] == "57.75"
    assert split["calendar"]["amortization"] == "150"
    assert split["calendar"]["redemption"] == "450"
    assert split["calendar"]["months"][0]["month"] == "2031-03"
    coupon = next(p for p in split["calendar"]["payments"] if p["category"] == "coupon")
    assert coupon["date"] == "2031-03-01" and coupon["portfolio_date"] == "2031-02-28"
    assert split["scenario"] is None
    distribution = split["distribution"]
    assert distribution["principal"] == "600"
    assert distribution["years"][0]["share_pct"] == "25"
    months = distribution["years"][0]["months"]
    assert len(months) == 12 and months[2]["share_pct"] == "100"
    assert months[0]["coupon"] == "0"
    assert _report([*bundle[:2], *reversed(bundle[2:])], ladder=(2031, 2032)) == split
    block = bundle[0]["events_future"]
    block.pop("shown")
    block["items"] = [row for w in bundle[2:] for row in w["events_future"]["items"]]
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.traps[Inexact] = True
        full = _report(bundle[:2], ladder=(2031, 2032))
    assert split["calendar"] == full["calendar"]
    assert split["distribution"] == full["distribution"]


def test_unconfirmed_capital_and_placeholder_are_not_planned_income(bundle):
    header = bundle[0]["events_future"]
    window = bundle[3]["events_future"]
    event = window["items"][0]
    event.pop("v_pc")
    event.pop("s_pc")
    window.update(count=1, totals={}, items=[event])
    header.update(count=3, totals={"coupons": 30.75, "amortizations": 150})
    rows = bundle[1]["items"][0]["payments"]["coupons"]["future"]
    rows[1].update(coupon=0, facevalue=200)
    rows.append({"date": "2031-08-03", "facevalue": 150, "coupon": 2})
    report = _report(bundle)
    assert report["undetermined_coupons"] == 1
    assert report["unmatched_principal"] == report["excluded_principal"] == "450"
    assert report["excluded_coupons"] == "6"
    assert report["calendar"]["coupon"] == "30.75"
    assert len(report["calendar"]["payments"]) == 2
    assert report["positions"][0]["inconsistent_face_dates"] == ["2032-03-01"]
    rows[1].pop("amortization")
    result = _report(bundle)
    assert result["unmatched_principal"] == "450"
    assert result["excluded_principal"] == "0"


@pytest.mark.parametrize(
    "change",
    [
        {"cnt": 2},
        {"s_pc": 10.25},
        {"type": "offer"},
        {"event": "offers"},
        {"future": False},
        {"currency": "USD"},
        {"nalog_pc": 1},
        {"uid": "X:moex"},
        {"v_pc": None},
        {"date": "2030-01-03"},
    ],
)
def test_inconsistent_portfolio_event(bundle, change):
    bundle[2]["events_future"]["items"][0].update(change)
    with pytest.raises(ValueError):
        _report(bundle)


@pytest.mark.parametrize(
    "case",
    [
        "no-windows",
        "short",
        "overlap",
        "control",
        "sample",
        "amount",
        "day",
        "ambiguous",
        "early",
        "maturity",
        "overpay",
        "same-id",
        "currency",
        "other-date",
        "other-kind",
        "bad-marker",
        "missing-card",
        "conditional",
        "window-total",
        "inconsistent-date",
    ],
)
def test_fail_closed(bundle, case):
    header, cards, a, b = bundle
    card = cards["items"][0]
    rows = card["payments"]["coupons"]["future"]
    match case:
        case "no-windows":
            del bundle[2:]
        case "short":
            bundle.pop()
        case "overlap":
            bundle.append(a)
        case "control":
            header["events_future"]["totals"]["coupons"] = 59
        case "sample":
            header["events_future"]["items"][0]["date"] = "2031-02-27"
        case "amount":
            rows[1]["coupon"] = 8
        case "day":
            rows[0]["date"] = "2031-03-02"
        case "ambiguous":
            rows.append({"date": "2031-02-28", "facevalue": 200, "coupon": 10.25})
        case "early":
            rows[0]["amortization"] = 200
            rows[1].pop("amortization")
        case "maturity":
            card["maturity"] = "2031-02-27"
        case "overpay":
            rows[1]["amortization"] = 151
        case "same-id":
            cards["items"].append(card)
            cards["count"] = 2
        case "currency":
            card["currency"] = "USD"
        case "other-date":
            cards["date"] = "2030-01-02"
        case "other-kind":
            card["type"] = "share"
        case "bad-marker":
            a.pop("synthetic")
        case "missing-card":
            cards["items"] = []
        case "conditional":
            rows[0]["offer"] = 200
        case "window-total":
            b["events_future"]["totals"]["coupons"] = 234
        case "inconsistent-date":
            a["summary"] = {"date": "2029-01-03", "currency": "RUB"}
    with pytest.raises(ValueError):
        _report(bundle)


def test_ladder_and_scenario_bounds(bundle):
    for years in ((2030, 2031), (2033, 2032), (2031, 2131)):
        with pytest.raises(ValueError):
            _report(bundle, ladder=years)
    scenario = {
        "start_month": "2031-01",
        "end_month": "2031-12",
        "monthly_goal": Decimal(0),
        "monthly_fee": Decimal(1),
        "coupon_tax_pct": Decimal(10),
    }
    projected = _report(bundle, scenario=scenario)["scenario"]
    assert projected["totals"]["net_coupon"] == "15.67"
    for start, end in (("2030-01", "2030-12"), ("2031-12", "2032-04")):
        with pytest.raises(ValueError):
            _report(
                bundle, scenario=scenario | {"start_month": start, "end_month": end}
            )


def test_cli_preserves_privacy_and_creates_html_once(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    args = [
        _file("portfolio"),
        "--cards",
        _file("cards"),
        "--windows",
        _file("window-a"),
        _file("window-b"),
        "--retrieved-at",
        STAMP,
        "--scenario",
        _file("scenario"),
        "--ladder",
        "2031",
        "2032",
    ]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["scenario"]["totals"]["gap"] == "2.75"
    assert result["scenario"]["totals"]["reserve"] == "3"
    path = Path("reports/test.html")
    args += ["--html", str(path)]
    assert main(args) == 0
    assert not capsys.readouterr().out
    html = path.read_text(encoding="utf-8")
    assert "СИНТЕТИЧЕСКИЙ ПРИМЕР" in html and "Равномерность" in html
    assert "DEMO-A" in html and "DEMO-B" not in html
    assert "В резерв" in html and "2031-03" in html and "https:" not in html
    with pytest.raises(SystemExit):
        main(args)
    assert path.read_text(encoding="utf-8") == html
    secret = Path("private-budget.json")
    for content in ('{"secret": 1}', '{"secret":1,"secret":1}'):
        secret.write_text(content, encoding="utf-8")
        with pytest.raises(SystemExit):
            main([str(secret), *args[1:]])
        output = capsys.readouterr()
        assert "secret" not in output.err and "private-budget" not in output.err
        assert not output.out
