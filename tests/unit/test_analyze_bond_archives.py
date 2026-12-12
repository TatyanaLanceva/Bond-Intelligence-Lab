"""Synthetic current quotes, archived pages and Silver replays."""

import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.daily_market_session import PriceUnit, VolumeUnit
from bond_intelligence.infrastructure.market_data.iss_bronze import (
    load_snapshot,
    save_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_mapper import MappingContext
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
    save_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_silver import map_bronze_snapshot
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    load_silver_dataset,
    save_silver_dataset,
)
from examples.analyze_bond_archives import ArchiveAnalysisError, analyze_archives, main
from examples.bond_data_collector import (
    BondCollectionRequest,
    BondCurrentQuoteRequest,
    BondDataCollector,
)


def _write_fixture(tmp_path, secid="SYNTH", *, empty=False, **options):
    rows = (
        []
        if empty
        else [
            [secid, "TEST", "2026-12-01", 100, 5],
            [secid, "TEST", "2026-12-02", 0, 0],
            [secid, "TEST", "2026-12-03", None, None],
        ]
    )

    class Transport:
        def __call__(self, start):
            assert start == 0
            return json.dumps(
                {
                    "history": {
                        "columns": ["SECID", "BOARDID", "TRADEDATE", "CLOSE", "VOLUME"],
                        "data": rows,
                    },
                    "history.cursor": {
                        "columns": ["INDEX", "TOTAL", "PAGESIZE"],
                        "data": [[0, len(rows), 10]],
                    },
                }
            ).encode()

        def fetch_current(self):
            if empty:
                return b'{"marketdata":{"columns":["SECID","BOARDID"],"data":[]}}'
            return (
                b'{"securities":{"columns":["SECID","BOARDID","BID","COUPONVALUE",'
                b'"NEXTCOUPON","FACEVALUE","FACEUNIT","MATDATE","ACCRUEDINT"],'
                b'"data":[["SYNTH","TEST",99.8,25.30,"2027-01-03",1000,"RUB",'
                b'"2030-01-01",0]]},'
                b'"marketdata":{"columns":["SECID","BOARDID","LAST","BID",'
                b'"OFFER","YIELD"],"data":[["SYNTH","TEST",100.1,99.9,100.3,12.3]]},'
                b'"marketdata_yields":{"columns":["SECID","BOARDID","YIELD"],'
                b'"data":[["SYNTH","TEST",12.31]]}}'
            ).replace(b"SYNTH", secid.encode())

    bronze, silver = tmp_path / "bronze", tmp_path / "silver"
    collector = BondDataCollector(
        bronze_root=bronze,
        silver_root=silver,
        permission_evidence="synthetic",
        transport_factory=lambda *args: Transport(),
        clock=lambda: datetime(2026, 12, 4, tzinfo=timezone.utc),
        **options,
    )
    current = collector.collect_current_quote(BondCurrentQuoteRequest(secid, "TEST"))
    history = collector.collect_bond(
        BondCollectionRequest(secid, "TEST", date(2026, 11, 30), date(2026, 12, 4))
    )
    current_path, history_path = (
        tmp_path / f"{secid}.json",
        tmp_path / f"{secid}-h.json",
    )
    for path, result in ((current_path, current), (history_path, history)):
        path.write_text(json.dumps({"results": [result.as_json()]}), encoding="utf-8")
    return dict(
        bronze_root=bronze,
        silver_root=silver,
        current_summary_path=current_path,
        history_summary_path=history_path,
    )


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))["results"][0]


def _edit(path, **updates):
    result = _read(path)
    result.update(updates)
    path.write_text(json.dumps({"results": [result]}), encoding="utf-8")


def test_analyzer_extracts_current_values_and_history_metrics(tmp_path):
    report = analyze_archives(**_write_fixture(tmp_path))
    current = report["current"]
    assert current["marketdata"]["LAST"] == "100.1"
    assert current["marketdata"]["BID"] == "99.9"
    assert current["marketdata"]["OFFER"] == "100.3"
    assert current["marketdata"]["YIELD"] == "12.3"
    assert current["securities"]["BID"] == "99.8"
    assert current["marketdata_yields"]["YIELD"] == "12.31"
    assert current["securities"]["COUPONVALUE"] == "25.30"
    assert current["securities"]["ACCRUEDINT"] == 0
    assert current["securities"]["MATDATE"] == "2030-01-01"
    assert current["endpoint"].endswith("/TEST/securities/SYNTH.json?iss.meta=off")
    history = report["history"]
    assert history["session_count"] == 3
    assert history["mapping_source"] == "manifest"
    assert history["first_trade_date"] == "2026-12-01"
    assert history["last_trade_date"] == "2026-12-03"
    assert history["nonzero_close_price"] == history["missing_close_price"] == 1
    assert history["nonzero_volume"] == history["missing_volume"] == 1
    assert history["latest_session"]["close_price"] is None
    assert history["latest_session"]["volume"] is None
    assert history["endpoint"].endswith(
        "/TEST/securities/SYNTH.json?iss.meta=off&from=2026-11-30&till=2026-12-04"
    )
    for section in (current, history):
        assert section["transport"] == "injected"
        assert section["endpoint_source"] == "manifest"
        assert section["retrieved_at"] == "2026-12-04T00:00:00+00:00"


def test_empty_tables_and_missing_optional_blocks_are_distinct(tmp_path):
    report = analyze_archives(**_write_fixture(tmp_path, empty=True))
    assert report["current"]["securities_rows"] is None
    assert report["current"]["marketdata_rows"] == 0
    assert report["current"]["marketdata"]["LAST"] is None
    assert report["history"]["session_count"] == 0
    assert report["history"]["latest_session"] is None
    assert report["history"]["nonzero_close_price"] == 0
    assert report["history"]["last_trade_date"] is None


def test_optional_block_without_board_is_not_used_by_position(tmp_path):
    paths = _write_fixture(tmp_path)
    path, root = paths["current_summary_path"], paths["bronze_root"]
    snapshot = load_quote_snapshot(root, _read(path)["bronze_snapshot_id"])
    data = json.loads(snapshot.payload)
    data["marketdata_yields"] = {"columns": ["SECID", "YIELD"], "data": [["SYNTH", 88]]}
    payload = json.dumps(data).encode()
    _edit(
        path,
        bronze_snapshot_id=save_quote_snapshot(root, payload, snapshot.metadata),
        response_bytes=len(payload),
    )
    current = analyze_archives(**paths)["current"]
    assert current["marketdata_yields_rows"] == 1
    assert current["marketdata_yields_matched"] is False
    assert current["marketdata_yields"]["YIELD"] is None
    assert current["marketdata_matched"] is True
    assert current["marketdata"]["YIELD"] == "12.3"


@pytest.mark.parametrize("with_endpoint", [False, True])
def test_legacy_archives_do_not_claim_https(tmp_path, with_endpoint):
    paths = _write_fixture(tmp_path)
    root = paths["bronze_root"]
    for mode in ("current", "history"):
        path = paths[f"{mode}_summary_path"]
        summary = _read(path)
        if not with_endpoint:
            del summary["endpoint"]
        if mode == "current":
            quote = load_quote_snapshot(root, summary["bronze_snapshot_id"])
            metadata = replace(
                quote.metadata, provenance="MOEX ISS current quote endpoint"
            )
            summary["bronze_snapshot_id"] = save_quote_snapshot(
                root, quote.payload, metadata
            )
        else:
            history = load_snapshot(root, summary["bronze_snapshot_id"])
            metadata = replace(history.metadata, provenance="MOEX ISS history endpoint")
            summary["bronze_snapshot_id"] = save_snapshot(root, history.pages, metadata)
            dataset = map_bronze_snapshot(
                replace(history, metadata=metadata),
                context=MappingContext(metadata=metadata),
            )
            summary["silver_snapshot_id"] = save_silver_dataset(
                paths["silver_root"], dataset
            )
        path.write_text(json.dumps({"results": [summary]}), encoding="utf-8")

    report = analyze_archives(**paths)
    assert report["history"]["mapping_source"] == "legacy_silver"
    for item in report.values():
        assert item["transport"] == "unknown"
        assert item["endpoint_source"] == (
            "summary" if with_endpoint else "not_recorded"
        )
        assert bool(item["endpoint"]) is with_endpoint


@pytest.mark.parametrize(
    ("section", "field", "value", "message"),
    [
        ("current", "endpoint", None, "endpoint"),
        ("history", "endpoint", "https://example.invalid", "endpoint"),
        ("current", "response_bytes", 0, "response_bytes"),
        ("current", "marketdata_rows", True, "marketdata_rows"),
        ("current", "marketdata_yields_rows", 2, "marketdata_yields_rows"),
        ("history", "row_count", 2, "row_count"),
        ("history", "error", "CollectionError", "failed collection"),
        ("history", "secid", "OTHER", "different instruments"),
        ("history", "till_date", "2026-12-05", "dataset identity"),
    ],
)
def test_rejects_modified_summary(tmp_path, section, field, value, message):
    paths = _write_fixture(tmp_path)
    _edit(paths[f"{section}_summary_path"], **{field: value})
    with pytest.raises(ArchiveAnalysisError, match=message):
        analyze_archives(**paths)


def test_swapped_silver_same_count_and_metadata_rejected(tmp_path):
    paths = _write_fixture(tmp_path)
    path, root = paths["history_summary_path"], paths["silver_root"]
    silver = load_silver_dataset(root, _read(path)["silver_snapshot_id"])
    changed = replace(silver.sessions[0], close_price=Decimal("101"))
    replacement = replace(silver, sessions=(changed, *silver.sessions[1:]))
    _edit(path, silver_snapshot_id=save_silver_dataset(root, replacement))
    with pytest.raises(ArchiveAnalysisError, match="do not match Bronze"):
        analyze_archives(**paths)


def test_replay_uses_mapping_options_recorded_in_bronze(tmp_path):
    paths = _write_fixture(
        tmp_path,
        price_unit=PriceUnit.PERCENT_OF_NOMINAL,
        volume_unit=VolumeUnit.SECURITIES,
        settlement_currency="RUB",
    )
    latest = analyze_archives(**paths)["history"]["latest_session"]
    assert latest["price_unit"] == "PERCENT_OF_NOMINAL"
    assert latest["volume_unit"] == "SECURITIES"
    assert latest["settlement_currency"] == "RUB"
    path, root = paths["history_summary_path"], paths["silver_root"]
    silver = load_silver_dataset(root, _read(path)["silver_snapshot_id"])
    changed = tuple(replace(s, price_unit=PriceUnit.CURRENCY) for s in silver.sessions)
    replacement = save_silver_dataset(root, replace(silver, sessions=changed))
    _edit(path, silver_snapshot_id=replacement)
    with pytest.raises(ArchiveAnalysisError, match="do not match Bronze"):
        analyze_archives(**paths)


def test_duplicate_summary_key_rejected(tmp_path):
    paths = _write_fixture(tmp_path)
    paths["current_summary_path"].write_text(
        '{"results":[{"secid":"A","secid":"B"}]}', encoding="utf-8"
    )
    with pytest.raises(ArchiveAnalysisError, match="Duplicate summary"):
        analyze_archives(**paths)


def test_rejects_unrelated_history_bronze(tmp_path):
    paths = _write_fixture(tmp_path)
    other = _write_fixture(tmp_path, "OTHER")
    _edit(
        paths["history_summary_path"],
        bronze_snapshot_id=_read(other["history_summary_path"])["bronze_snapshot_id"],
    )
    with pytest.raises(ArchiveAnalysisError, match="dataset identity"):
        analyze_archives(**paths)


@pytest.mark.parametrize("change", ["duplicate", "foreign", "bad_provenance"])
def test_rejects_misattributed_current_snapshot(tmp_path, change):
    paths = _write_fixture(tmp_path)
    path, root = paths["current_summary_path"], paths["bronze_root"]
    snapshot = load_quote_snapshot(root, _read(path)["bronze_snapshot_id"])
    metadata = snapshot.metadata
    data = json.loads(snapshot.payload)
    rows = data["marketdata"]["data"]
    if change == "duplicate":
        rows.append(rows[0])
    elif change == "foreign":
        rows[0][1] = "OTHER"
    else:
        metadata = replace(
            metadata, provenance=metadata.provenance.replace("TEST", "OTHER")
        )
    payload = json.dumps(data).encode()
    _edit(
        path,
        bronze_snapshot_id=save_quote_snapshot(root, payload, metadata),
        response_bytes=len(payload),
        marketdata_rows=len(rows),
    )
    with pytest.raises(ArchiveAnalysisError, match="marketdata|provenance"):
        analyze_archives(**paths)


def _cli(paths):
    return [
        "--bronze-root",
        str(paths["bronze_root"]),
        "--silver-root",
        str(paths["silver_root"]),
    ]


def _pair(paths):
    return [
        "--pair",
        str(paths["current_summary_path"]),
        str(paths["history_summary_path"]),
    ]


def test_cli_default_json_and_sorted_watchlist(tmp_path, capsys):
    first = _write_fixture(tmp_path, "A")
    second = _write_fixture(tmp_path, "B")
    assert (
        main(
            [
                *_cli(first),
                "--current-summary",
                str(first["current_summary_path"]),
                "--history-summary",
                str(first["history_summary_path"]),
            ]
        )
        == 0
    )
    single = json.loads(capsys.readouterr().out)
    args = [*_cli(first), *_pair(second), *_pair(first)]
    assert main(args) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0] == single
    assert [row["current"]["secid"] for row in rows] == ["A", "B"]
    assert main([*args, "--format", "brief"]) == 0
    text = capsys.readouterr().out
    assert "A / TEST" in text and "B / TEST" in text
    assert "LAST 100.1" in text and "COUPONVALUE 25.30" in text
    assert "CLOSE н/д" in text
    assert "НКД 0" in text
    assert "snapshot_id" not in text


@pytest.mark.parametrize("failure", ["duplicate", "missing", "ambiguous"])
def test_cli_never_prints_a_partial_watchlist(tmp_path, capsys, failure):
    paths = _write_fixture(tmp_path)
    more = _pair(paths)
    if failure == "missing":
        missing = _write_fixture(tmp_path, "OTHER")
        more = _pair(missing)
        _edit(missing["history_summary_path"], bronze_snapshot_id="f" * 64)
    elif failure == "ambiguous":
        more = ["--current-summary", "current.json"]
    with pytest.raises(SystemExit) as exc:
        main([*_cli(paths), *_pair(paths), *more])
    assert exc.value.code == 2
    assert not capsys.readouterr().out
