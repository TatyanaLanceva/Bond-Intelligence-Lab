"""Synthetic tests for immutable single-cycle intraday packages."""

import csv
import json
import sys
import threading
from hashlib import sha256
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from examples import board_quote_intraday_export as intraday_export
from examples.board_quote_intraday_export import (
    _COLUMNS,
    _COLUMNS_V1,
    _MANIFEST,
    _OBSERVATIONS,
    _OBSERVATIONS_V1,
    FORMAT_VERSION,
    FORMAT_VERSION_V1,
    _gzip_bytes,
    _read_regular_file_limited,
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
                "LOTSIZE": "10",
                "FACEVALUE": "1000",
                "FACEVALUEONSETTLEDATE": None,
                "SETTLEDATE": "2026-12-29",
                "MATDATE": "2031-12-25",
                "ACCRUEDINT": "0",
                "ACCINT": "0",
                "FACEUNIT": "SUR",
                "CURRENCYID": "SUR",
                "COUPONVALUE": "25.1",
                "COUPONPERIOD": "91",
                "COUPONPERCENT": "10.1",
                "NEXTCOUPON": None,
                "NEXTCOUPONDATE": "2027-03-25",
                "OFFERDATE": "2028-12-25",
            },
            "marketdata": {
                "OFFER": None,
                "LAST": source_last,
                "YIELD": "12.5",
                "DURATION": "365",
                "SYSTIME": "2026-12-25T04:09:45+00:00",
                "VOLTODAY": "100",
                "VALTODAY": "99500",
                "NUMTRADES": "3",
            },
            "marketdata_yields": {
                "YIELD": None,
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


def _rows(bundle):
    return list(
        csv.DictReader(
            StringIO(
                intraday_export.gzip.decompress(bundle[_OBSERVATIONS]).decode("utf-8")
            )
        )
    )


def _manifest(bundle):
    return json.loads(bundle[_MANIFEST])


def _rebuild_v2(bundle, mutate) -> dict[str, bytes]:
    manifest = _manifest(bundle)
    observations = intraday_export.gzip.decompress(bundle[_OBSERVATIONS])
    mutate(manifest, observations)
    changed = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode("utf-8")
    return {_OBSERVATIONS: bundle[_OBSERVATIONS], _MANIFEST: changed}


def _v1_bundle() -> dict[str, bytes]:
    v2 = _bundle()
    rows = _rows(v2)
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=_COLUMNS_V1, lineterminator="\n")
    writer.writeheader()
    writer.writerows([{key: row[key] for key in _COLUMNS_V1} for row in rows])
    observations = stream.getvalue().encode("utf-8")
    manifest = _manifest(v2)
    manifest["format_version"] = FORMAT_VERSION_V1
    manifest["columns"] = list(_COLUMNS_V1)
    manifest["files"] = {
        _OBSERVATIONS_V1: {
            "sha256": sha256(observations).hexdigest(),
            "bytes": len(observations),
            "rows": len(rows),
        }
    }
    return {
        _OBSERVATIONS_V1: observations,
        _MANIFEST: (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode(),
    }


def test_v2_build_preserves_extended_missing_null_and_value_states() -> None:
    bundle = _bundle()
    rows = _rows(bundle)
    assert len(rows) == 2
    row = next(item for item in rows if item["boardid"] == "TQOB")
    assert row["bid_state"] == "MISSING" and row["bid_value"] == ""
    assert row["offer_state"] == "NULL" and row["offer_value"] == ""
    assert row["last_state"] == "VALUE" and row["last_value"] == "0"
    assert row["lot_size_state"] == "VALUE" and row["lot_size_value"] == "10"
    assert row["next_coupon_state"] == "NULL"
    assert row["buyback_date_state"] == "MISSING"
    assert row["yield_state"] == "NULL" and row["yield_value"] == ""
    assert row["yield_system_time_state"] == "MISSING"
    assert row["volume_today_value"] == "100"
    assert row["number_of_trades_value"] == "3"
    assert row["coverage"] == "UNKNOWN"
    assert row["quote_freshness"] == "UNKNOWN"
    assert row["executable_price"] == "false"
    manifest = _manifest(bundle)
    assert manifest["format_version"] == FORMAT_VERSION
    assert manifest["columns"] == list(_COLUMNS)
    assert manifest["observation_count"] == 2
    assert set(manifest["files"][_OBSERVATIONS]) == {
        "sha256",
        "bytes",
        "uncompressed_sha256",
        "uncompressed_bytes",
        "rows",
    }


def test_v2_gzip_is_deterministic_and_hashes_both_representations() -> None:
    first = _bundle()
    second = _bundle()
    assert first == second
    manifest = _manifest(first)
    metadata = manifest["files"][_OBSERVATIONS]
    plain = intraday_export.gzip.decompress(first[_OBSERVATIONS])
    assert first[_OBSERVATIONS] == _gzip_bytes(plain)
    assert metadata["sha256"] == sha256(first[_OBSERVATIONS]).hexdigest()
    assert metadata["uncompressed_sha256"] == sha256(plain).hexdigest()
    assert metadata["bytes"] == len(first[_OBSERVATIONS])
    assert metadata["uncompressed_bytes"] == len(plain)


def test_reader_accepts_existing_v1_package(tmp_path) -> None:
    package = save_intraday_bundle(tmp_path, _v1_bundle())
    payloads = read_intraday_bundle(package)
    assert set(payloads) == {_OBSERVATIONS_V1, _MANIFEST}
    assert _manifest(payloads)["format_version"] == FORMAT_VERSION_V1


@pytest.mark.parametrize(
    "mutate, message",
    [
        (
            lambda manifest, _: manifest.update(observation_count=3),
            "manifest observation count",
        ),
        (
            lambda manifest, _: manifest.update(columns=list(reversed(_COLUMNS))),
            "manifest contract",
        ),
        (
            lambda manifest, _: manifest["sources"][0].update(boardid="OTHER"),
            "source provenance",
        ),
        (
            lambda manifest, _: manifest["sources"][0].update(snapshot_id="a" * 63),
            "source provenance",
        ),
        (
            lambda manifest, _: manifest["sources"][0].update(
                retrieved_at="2026-12-25T04:10:57+00:00"
            ),
            "source provenance",
        ),
    ],
)
def test_manifest_contract_rejects_provenance_and_count_tampering(
    mutate, message
) -> None:
    bundle = _rebuild_v2(_bundle(), mutate)
    with pytest.raises(ValueError, match=message):
        intraday_export._validate(bundle)


def test_csv_rejects_reordered_header_incomplete_row_and_invalid_board() -> None:
    bundle = _bundle()
    manifest = _manifest(bundle)
    plain = intraday_export.gzip.decompress(bundle[_OBSERVATIONS]).decode("utf-8")
    lines = plain.splitlines()
    header = lines[0].split(",")
    header[0], header[1] = header[1], header[0]
    incomplete = "\n".join([lines[0], ",".join(lines[1].split(",")[:-1])]) + "\n"
    for changed, message in (
        ("\n".join([",".join(header), *lines[1:]]) + "\n", "column order"),
        (incomplete, "incomplete"),
        (
            plain.replace(",TQOB,", ",OTHER,", 1),
            "observation identity",
        ),
    ):
        payload = changed.encode("utf-8")
        changed_manifest = json.loads(json.dumps(manifest))
        changed_manifest["files"][_OBSERVATIONS].update(
            sha256=sha256(_gzip_bytes(payload)).hexdigest(),
            bytes=len(_gzip_bytes(payload)),
            uncompressed_sha256=sha256(payload).hexdigest(),
            uncompressed_bytes=len(payload),
        )
        candidate = {
            _OBSERVATIONS: _gzip_bytes(payload),
            _MANIFEST: (
                json.dumps(changed_manifest, sort_keys=True, indent=2) + "\n"
            ).encode(),
        }
        with pytest.raises(ValueError, match=message):
            intraday_export._validate(candidate)


def test_reader_rejects_tampered_compressed_payload_and_extra_member(tmp_path) -> None:
    package = save_intraday_bundle(tmp_path, _bundle())
    observations = package / _OBSERVATIONS
    observations.write_bytes(observations.read_bytes()[:-1] + b"x")
    with pytest.raises(ValueError):
        read_intraday_bundle(package)

    package = save_intraday_bundle(tmp_path / "second", _bundle())
    (package / "unexpected.txt").write_text("synthetic", encoding="utf-8")
    with pytest.raises(ValueError, match="contents"):
        read_intraday_bundle(package)


def test_reader_checks_size_before_low_level_read(tmp_path, monkeypatch) -> None:
    member = tmp_path / "large.bin"
    member.write_bytes(b"x")
    original_lstat = intraday_export.os.lstat

    def fake_lstat(path):
        result = original_lstat(path)
        if Path(path) == member:
            return SimpleNamespace(
                st_mode=result.st_mode,
                st_size=99,
                st_file_attributes=getattr(result, "st_file_attributes", 0),
            )
        return result

    monkeypatch.setattr(intraday_export.os, "lstat", fake_lstat)
    monkeypatch.setattr(
        intraday_export.os,
        "open",
        lambda *_: pytest.fail("oversized file must not be opened"),
    )
    with pytest.raises(ValueError, match="exceeds limit"):
        _read_regular_file_limited(tmp_path, member.name, 16)


def test_reader_rejects_symlink_before_low_level_read(tmp_path, monkeypatch) -> None:
    target = tmp_path / "target.bin"
    target.write_bytes(b"synthetic")
    link = tmp_path / "link.bin"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are unavailable in this test environment")
    monkeypatch.setattr(
        intraday_export.os,
        "open",
        lambda *_: pytest.fail("link must not be opened"),
    )
    with pytest.raises(ValueError, match="regular"):
        _read_regular_file_limited(tmp_path, link.name, 1024)


def test_reader_rejects_junction_package_directory(tmp_path, link_directory) -> None:
    real_root = tmp_path / "real"
    real_root.mkdir()
    package = save_intraday_bundle(real_root, _bundle())
    linked_parent = tmp_path / "linked"
    linked_parent.mkdir()
    linked_package = linked_parent / package.name
    link_directory(linked_package, package)
    with pytest.raises(ValueError, match="directory must not be a link"):
        read_intraday_bundle(linked_package)


def test_reader_rejects_package_with_junction_ancestor(
    tmp_path, link_directory
) -> None:
    real_root = tmp_path / "real"
    real_root.mkdir()
    package = save_intraday_bundle(real_root, _bundle())
    linked_root = tmp_path / "linked-root"
    link_directory(linked_root, real_root)
    with pytest.raises(ValueError, match="directory must not be a link"):
        read_intraday_bundle(linked_root / package.name)


def test_save_is_idempotent_and_serializes_conflicting_concurrent_slot(
    tmp_path,
) -> None:
    first = _bundle(last=0)
    second = _bundle(last=1)
    barrier = threading.Barrier(2)
    results = []

    def save(payload):
        barrier.wait()
        try:
            results.append(("saved", save_intraday_bundle(tmp_path, payload)))
        except ValueError as exc:
            results.append(("error", str(exc)))

    first_thread = threading.Thread(target=save, args=(first,))
    second_thread = threading.Thread(target=save, args=(second,))
    first_thread.start()
    second_thread.start()
    first_thread.join()
    second_thread.join()
    assert [kind for kind, _ in results].count("saved") == 1
    assert [kind for kind, _ in results].count("error") == 1
    assert "conflicting intraday package" in next(
        result for kind, result in results if kind == "error"
    )
    packages = [path for path in tmp_path.iterdir() if path.is_dir()]
    assert len(packages) == 1
    read_intraday_bundle(packages[0])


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
