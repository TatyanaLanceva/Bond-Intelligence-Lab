"""Exercise the local catalog with synthetic reference pages and cards."""

import json
from datetime import date
from hashlib import sha256
from pathlib import Path

import pytest

from bond_intelligence.application.bond_catalog import build_catalog
from bond_intelligence.interfaces.bond_catalog import main

EXAMPLE = Path(__file__).parents[2] / "examples" / "synthetic_catalog"
AS_OF = date(2030, 1, 3)
REFERENCE = (EXAMPLE / "reference.json").read_bytes()
CARDS = (EXAMPLE / "cards.json").read_bytes()


def _json(obj):
    return json.dumps(obj).encode()


def test_reference_and_optional_cards_are_reconciled():
    report = build_catalog(
        (REFERENCE, REFERENCE), card_files=(CARDS, CARDS), as_of=AS_OF
    )
    assert report["issue_count"] == 3
    assert report["reference"]["rows"] == 4
    assert report["reference"]["scope"] == "provided_securities_pages"
    assert report["reference"]["pages"] == [
        {"sha256": sha256(REFERENCE).hexdigest(), "rows": 4, "cursor": None}
    ]
    assert report["status_counts"] == {
        "isin_match": 1,
        "missing_izi": 1,
        "secid_only": 1,
    }
    a, b, c = report["issues"]
    assert [row["boardid"] for row in a["boards"]] == ["TQCB", "TQOB"]
    assert a["izi"]["card_price_pct"] == "98.42"
    assert a["izi"]["price_at_date_pct"] == "98.31"
    assert a["izi_sha256"] == [sha256(CARDS).hexdigest()]
    assert b["izi"] is None and c["izi"]["card_price_pct"] is None
    assert report["pending_izi_requests"] == [
        {
            "uid": "DEMO-B:moex",
            "uids": ["DEMO-B:moex"],
            "date": "2030-01-03",
            "points": 0,
        }
    ]


def test_groups_remaining_ids_into_batches_of_ten():
    reference = json.loads(REFERENCE)
    reference["securities"]["data"] = [
        [f"DEMO-{index:02}", "TQOB", None, None] for index in reversed(range(22))
    ]
    report = build_catalog((_json(reference),), as_of=AS_OF)
    batches = report["pending_izi_requests"]
    assert [len(row["uids"]) for row in batches] == [10, 10, 2]
    assert [row["uid"] for row in batches] == [
        "DEMO-00:moex",
        "DEMO-10:moex",
        "DEMO-20:moex",
    ]
    assert report["status_counts"] == {"missing_izi": 22}


def test_ambiguous_isin_does_not_assign_izi_price():
    reference = json.loads(REFERENCE)
    reference["securities"]["data"][1][2] = "ZZSYNTH00031"
    a, _, _ = build_catalog((_json(reference),), card_files=(CARDS,), as_of=AS_OF)[
        "issues"
    ]
    assert a["isin"] is None and a["izi"] is None
    assert a["status"] == "moex_isin_conflict"
    cards = json.loads(CARDS)
    cards["items"][0]["isin"] = "ZZSYNTH00031"
    a, _, _ = build_catalog((REFERENCE,), card_files=(_json(cards),), as_of=AS_OF)[
        "issues"
    ]
    assert a["status"] == "izi_isin_conflict" and a["izi"] is None
    assert a["conflicting_izi_isin"] == "ZZSYNTH00031"


@pytest.mark.parametrize(
    "problem", ["board", "card_date", "foreign", "card_price", "isin"]
)
def test_conflicting_inputs_fail_as_a_whole(problem):
    reference, cards = json.loads(REFERENCE), json.loads(CARDS)
    reference_files, card_files = (REFERENCE,), (CARDS,)
    if problem == "board":
        reference["securities"]["data"][0][3] = "Conflicting name for same board"
        reference_files += (_json(reference),)
    elif problem == "card_date":
        cards["date"] = "2029-12-30"
        card_files = (_json(cards),)
    elif problem == "foreign":
        cards["items"][1]["uid"] = "UNKNOWN:moex"
        card_files = (_json(cards),)
    elif problem == "card_price":
        cards["items"][0]["price"] = 91
        card_files += (_json(cards),)
    else:
        reference["securities"]["data"][0][2] = "ZZSYNTH00019"
        reference_files = (_json(reference),)
    with pytest.raises(ValueError):
        build_catalog(reference_files, card_files=card_files, as_of=AS_OF)


def test_cursor_is_evidence_for_the_page_only():
    reference = json.loads(REFERENCE)
    cursor = {"columns": ["INDEX", "TOTAL", "PAGESIZE"], "data": [[5, 15, 4]]}
    reference["securities.cursor"] = cursor
    result = build_catalog((_json(reference),), as_of=AS_OF)
    page = result["reference"]["pages"][0]
    assert page["cursor"] == {"index": 5, "total": 15, "page_size": 4}
    assert result["reference"]["scope"] == "provided_securities_pages"
    cursor["data"] = [[13, 15, 4]]
    with pytest.raises(ValueError):
        build_catalog((_json(reference),), as_of=AS_OF)


def test_cli_saves_and_reopens_a_derived_snapshot(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    database = "data/catalog.sqlite3"
    args = [
        "build",
        "--as-of",
        AS_OF.isoformat(),
        "--reference",
        str(EXAMPLE / "reference.json"),
        "--cards",
        str(EXAMPLE / "cards.json"),
        "--db",
        database,
    ]
    assert main(args) == 0
    original = json.loads(capsys.readouterr().out)
    assert main(args) == 0
    assert original == json.loads(capsys.readouterr().out)
    assert (
        main(["show", "--db", database, "--snapshot-id", original["snapshot_id"]]) == 0
    )
    assert original == json.loads(capsys.readouterr().out)


def test_rejects_output_outside_data_and_hides_input(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    args = [
        "build",
        "--as-of",
        AS_OF.isoformat(),
        "--reference",
        str(EXAMPLE / "reference.json"),
        "--db",
        "other/market.db",
    ]
    with pytest.raises(SystemExit):
        main(args)
    assert not list(tmp_path.iterdir())
    bad = tmp_path / "PRIVATE.json"
    bad.write_text('{"PRIVATE": 1, "PRIVATE": 2}', encoding="utf-8")
    args[4], args[-1] = str(bad), "data/catalog.sqlite3"
    with pytest.raises(SystemExit):
        main(args)
    captured = capsys.readouterr()
    assert not captured.out and "PRIVATE" not in captured.err
    assert not (tmp_path / "data").exists()
