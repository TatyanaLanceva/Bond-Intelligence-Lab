"""Verify the collector CLI and offline report with in-memory HTTP responses."""

import json
from datetime import datetime
from http.client import HTTPSConnection
from io import BytesIO
from unittest.mock import Mock

from examples.analyze_bond_archives import analyze_archives
from examples.bond_data_collector import main


def _history_page(index, day, close):
    return (
        '{"history":{"columns":["SECID","BOARDID","TRADEDATE","CLOSE"],'
        f'"data":[["SYNTH","TEST","{day}",{close}]]}},'
        '"history.cursor":{"columns":["INDEX","TOTAL","PAGESIZE"],'
        f'"data":[[{index},2,1]]}}}}'
    ).encode("ascii")


def test_default_cli_archives_and_replays_both_history_pages(
    monkeypatch, tmp_path, capsys
):
    bodies = iter(
        [
            b'{"marketdata":{"columns":["SECID","BOARDID","LAST","BID"],'
            b'"data":[["SYNTH","TEST",98.250,null]]}}',
            _history_page(0, "2026-01-05", "97.10"),
            _history_page(1, "2026-01-06", "98.20"),
        ]
    )
    requests = []

    def connect(connection):
        assert connection.host == "iss.moex.com"
        body = next(bodies)
        headers = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n"
        connection.sock = Mock()
        connection.sock.sendall.side_effect = requests.append
        connection.sock.makefile.return_value = BytesIO(headers.encode() + body)

    monkeypatch.setattr(HTTPSConnection, "connect", connect)
    monkeypatch.chdir(tmp_path)
    evidence = "synthetic-ticket-omitted-from-output"
    monkeypatch.setenv("MOEX_ISS_PERMISSION_EVIDENCE", evidence)
    monkeypatch.setenv("MOEX_ISS_LIVE_CONFIRM", "I_UNDERSTAND_MOEX_LIVE_REQUESTS")
    args = ["--confirm-live", "--security", "SYNTH", "--board", "TEST"]
    assert main([*args, "--mode", "current", "--summary-path", "current.json"]) == 0
    dates = ["--from-date", "2026-01-01", "--till-date", "2026-01-07"]
    assert (
        main([*args, "--mode", "history", *dates, "--summary-path", "history.json"])
        == 0
    )

    report = analyze_archives(
        current_summary_path="current.json", history_summary_path="history.json"
    )
    scope = "engines/stock/markets/bonds/boards/TEST/securities/SYNTH.json?iss.meta=off"
    current = f"/iss/{scope}"
    history = f"/iss/history/{scope}&from=2026-01-01&till=2026-01-07"
    assert [raw.decode("ascii").split()[1] for raw in requests] == [
        current,
        f"{history}&start=0",
        f"{history}&start=1",
    ]
    for mode, target in (("current", current), ("history", history)):
        audit = report[mode]
        assert audit["endpoint"] == f"https://iss.moex.com{target}"
        assert audit["endpoint_source"] == "manifest"
        assert audit["transport"] == "default_https"
        assert datetime.fromisoformat(audit["retrieved_at"]).utcoffset() is not None
    assert report["current"]["marketdata"]["LAST"] == "98.250"
    assert report["current"]["marketdata"]["BID"] is None
    assert report["history"]["session_count"] == 2
    assert report["history"]["last_trade_date"] == "2026-01-06"
    assert report["history"]["latest_session"]["close_price"] == "98.20"

    assert evidence not in capsys.readouterr().out
    assert evidence not in json.dumps(report)
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert evidence.encode() not in path.read_bytes()
