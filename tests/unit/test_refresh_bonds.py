"""Offline checks for scheduled refresh."""

import json
import sys
from datetime import date

import pytest

from examples import bond_data_collector as collector
from examples import refresh_bonds as app


def payload(name, columns, rows):
    return json.dumps({name: dict(columns=columns, data=rows)}).encode()


class Fake:
    def __init__(self, url, *, permission, **kwargs):
        assert permission.endpoint == url
        self.url = url

    def __call__(self, start):
        if "/history/" in self.url:
            return (
                b'{"history":{"columns":["SECID","BOARDID","TRADEDATE",'
                b'"CLOSE","VOLUME","VALUE","NUMTRADES"],"data":['
                b'["SYNTH","TQOB","2026-12-01",0,0,0,0]]},'
                b'"history.cursor":{"columns":["INDEX","TOTAL","PAGESIZE"],'
                b'"data":[[0,1,1]]}}'
            )
        if "securities.json" in self.url:
            board = "TQOB" if "TQOB" in self.url else "TQCB"
            return payload(
                "securities",
                ["SECID", "BOARDID"],
                [[f"A{start}", board]] if start < 2 else [],
            )
        block = self.url.split("iss.only=")[1].split(",")[0]
        columns, row = {
            "coupons": (
                ["coupondate", "value", "faceunit"],
                ["2027-01-03", 1.25, "RUB"],
            ),
            "amortizations": (["amortdate", "value"], ["2027-03-01", 100]),
            "offers": (["offerdate"], ["2027-02-01"]),
        }[block]
        return payload(block, columns, [] if start else [row])

    def fetch_current(self):
        return (
            b'{"securities":{"columns":["SECID","BOARDID"],'
            b'"data":[["SYNTH","TQOB"]]},'
            b'"marketdata":{"columns":["SECID","BOARDID","LAST"],'
            b'"data":[["SYNTH","TQOB",101.25]]}}'
        )


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for module in (app, collector):
        monkeypatch.setattr(module, "MoexIssTransport", Fake)
    monkeypatch.setattr(app, "sleep", lambda _: None)


TODAY = date(2026, 12, 13)


def test_discovery(tmp_path):
    path = app.refresh(tmp_path, TODAY, "fixture")
    report = json.loads(path.read_text())
    for board in app.BOARDS:
        assert report[board] == ["A0", "A1"]


def test_position(tmp_path):
    path = app.refresh(tmp_path, TODAY, "fixture", ("SYNTH", "TQOB", 3, "RUB"))
    report = json.loads(path.read_text())
    assert report["history"]["from_date"] == "2025-12-13"
    assert report["history"]["till_date"] == "2026-12-12"
    assert report["offers"] == ["2027-02-01"]
    assert [r["gross"] for r in report["payments"]] == ["3.75", "300"]
    assert "fixture" not in path.read_text()


def test_keep_previous(tmp_path):
    path = tmp_path / "TQOB-SYNTH.json"
    path.write_text("previous")
    with pytest.raises(ValueError, match="currency"):
        app.refresh(tmp_path, TODAY, "fixture", ("SYNTH", "TQOB", 3, "USD"))
    assert path.read_text() == "previous"


def test_repeat():
    with pytest.raises(ValueError, match="repeated"):
        tuple(
            app.pages(lambda _: payload("offers", ["date"], [["2027-01-02"]]), "offers")
        )


def test_denied(monkeypatch, tmp_path):
    monkeypatch.setattr(
        sys, "argv", ["refresh", "--root", str(tmp_path), "--confirm-live"]
    )
    monkeypatch.delenv("MOEX_ISS_PERMISSION_EVIDENCE", raising=False)
    with pytest.raises(SystemExit):
        app.main()
    assert not list(tmp_path.iterdir())


def test_cursor_stops_without_extra_request():
    def fetch(start):
        assert start == 0
        return (
            b'{"offers":{"columns":["offerdate"],"data":[["2027-01-03"]]},'
            b'"offers.cursor":{"columns":["INDEX","TOTAL","PAGESIZE"],'
            b'"data":[[0,1,1]]}}'
        )

    assert tuple(app.pages(fetch, "offers"))[0].rows[0]["OFFERDATE"] == "2027-01-03"


def test_invalid_block():
    with pytest.raises(ValueError):
        app.PROFILE.schedule_endpoint("SYNTH", "unknown")
