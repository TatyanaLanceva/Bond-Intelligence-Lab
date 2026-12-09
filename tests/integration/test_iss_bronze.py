"""Exercise local Bronze storage with synthetic ISS pages."""

import errno
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from zipfile import ZIP_STORED, ZipFile

import pytest

from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data import iss_bronze
from bond_intelligence.infrastructure.market_data.iss_bronze import (
    BronzeStorageError,
    load_snapshot,
    save_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_collector import collect_pages


@pytest.fixture
def pages():
    raw = (
        b'{ "history": {"columns": ["SECID", "CLOSE"], '
        b'"data": [["TEST001", 101.2500]]}, '
        b'"history.cursor": {"columns": ["INDEX", "TOTAL", "PAGESIZE"], '
        b'"data": [[0, 2, 1]]} }\r\n',
        b'{"history":{"columns":["SECID","CLOSE"],"data":[["TEST002",null]]},'
        b'"history.cursor":{"columns":["INDEX","TOTAL","PAGESIZE"],'
        b'"data":[[1,2,1]]}}\n',
    )
    return collect_pages(raw.__getitem__, key_columns=("SECID",))


@pytest.fixture
def metadata():
    offset = timezone(timedelta(hours=3))
    return SourceMetadata(
        source_id="synthetic-test",
        dataset_id="synthetic-history",
        retrieved_at=datetime(2025, 1, 2, 12, 0, 0, 123456, tzinfo=offset),
        event_at=datetime(2025, 1, 2, 8, 30, tzinfo=timezone.utc),
        data_date=date(2025, 1, 2),
        schema_version="synthetic-v1",
        provenance="Синтетический набор",
        delay_seconds=0,
    )


def test_round_trip_preserves_pages_and_source_metadata(tmp_path, pages, metadata):
    root = tmp_path / "bronze"
    snapshot_id = save_snapshot(root, pages, metadata)
    assert re.fullmatch("[0-9a-f]{64}", snapshot_id)
    archive_path = root / f"{snapshot_id}.zip"
    assert tuple(root.iterdir()) == (archive_path,)

    with ZipFile(archive_path) as archive:
        assert archive.namelist() == ["manifest.json", "pages/0.json", "pages/1.json"]
        assert all(member.compress_type == ZIP_STORED for member in archive.infolist())
        assert (
            tuple(archive.read(name) for name in ("pages/0.json", "pages/1.json"))
            == pages.payloads
        )

    restored = load_snapshot(root, snapshot_id)
    assert restored.pages == pages
    assert restored.metadata == metadata


def test_snapshot_id_is_repeatable_and_includes_retrieval_time(
    tmp_path, pages, metadata
):
    snapshot_id = save_snapshot(tmp_path, pages, metadata)
    first = tmp_path / f"{snapshot_id}.zip"
    original = first.read_bytes()
    original_inode = first.stat().st_ino

    assert save_snapshot(tmp_path, pages, metadata) == snapshot_id
    assert first.read_bytes() == original
    assert first.stat().st_ino == original_inode

    later = replace(metadata, retrieved_at=metadata.retrieved_at + timedelta(seconds=1))
    later_id = save_snapshot(tmp_path, pages, later)
    assert later_id != snapshot_id
    assert load_snapshot(tmp_path, later_id).metadata == later
    assert {file.name for file in tmp_path.iterdir()} == {
        f"{snapshot_id}.zip",
        f"{later_id}.zip",
    }


def test_existing_snapshot_retry_needs_no_temporary_file(
    tmp_path, pages, metadata, monkeypatch
):
    snapshot_id = save_snapshot(tmp_path, pages, metadata)

    def unexpected_write(*args, **kwargs):
        pytest.fail("Retry opened a temporary file for a complete snapshot")

    monkeypatch.setattr(iss_bronze, "NamedTemporaryFile", unexpected_write)
    assert save_snapshot(tmp_path, pages, metadata) == snapshot_id


def test_fsync_failure_leaves_no_archive(tmp_path, pages, metadata, monkeypatch):
    def fail_fsync(fd):
        raise OSError(errno.ENOSPC, "synthetic disk space failure")

    monkeypatch.setattr(iss_bronze.os, "fsync", fail_fsync)
    with pytest.raises(OSError, match="synthetic disk space failure"):
        save_snapshot(tmp_path, pages, metadata)

    assert list(tmp_path.iterdir()) == []


def test_publication_failure_leaves_no_partial_archive(
    tmp_path, pages, metadata, monkeypatch
):
    def fail_link(source, destination):
        with ZipFile(source) as archive:
            assert archive.testzip() is None
        assert not Path(destination).exists()
        raise OSError(errno.EIO, "synthetic publication failure")

    monkeypatch.setattr(iss_bronze.os, "link", fail_link)
    with pytest.raises(OSError, match="synthetic publication failure"):
        save_snapshot(tmp_path, pages, metadata)

    assert list(tmp_path.iterdir()) == []


def test_undecodable_archive_is_rejected_and_never_overwritten(
    tmp_path, pages, metadata
):
    snapshot_id = save_snapshot(tmp_path, pages, metadata)
    archive_path = tmp_path / f"{snapshot_id}.zip"
    damaged = b"incomplete archive"
    archive_path.write_bytes(damaged)

    with pytest.raises(BronzeStorageError):
        load_snapshot(tmp_path, snapshot_id)
    with pytest.raises(BronzeStorageError):
        save_snapshot(tmp_path, pages, metadata)
    assert archive_path.read_bytes() == damaged
    assert tuple(tmp_path.iterdir()) == (archive_path,)


def test_valid_zip_with_changed_page_is_rejected(tmp_path, pages, metadata):
    snapshot_id = save_snapshot(tmp_path, pages, metadata)
    archive_path = tmp_path / f"{snapshot_id}.zip"
    with ZipFile(archive_path) as archive:
        entries = [(name, archive.read(name)) for name in archive.namelist()]

    with ZipFile(archive_path, "w", compression=ZIP_STORED) as archive:
        for name, data in entries:
            if name == "pages/0.json":
                data = data.replace(b"101.2500", b"99.12500")
            archive.writestr(name, data)
    with ZipFile(archive_path) as archive:
        assert archive.testzip() is None

    with pytest.raises(BronzeStorageError):
        load_snapshot(tmp_path, snapshot_id)


@pytest.mark.parametrize(
    ("offset", "value"),
    [(6, 255), (8, 32)],  # Unsupported extract version and patched-data flag.
)
def test_invalid_zip_header_is_reported_as_corruption(
    tmp_path, pages, metadata, offset, value
):
    snapshot_id = save_snapshot(tmp_path, pages, metadata)
    archive_path = tmp_path / f"{snapshot_id}.zip"
    damaged = bytearray(archive_path.read_bytes())
    central_directory = damaged.index(b"PK\x01\x02")
    damaged[central_directory + offset] = value
    archive_path.write_bytes(damaged)

    with pytest.raises(BronzeStorageError):
        load_snapshot(tmp_path, snapshot_id)
    with pytest.raises(BronzeStorageError):
        save_snapshot(tmp_path, pages, metadata)
    assert archive_path.read_bytes() == damaged


@pytest.mark.parametrize(
    "snapshot_id",
    ["", "../outside", "a" * 63, "A" * 64, "z" * 64, "a" * 64 + ".zip"],
)
def test_invalid_id_is_rejected(tmp_path, snapshot_id):
    with pytest.raises(BronzeStorageError):
        load_snapshot(tmp_path, snapshot_id)


def test_concurrent_writers_publish_single_snapshot(
    tmp_path, pages, metadata, monkeypatch
):
    link = iss_bronze.os.link
    barrier = Barrier(2, timeout=5)

    def simultaneous_link(source, destination):
        barrier.wait()
        return link(source, destination)

    monkeypatch.setattr(iss_bronze.os, "link", simultaneous_link)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(save_snapshot, tmp_path, pages, metadata)
        second = executor.submit(save_snapshot, tmp_path, pages, metadata)
        snapshot_id = first.result()
        assert second.result() == snapshot_id

    assert {file.name for file in tmp_path.iterdir()} == {f"{snapshot_id}.zip"}
    assert load_snapshot(tmp_path, snapshot_id).pages == pages
