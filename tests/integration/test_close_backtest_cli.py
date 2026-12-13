"""Local Silver CLI contract without any market connection."""

import json
from datetime import date

import pytest

from bond_intelligence.interfaces.close_backtest import main
from examples.bond_data_collector import BondCollectionRequest, BondDataCollector


@pytest.fixture
def local_history(tmp_path):
    def fetch(start):
        assert start == 0
        return (
            b'{"history":{"columns":["SECID","BOARDID","TRADEDATE","CLOSE"],'
            b'"data":[["SYNTH","TEST","2026-01-02",99.25],'
            b'["SYNTH","TEST","2026-01-05",99.50],'
            b'["SYNTH","TEST","2026-01-06",99.70],'
            b'["SYNTH","TEST","2026-01-07",99.95]]},'
            b'"history.cursor":{"columns":["INDEX","TOTAL","PAGESIZE"],'
            b'"data":[[0,4,100]]}}'
        )

    summary = tmp_path / "history.json"
    silver_root = tmp_path / "silver"
    collector = BondDataCollector(
        bronze_root=tmp_path / "bronze",
        silver_root=silver_root,
        transport_factory=lambda *args: fetch,
        permission_evidence="local-synthetic-evidence",
    )
    (result,) = collector.collect_portfolio(
        [BondCollectionRequest("SYNTH", "TEST", date(2026, 1, 1), date(2026, 1, 9))],
        summary_path=summary,
    )
    args = [
        "--silver-root",
        str(silver_root),
        "--train-end",
        "2026-01-05",
        "--validation-end",
        "2026-01-06",
    ]
    return args, summary, result.silver_snapshot_id


def test_summary_and_snapshot_id_give_identical_results(local_history, capsys):
    args, summary, snapshot_id = local_history
    assert main([*args, "--history-summary", str(summary)]) == 0
    by_summary = capsys.readouterr().out
    assert main([*args, "--snapshot-id", snapshot_id]) == 0
    assert capsys.readouterr().out == by_summary
    assert "local-synthetic-evidence" not in by_summary
    assert "iss.moex.com" not in by_summary
    report = json.loads(by_summary)
    assert report["silver_snapshot_id"] == snapshot_id
    assert report["session_count"] == 4
    assert report["train_mean_change"] == "0.25"
    assert report["price_unit"] == "UNKNOWN"
    assert report["validation"]["naive_mae"] == "0.20"
    assert report["validation"]["mean_change_mae"] == "0.05"
    assert report["test"]["mean_change_mae"] == "0.00"
    assert report["test"]["unknown_status_pairs"] == 1


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("secid", "OTHER"),
        ("boardid", "OTHER"),
        ("row_count", 3),
        ("from_date", "2026-01-03"),
        ("error", "CollectionError"),
        ("silver_snapshot_id", "x"),
        ("endpoint", "https://example.invalid"),
    ],
)
def test_bad_history_summary_has_no_output(local_history, capsys, key, value):
    args, summary, _ = local_history
    data = json.loads(summary.read_text(encoding="utf-8"))
    data["results"][0][key] = value
    summary.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main([*args, "--history-summary", str(summary)])
    assert exc.value.code == 2
    assert not capsys.readouterr().out


def test_invalid_or_multiple_inputs_have_no_output(local_history, capsys):
    args, summary, snapshot_id = local_history
    for extra in (
        [],
        ["--snapshot-id", snapshot_id, "--history-summary", str(summary)],
        ["--snapshot-id", snapshot_id, "--train-end", "20260105"],
        ["--snapshot-id", "0" * 64],
    ):
        with pytest.raises(SystemExit) as exc:
            main([*args, *extra])
        assert exc.value.code == 2
        assert not capsys.readouterr().out
