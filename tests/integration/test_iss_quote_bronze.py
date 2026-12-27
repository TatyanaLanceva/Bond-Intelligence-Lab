"""Synthetic tests for immutable current-quote Bronze storage."""

import errno
import json
from datetime import datetime, timedelta, timezone
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data import iss_quote_bronze
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    QuoteBronzeStorageError,
    load_quote_snapshot,
    save_quote_snapshot,
)


@pytest.fixture
def metadata():
    return SourceMetadata(
        source_id="synthetic",
        dataset_id="current-quote",
        retrieved_at=datetime(2026, 1, 5, 12, tzinfo=timezone(timedelta(hours=3))),
        schema_version="synthetic-current-v1",
        provenance="synthetic fixture",
    )


@pytest.fixture
def payload():
    return (
        b'{"marketdata":{"columns":["SECID","BOARDID","LAST"],'
        b'"data":[["SYNTH","TQOB",101.25]]}}'
    )


def test_round_trip_preserves_exact_response_and_metadata(tmp_path, payload, metadata):
    snapshot_id = save_quote_snapshot(tmp_path, payload, metadata)
    archive_path = tmp_path / f"{snapshot_id}.zip"

    with ZipFile(archive_path) as archive:
        assert archive.namelist() == ["manifest.json", "response.bin"]
        assert all(member.compress_type == ZIP_STORED for member in archive.infolist())
        assert archive.read("response.bin") == payload

    restored = load_quote_snapshot(tmp_path, snapshot_id)
    assert restored.payload is not payload
    assert restored.payload == payload
    assert restored.metadata == metadata


def test_repeat_does_not_rewrite_existing_snapshot(
    tmp_path, payload, metadata, monkeypatch
):
    snapshot_id = save_quote_snapshot(tmp_path, payload, metadata)
    archive_path = tmp_path / f"{snapshot_id}.zip"
    original = archive_path.read_bytes()
    original_inode = archive_path.stat().st_ino

    def unexpected_write(*args, **kwargs):
        pytest.fail("Existing quote snapshot should be reused")

    monkeypatch.setattr(iss_quote_bronze, "NamedTemporaryFile", unexpected_write)
    assert save_quote_snapshot(tmp_path, payload, metadata) == snapshot_id
    assert archive_path.read_bytes() == original
    assert archive_path.stat().st_ino == original_inode


def test_retrieval_time_changes_snapshot_identity(tmp_path, payload, metadata):
    first = save_quote_snapshot(tmp_path, payload, metadata)
    later = metadata.__class__(
        source_id=metadata.source_id,
        dataset_id=metadata.dataset_id,
        retrieved_at=metadata.retrieved_at + timedelta(seconds=1),
        schema_version=metadata.schema_version,
        provenance=metadata.provenance,
    )

    second = save_quote_snapshot(tmp_path, payload, later)

    assert second != first
    assert load_quote_snapshot(tmp_path, second).metadata == later


def test_corrupt_response_is_rejected_and_not_overwritten(tmp_path, payload, metadata):
    snapshot_id = save_quote_snapshot(tmp_path, payload, metadata)
    archive_path = tmp_path / f"{snapshot_id}.zip"
    with ZipFile(archive_path) as archive:
        manifest = archive.read("manifest.json")

    with ZipFile(archive_path, "w", compression=ZIP_STORED) as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr("response.bin", payload.replace(b"101.25", b"99.0"))

    with pytest.raises(QuoteBronzeStorageError, match="checksum"):
        load_quote_snapshot(tmp_path, snapshot_id)
    damaged = archive_path.read_bytes()
    with pytest.raises(QuoteBronzeStorageError):
        save_quote_snapshot(tmp_path, payload, metadata)
    assert archive_path.read_bytes() == damaged


def test_fsync_failure_cleans_temporary_file(tmp_path, payload, metadata, monkeypatch):
    def fail_fsync(fd):
        raise OSError(errno.ENOSPC, "synthetic disk space failure")

    monkeypatch.setattr(iss_quote_bronze.os, "fsync", fail_fsync)
    with pytest.raises(OSError, match="synthetic disk space failure"):
        save_quote_snapshot(tmp_path, payload, metadata)

    assert list(tmp_path.iterdir()) == []


def test_publication_failure_cleans_temporary_file(
    tmp_path, payload, metadata, monkeypatch
):
    def fail_link(source, destination):
        with ZipFile(source) as archive:
            assert archive.testzip() is None
        raise OSError(errno.EIO, "synthetic publication failure")

    monkeypatch.setattr(iss_quote_bronze.os, "link", fail_link)
    with pytest.raises(OSError, match="synthetic publication failure"):
        save_quote_snapshot(tmp_path, payload, metadata)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("snapshot_id", ["", "../outside", "a" * 63, "A" * 64])
def test_invalid_snapshot_id_is_rejected(tmp_path, snapshot_id):
    with pytest.raises(QuoteBronzeStorageError, match="snapshot ID"):
        load_quote_snapshot(tmp_path, snapshot_id)


def test_empty_or_nonbytes_payload_is_rejected(tmp_path, metadata):
    with pytest.raises(QuoteBronzeStorageError, match="nonempty"):
        save_quote_snapshot(tmp_path, b"", metadata)
    with pytest.raises(QuoteBronzeStorageError, match="nonempty"):
        save_quote_snapshot(tmp_path, "not bytes", metadata)


def test_compressed_version_round_trip_and_legacy_compatibility(tmp_path, metadata):
    raw = b"synthetic response " * 10000
    old = save_quote_snapshot(tmp_path, raw, metadata)
    new = save_quote_snapshot(tmp_path, raw, metadata, compress=True)
    assert old != new
    old_path = tmp_path / f"{old}.zip"
    new_path = tmp_path / f"{new}.zip"
    with ZipFile(new_path) as archive:
        assert archive.getinfo("manifest.json").compress_type == ZIP_STORED
        assert archive.getinfo("response.bin").compress_type == ZIP_DEFLATED
        assert json.loads(archive.read("manifest.json"))["format_version"] == 2
    assert new_path.stat().st_size < old_path.stat().st_size
    assert load_quote_snapshot(tmp_path, old).payload == raw
    restored = load_quote_snapshot(tmp_path, new)
    assert restored.payload == raw
    assert restored.metadata == metadata
    before = new_path.read_bytes()
    assert save_quote_snapshot(tmp_path, raw, metadata, compress=True) == new
    assert new_path.read_bytes() == before


def test_compressed_corrupt_payload_is_rejected(tmp_path, metadata, payload):
    snapshot = save_quote_snapshot(tmp_path, payload, metadata, compress=True)
    path = tmp_path / f"{snapshot}.zip"
    with ZipFile(path) as archive:
        manifest = archive.read("manifest.json")
    with ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr(
            "response.bin", b"x" * len(payload), compress_type=ZIP_DEFLATED
        )
    with pytest.raises(QuoteBronzeStorageError, match="checksum"):
        load_quote_snapshot(tmp_path, snapshot)


def test_compressed_size_limit(tmp_path, metadata, monkeypatch):
    monkeypatch.setattr(iss_quote_bronze, "_MAX_COMPRESSED_PAYLOAD_BYTES", 10)
    with pytest.raises(QuoteBronzeStorageError, match="raw size limit"):
        save_quote_snapshot(tmp_path, b"x" * 11, metadata, compress=True)
    assert list(tmp_path.iterdir()) == []


def test_compressed_reader_enforces_size_limit(tmp_path, metadata, monkeypatch):
    snapshot = save_quote_snapshot(tmp_path, b"x" * 11, metadata, compress=True)
    monkeypatch.setattr(iss_quote_bronze, "_MAX_COMPRESSED_PAYLOAD_BYTES", 10)
    with pytest.raises(QuoteBronzeStorageError, match="compressed response"):
        load_quote_snapshot(tmp_path, snapshot)


def test_legacy_manifest_cannot_be_repacked_as_compressed(tmp_path, metadata, payload):
    snapshot = save_quote_snapshot(tmp_path, payload, metadata)
    path = tmp_path / f"{snapshot}.zip"
    with ZipFile(path) as archive:
        manifest = archive.read("manifest.json")
    with ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr("response.bin", payload, compress_type=ZIP_DEFLATED)
    with pytest.raises(QuoteBronzeStorageError, match="version 1"):
        load_quote_snapshot(tmp_path, snapshot)
