"""Synthetic tests for immutable single-cycle intraday packages."""

import csv
import json
import sys
from hashlib import sha256
from io import StringIO
from types import SimpleNamespace

import pytest

from examples import board_quote_intraday_export as intraday_export
from examples.board_quote_intraday_export import (
    _MANIFEST,
    _OBSERVATIONS,
    build_intraday_bundle,
    read_intraday_bundle,
    save_intraday_bundle,
)


def _input(*, last=0) -> tuple[SimpleNamespace, dict[str, tuple[dict, bytes]]]:
    snapshots = {"TQOB": "a" * 64, "TQCB": "b" * 64}

    def source_row(board, secid, *, source_last):
        return {
            "secid": secid,
            "boardid": board,
            "securities": {
                "ISIN": "RU000A0DEMO1",
                "FACEVALUE": "1000",
                "FACEVALUEONSETTLEDATE": None,
                "ACCRUEDINT": "0",
                "ACCINT": "0",
                "FACEUNIT": "SUR",
                "CURRENCYID": "SUR",
            },
            "marketdata": {
                "OFFER": None,
                "LAST": source_last,
                "YIELD": "12.5",
                "DURATION": "365",
                "SYSTIME": "2026-12-25T07:09:00",
            },
            "marketdata_yields": {
                "EFFECTIVEYIELD": "12.4",
                "DURATION": "360",
            },
        }

    reports = {
        board: (
            {
                "boardid": board,
                "snapshot_id": snapshots[board],
                "retrieved_at": "2026-12-25T04:09:45+00:00",
                "rows": [source_row(board, f"DEMO{index}", source_last=last)],
            },
            f"raw-{board}".encode(),
        )
        for index, board in enumerate(("TQOB", "TQCB"), start=1)
    }
    stage = {
        "rows": [
            {
                "boardid": board,
                "secid": f"DEMO{index}",
                "source_snapshot_id": snapshots[board],
                "diagnostics": ["MISSING_OR_NONPOSITIVE_OFFER"],
                "rub_cost_inputs_present": False,
            }
            for index, board in enumerate(("TQOB", "TQCB"), start=1)
        ]
    }
    journal = {
        "status": "OBSERVED_PAIR",
        "slot_utc": "20261225T0400Z",
        "started_at": "2026-12-25T04:09:41+00:00",
        "finished_at": "2026-12-25T04:09:57+00:00",
        "coverage": "UNKNOWN",
        "executable_price": False,
    }
    return SimpleNamespace(journal=journal, stage=stage), reports


def _bundle(*, last=0):
    verified, reports = _input(last=last)
    return build_intraday_bundle(verified, reports)


def test_build_preserves_missing_null_and_zero_with_semantic_flags() -> None:
    bundle = _bundle()
    rows = list(csv.DictReader(StringIO(bundle[_OBSERVATIONS].decode())))
    assert len(rows) == 2
    row = next(item for item in rows if item["boardid"] == "TQOB")
    assert row["bid_state"] == "MISSING" and row["bid_value"] == ""
    assert row["offer_state"] == "NULL" and row["offer_value"] == ""
    assert row["last_state"] == "VALUE" and row["last_value"] == "0"
    assert row["accrued_interest_state"] == "VALUE"
    assert row["accrued_interest_value"] == "0"
    assert row["coverage"] == "UNKNOWN"
    assert row["quote_freshness"] == "UNKNOWN"
    assert row["executable_price"] == "false"
    assert row["source_raw_sha256"] == sha256(b"raw-TQOB").hexdigest()
    manifest = json.loads(bundle[_MANIFEST])
    assert manifest["format_version"] == "iss-board-intraday-export-v1"
    assert manifest["sources"][0]["snapshot_id"] == "a" * 64
    assert manifest["sources"][1]["snapshot_id"] == "b" * 64


def test_build_is_byte_deterministic() -> None:
    assert _bundle() == _bundle()


def test_save_is_idempotent_and_rejects_another_payload_for_the_same_slot(
    tmp_path,
) -> None:
    first = _bundle(last=0)
    saved = save_intraday_bundle(tmp_path, first)
    assert save_intraday_bundle(tmp_path, first) == saved
    assert read_intraday_bundle(saved) == first
    with pytest.raises(ValueError, match="conflicting intraday package"):
        save_intraday_bundle(tmp_path, _bundle(last=1))
    assert list(tmp_path.iterdir()) == [saved]


def test_reader_rejects_tampered_observations(tmp_path) -> None:
    package = save_intraday_bundle(tmp_path, _bundle())
    observations = package / _OBSERVATIONS
    observations.write_bytes(observations.read_bytes().replace(b",0,", b",1,", 1))
    with pytest.raises(ValueError):
        read_intraday_bundle(package)


def test_reader_rejects_tampered_manifest_and_extra_member(tmp_path) -> None:
    package = save_intraday_bundle(tmp_path, _bundle())
    manifest_path = package / _MANIFEST
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["coverage"] = "COMPLETE"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest contract"):
        read_intraday_bundle(package)

    package = save_intraday_bundle(tmp_path / "second", _bundle())
    (package / "unexpected.txt").write_text("synthetic", encoding="utf-8")
    with pytest.raises(ValueError, match="contents"):
        read_intraday_bundle(package)


def test_verify_cli_reports_only_verified_local_package(
    tmp_path, monkeypatch, capsys
) -> None:
    package = save_intraday_bundle(tmp_path, _bundle())
    monkeypatch.setattr(sys, "argv", ["intraday", "verify", str(package)])
    assert intraday_export.main() == 0
    assert json.loads(capsys.readouterr().out) == {
        "package": str(package),
        "status": "VERIFIED",
    }


def test_output_root_must_be_separate_from_private_archive(tmp_path) -> None:
    root = tmp_path / "private"
    root.mkdir()
    for output_root in (root, root / "bronze", root / "reports", tmp_path):
        output_root.mkdir(exist_ok=True)
        with pytest.raises(ValueError, match="separate"):
            intraday_export._separate_output(root, output_root)
    separate = tmp_path / "export"
    separate.mkdir()
    assert intraday_export._separate_output(root, separate) == separate
