"""Offline date, archive, safety and rendering checks. No external requests."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from bond_intelligence.application.bond_price_monitor import (
    _limits,
    _previous,
    price_observation,
)
from bond_intelligence.domain import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_mapper import (
    MappingContext,
    map_daily_market_session,
)
from examples import board_quote_pilot as board_pilot
from examples import bond_price_monitor as monitor
from examples import collect_price_limits as collect
from examples.bond_price_view import render_html
from tests.unit.test_analyze_bond_archives import _pair, _read, _write_fixture
from tests.unit.test_board_quote_pilot import NOW, _session_payload
from tests.unit.test_bond_data_collector import (
    current_quote_payload,
    history_page,
    request,
)

DAY = NOW.date()
PRIOR = DAY - timedelta(days=3)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return NOW.astimezone(tz)

    monkeypatch.setattr(monitor, "datetime", Clock)
    monkeypatch.setattr(board_pilot, "datetime", Clock)


@pytest.mark.parametrize(
    ("raw", "earlier", "applicable", "expected"),
    [
        (PRIOR.isoformat(), PRIOR, True, "MATCH"),
        (PRIOR.isoformat(), PRIOR - timedelta(days=1), True, "MISSING"),
        (PRIOR.isoformat(), PRIOR + timedelta(days=1), True, "CONFLICT"),
        (PRIOR.isoformat(), None, True, "MISSING"),
        (PRIOR.isoformat(), PRIOR, False, "UNCONFIRMED"),
        (None, PRIOR, True, "UNCONFIRMED"),
        ("0000-00-00", PRIOR, True, "CONFLICT"),
        (DAY.isoformat(), PRIOR, True, "CONFLICT"),
    ],
)
def test_no_calendar_day_or_nearest_price_substitution(
    raw, earlier, applicable, expected
):
    value, status = _previous(raw, DAY, earlier, applicable)
    assert status == expected
    if status == "MATCH":
        assert value == earlier.isoformat()


def _observation(**fields):
    blocks = json.loads(_session_payload(), parse_float=Decimal)
    block = blocks["marketdata"]
    market = dict(zip(block["columns"], block["data"][0], strict=True))
    current = {
        "secid": market["SECID"],
        "boardid": market["BOARDID"],
        "retrieved_at": NOW.isoformat(),
        "marketdata": {**market, **fields},
    }
    return price_observation(
        secid=current["secid"],
        boardid=current["boardid"],
        day=DAY,
        now=NOW,
        current=current,
    )


def test_dated_limits_require_session_and_distinguish_zero_and_null():
    row = _observation(TRADEDATE=DAY.isoformat())
    assert row["day_low"] == row["snapshot_low"] is not None
    assert row["day_source"] == "marketdata"
    assert row["executable_price"] is False and row["freshness"] == "UNKNOWN"
    assert (
        _observation(TRADEDATE=DAY.isoformat(), TRADINGSESSION=None)["day_low"] is None
    )
    assert _observation(TRADEDATE=DAY.isoformat(), NUMTRADES=0)["day_low"] is None
    missing = _observation(TRADEDATE=DAY.isoformat(), LOW=None)
    assert missing["day_low"] is None and missing["day_high"] is not None
    assert missing["last"] is not None and missing["offer"] is None


def test_previous_low_from_exact_date_does_not_skip_an_empty_session():
    table = json.loads(_session_payload(), parse_float=Decimal)["marketdata"]
    fields = dict(zip(table["columns"], table["data"][0], strict=True))
    context = MappingContext(
        metadata=SourceMetadata("test", "history", NOW, schema_version="test")
    )
    earlier = map_daily_market_session(
        {**fields, "TRADEDATE": PRIOR.isoformat()}, context=context
    )
    blank = map_daily_market_session(
        {**fields, "TRADEDATE": DAY.isoformat(), "LOW": None}, context=context
    )
    key = dict(secid=earlier.secid, boardid=earlier.boardid)
    meta = dict(**key, retrieved_at=NOW.isoformat())
    current = {
        **meta,
        "marketdata": {**fields, "TRADEDATE": DAY.isoformat()},
        "securities": {"PREVDATE": PRIOR.isoformat()},
    }
    kwargs = dict(
        **key,
        day=DAY,
        now=NOW,
        current=current,
        history=meta,
        sessions=(blank, earlier),
    )
    row = price_observation(**kwargs)
    assert row["previous_status"] == "MATCH"
    assert row["previous_low"] == str(earlier.low_price)
    assert row["day_source"] == "history" and row["day_low"] is None
    assert row["snapshot_low"] is not None
    current["securities"]["PREVDATE"] = (DAY - timedelta(days=1)).isoformat()
    row = price_observation(**kwargs)
    assert row["previous_status"] == "MISSING" and row["previous_low"] is None
    assert row["earlier_low"] == str(earlier.low_price)
    current["marketdata_matched"] = False
    assert price_observation(**kwargs)["previous_status"] == "UNCONFIRMED"


@pytest.mark.parametrize("value", [False, {}, "NaN", "Infinity", "", "1_2", -1, 0])
def test_bad_limit_is_never_an_order_price(value):
    warnings = []
    assert _limits(value, None, None, warnings, "LOW") == (None, None)
    assert warnings


def test_inverted_pair_is_quarantined():
    warnings = []
    assert _limits(Decimal(2), Decimal(1), None, warnings, "LOW") == (None, None)
    assert warnings


@pytest.mark.parametrize(
    ("raw", "status"),
    [
        (None, "UNDATED"),
        ("0000-00-00", "INVALID_DATE"),
        (PRIOR.isoformat(), "DIFFERENT_DATE"),
    ],
)
def test_no_day_assignment_from_clocks(raw, status):
    row = _observation(TRADEDATE=raw, SYSTIME=NOW.isoformat(), TIME=Decimal("0"))
    assert row["snapshot_status"] == status
    assert row["day_low"] is None and row["snapshot_low"] is not None
    json.dumps(row)


def test_date_boundary_is_moscow_and_future_snapshot_cannot_supply_low():
    received = datetime.combine(DAY, datetime.min.time(), timezone.utc) - timedelta(
        hours=2
    )
    item = request()
    quote = {
        "secid": item.secid,
        "boardid": item.boardid,
        "marketdata": {"TRADEDATE": DAY.isoformat()},
        "retrieved_at": received.isoformat(),
    }
    kwargs = dict(secid=item.secid, boardid=item.boardid, day=DAY, current=quote)
    assert price_observation(**kwargs, now=NOW)["snapshot_status"] == "MATCH"
    ahead = price_observation(**kwargs, now=received - timedelta(minutes=1))
    assert ahead["snapshot_status"] == "FUTURE" and ahead["day_low"] is None


def test_empty_archive_is_not_an_undated_quote(tmp_path, capsys):
    paths = _write_fixture(tmp_path, empty=True)
    monitor.main(["--root", str(tmp_path), *_pair(paths)])
    (row,) = json.loads(capsys.readouterr().out)["rows"]
    assert row["snapshot_status"] == "NO_QUOTE"
    assert row["earlier_date"] is None and row["previous_low"] is None


def test_refresh_pair_and_history_only_preserve_exact_missing_dates(tmp_path, capsys):
    paths = _write_fixture(tmp_path)
    root = ["--root", str(tmp_path), "--date", "2026-12-03"]
    history, current = paths["history_summary_path"], paths["current_summary_path"]
    refresh = tmp_path / "combined.json"
    refresh.write_text(
        json.dumps(
            {
                "quote": _read(current),
                "history": _read(history),
                "units": "PRIVATE",
            }
        )
    )
    results = []
    for args in (
        _pair(paths),
        ["--refresh", str(refresh)],
        ["--history-summary", str(history)],
    ):
        assert monitor.main([*root, *args]) == 0
        text = capsys.readouterr().out
        assert "PRIVATE" not in text
        (row,) = json.loads(text)["rows"]
        assert row["day_source"] == "history" and row["day_low"] is None
        assert row["earlier_date"] == "2026-12-02"
        assert row["previous_low"] is None
        assert [s["trade_date"] for s in row["recent_sessions"]] == [
            "2026-12-03",
            "2026-12-02",
            "2026-12-01",
        ]
        results.append(row)
    assert results[0] == results[1]
    assert results[2]["last"] is None


def test_offline_requested_date_excludes_newer_history(tmp_path, capsys):
    paths = _write_fixture(tmp_path)
    monitor.main(["--root", str(tmp_path), "--date", "2026-12-02", *_pair(paths)])
    (row,) = json.loads(capsys.readouterr().out)["rows"]
    assert row["snapshot_status"] == "DIFFERENT_DATE"
    assert [r["trade_date"] for r in row["recent_sessions"]] == [
        "2026-12-02",
        "2026-12-01",
    ]


def test_local_board_observation_replays_compressed_report(tmp_path, capsys):
    class Transport:
        def __init__(self, endpoint, **kwargs):
            pass

        def fetch_current(self):
            return _session_payload()

    path, saved = board_pilot.run_board(
        tmp_path, "TQOB", "test", transport_factory=Transport, compress_report=True
    )
    args = ["--root", str(tmp_path), "--board-report", "TQOB", path.name]
    monitor.main(args)
    rows = json.loads(capsys.readouterr().out)["rows"]
    assert all(r["quote_bronze_id"] == saved["snapshot_id"] for r in rows)
    assert any(r["snapshot_low"] is not None for r in rows)
    assert all(r["day_low"] is None for r in rows)
    assert all(r["snapshot_status"] == "UNDATED" for r in rows)
    with pytest.raises(SystemExit):
        monitor.main([*args, "--board-report", "TQOB", path.name])


def test_bad_or_duplicate_record_never_publishes_partial_html(tmp_path, capsys):
    paths = _write_fixture(tmp_path)
    target = tmp_path / "report.html"
    bad = tmp_path / "bad.json"
    bad.write_text('{"results":[null]}')
    base = ["--root", str(tmp_path), *_pair(paths), "--html", str(target)]
    for extra in (
        ["--current-summary", str(bad)],
        _pair(paths),
        ["--security", "missing"],
    ):
        with pytest.raises(SystemExit) as exc:
            monitor.main([*base, *extra])
        assert exc.value.code == 2 and not target.exists()
        assert not capsys.readouterr().out


def test_html_is_inert_and_no_overwrite(tmp_path):
    row = _observation(TRADEDATE=None)
    row["secid"] = "<script>alert(1)</script>"
    html = render_html(
        {"report_date": DAY.isoformat(), "generated_at": NOW.isoformat(), "rows": [row]}
    )
    assert "<script" not in html and "&lt;script&gt;" in html
    assert "default-src 'none'" in html and "В снимке" in html
    target = tmp_path / "table.html"
    monitor.publish_html(target, html)
    with pytest.raises(FileExistsError):
        monitor.publish_html(target, "new")
    assert target.read_text(encoding="utf-8") == html
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError, match="outside"):
        monitor.publish_html(tmp_path / "second.html", html)


@pytest.mark.parametrize("missing", ["flag", "evidence", "token"])
def test_missing_confirmation_stops_before_collection(tmp_path, monkeypatch, missing):
    monkeypatch.setattr(collect, "collect_limits", lambda *args: pytest.fail())
    monkeypatch.setenv(
        "MOEX_ISS_LIVE_CONFIRM",
        "" if missing == "token" else collect._LIVE_CONFIRMATION,
    )
    monkeypatch.setenv(
        "MOEX_ISS_PERMISSION_EVIDENCE", "" if missing == "evidence" else "test"
    )
    args = ["--root", str(tmp_path), "--security", request().secid, "--board", "TQOB"]
    with pytest.raises(SystemExit) as exc:
        collect.main(args if missing == "flag" else [*args, "--confirm-live"])
    assert exc.value.code == 2


def test_one_history_and_one_quote_reopen_without_network(tmp_path, capsys):
    calls = []

    class Responses:
        def __call__(self, start):
            calls.append(("history", start))
            return history_page()

        def fetch_current(self):
            calls.append("current")
            return current_quote_payload()

    def factory(endpoint, permission, policy):
        assert permission.endpoint == endpoint
        assert policy.max_attempts == 1
        return Responses()

    item = request()
    summary = collect.collect_limits(
        tmp_path,
        item.secid,
        item.boardid,
        "test",
        clock=lambda: NOW,
        pause=calls.append,
        transport_factory=factory,
    )
    assert calls == [("history", 0), 1, "current"]
    assert summary["day_low"] is None and summary["history_rows"] == 1
    html = Path(summary["html"])
    assert html.is_file()
    folder = html.parent
    args = [
        "--root",
        str(tmp_path),
        "--date",
        DAY.isoformat(),
        "--pair",
        str(folder / "current.json"),
        str(folder / "history.json"),
    ]
    monitor.main(args)
    (row,) = json.loads(capsys.readouterr().out)["rows"]
    assert row["snapshot_low"] is None
    assert row["quote_transport"] == row["history_transport"] == "injected"
    assert row["earlier_date"] == item.from_date.isoformat()
    assert row["previous_low"] is None
    assert row["last"] is not None
    assert row["day_low"] is None
    assert row["previous_date"] is None
    assert row["quote_bronze_id"] in (folder / "prices.json").read_text()
