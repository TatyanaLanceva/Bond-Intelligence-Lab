"""Replay a compressed two-board cycle through the public offline exporter."""

import csv
import gzip
import json
import sys
from datetime import timedelta
from io import StringIO

from examples.board_quote_cycle import run_cycle
from examples.board_quote_intraday_export import (
    export_cycle,
    main,
    read_intraday_bundle,
)
from examples.board_quote_pilot import run_board
from tests.unit.test_board_quote_cycle import NOW, collector
from tests.unit.test_board_quote_cycle import cycle_clock as cycle_clock
from tests.unit.test_board_quote_cycle import sufficient_disk as sufficient_disk
from tests.unit.test_board_quote_pilot import document


def test_intraday_price_fields_round_trip_from_bronze(tmp_path, monkeypatch, capsys):
    root = tmp_path / "pilot"
    previous = (NOW.date() - timedelta(days=1)).isoformat()
    payload = document()
    reference = payload["securities"]
    reference["columns"].append("PREVDATE")
    reference["data"][0].append(previous)
    reference["data"][1].append(None)
    market = payload["marketdata"]
    market["columns"].extend(
        ("LOW", "HIGH", "TRADINGSESSION", "TRADEDATE", "NUMTRADES")
    )
    first, second = market["data"]
    # Reuse the fixture's single trade. Its date must stay null despite PREVDATE.
    price = first[2]
    first.extend((price, price, 1, None, 1))
    second.extend((None, None, None, NOW.date().isoformat(), 0))
    market["data"].reverse()
    calls = []
    plain_board = collector(calls)

    class Transport:
        def __init__(self, endpoint, *, permission, policy):
            assert permission.endpoint == endpoint

        def fetch_current(self):
            calls.append("TQOB")
            return json.dumps(payload).encode()

    def collect(root, board, evidence, *, compress_report):
        if board == "TQCB":
            return plain_board(root, board, evidence, compress_report=compress_report)
        return run_board(
            root,
            board,
            evidence,
            transport_factory=Transport,
            compress_report=compress_report,
        )

    target, journal = run_cycle(
        root,
        "fixture",
        collect=collect,
        pause=lambda _: None,
        now=NOW,
        compress_reports=True,
    )
    assert journal["status"] == "OBSERVED_PAIR"
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    package = export_cycle(root, target.name, tmp_path / "export")
    files = read_intraday_bundle(package)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "intraday",
            "build",
            "--root",
            str(root),
            "--journal",
            target.name,
            "--output-root",
            str(package.parent),
            "--summary",
        ],
    )
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert "package" not in result and result["status"] == "VERIFIED"
    assert result["boards"]["TQOB"]["fields"]["low"]["VALUE"] == 1
    assert result["boards"]["TQOB"]["fields"]["trade_date"]["NULL"] == 1
    assert result["boards"]["TQCB"]["fields"]["low"]["MISSING"] == 1
    assert read_intraday_bundle(package) == files
    assert calls == ["TQOB", "TQCB"]
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    manifest = json.loads(files["manifest.json"])
    assert manifest["format_version"] == "iss-board-intraday-export-v3"
    assert manifest["observation_count"] == 3
    stream = StringIO(gzip.decompress(files["observations.csv.gz"]).decode("utf-8"))
    rows = {(r["boardid"], r["secid"]): r for r in csv.DictReader(stream)}

    def fields(board, secid):
        row = rows[board, secid]
        assert row["source_snapshot_id"] == journal["boards"][board]["snapshot_id"]
        keys = (
            "low",
            "high",
            "previous_date",
            "trading_session",
            "trade_date",
            "number_of_trades",
        )
        return [(row[f"{key}_state"], row[f"{key}_value"]) for key in keys]

    null = ("NULL", "")
    assert fields("TQOB", first[0]) == [
        ("VALUE", str(price)),
        ("VALUE", str(price)),
        ("VALUE", previous),
        ("VALUE", "1"),
        null,
        ("VALUE", "1"),
    ]
    assert fields("TQOB", second[0]) == [
        null,
        null,
        null,
        null,
        ("VALUE", NOW.date().isoformat()),
        ("VALUE", "0"),
    ]
    assert fields("TQCB", "TQCBX") == [("MISSING", "")] * 6
