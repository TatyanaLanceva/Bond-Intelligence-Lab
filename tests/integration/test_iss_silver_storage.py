"""Synthetic tests for atomic Silver snapshot storage."""

import errno
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zipfile import ZIP_STORED, ZipFile

import pytest

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    PriceUnit,
    TradingStatus,
    VolumeUnit,
)
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data import iss_silver_storage
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    SilverStorageError,
    load_silver_dataset,
    save_silver_dataset,
)


@pytest.fixture
def metadata():
    return SourceMetadata(
        source_id="synthetic",
        dataset_id="daily-history",
        retrieved_at=datetime(2026, 1, 5, 12, tzinfo=timezone(timedelta(hours=3))),
        event_at=datetime(2026, 1, 5, 8, tzinfo=timezone.utc),
        schema_version="synthetic-v1",
        provenance="Синтетический набор",
        delay_seconds=0,
    )


def _session(metadata, *, secid, trade_date, status, **overrides):
    values = {
        "secid": secid,
        "boardid": "BOARD",
        "trade_date": trade_date,
        "trading_status": status,
        "price_unit": PriceUnit.PERCENT_OF_NOMINAL,
        "open_price": None,
        "high_price": None,
        "low_price": None,
        "close_price": None,
        "weighted_avg_price": None,
        "volume": None,
        "volume_unit": VolumeUnit.SECURITIES,
        "turnover": None,
        "settlement_currency": "RUB",
        "num_trades": None,
        "nominal": None,
        "accrued_interest": None,
        "metadata": replace(metadata, data_date=trade_date),
    }
    values.update(overrides)
    return DailyMarketSession(**values)


@pytest.fixture
def dataset(metadata):
    return SilverDataset(
        metadata=metadata,
        sessions=(
            _session(
                metadata,
                secid="000001",
                trade_date=date(2026, 1, 2),
                status=TradingStatus.TRADED,
                close_price=Decimal("100.1234500"),
                volume=Decimal(0),
                num_trades=2,
                nominal=Decimal("1000"),
                accrued_interest=Decimal("1E-7"),
            ),
            _session(
                metadata,
                secid="000002",
                trade_date=date(2026, 1, 3),
                status=TradingStatus.UNKNOWN,
                turnover=Decimal("0"),
            ),
        ),
    )


def test_round_trip_preserves_decimal_metadata_and_member_layout(tmp_path, dataset):
    snapshot_id = save_silver_dataset(tmp_path, dataset)
    archive_path = tmp_path / f"{snapshot_id}.zip"

    with ZipFile(archive_path) as archive:
        assert archive.namelist() == ["manifest.json", "sessions.jsonl"]
        assert all(member.compress_type == ZIP_STORED for member in archive.infolist())
        raw_sessions = archive.read("sessions.jsonl")
        assert b"100.1234500" in raw_sessions
        assert b"1E-7" in raw_sessions

    assert load_silver_dataset(tmp_path, snapshot_id) == dataset


def test_empty_dataset_is_stored_and_loaded(tmp_path, metadata):
    dataset = SilverDataset(metadata=metadata, sessions=())

    snapshot_id = save_silver_dataset(tmp_path, dataset)

    assert load_silver_dataset(tmp_path, snapshot_id) == dataset


def test_repeat_does_not_rewrite_existing_snapshot(tmp_path, dataset, monkeypatch):
    snapshot_id = save_silver_dataset(tmp_path, dataset)
    archive_path = tmp_path / f"{snapshot_id}.zip"
    original = archive_path.read_bytes()
    original_inode = archive_path.stat().st_ino

    def unexpected_write(*args, **kwargs):
        pytest.fail("Existing Silver snapshot should be reused")

    monkeypatch.setattr(iss_silver_storage, "NamedTemporaryFile", unexpected_write)
    assert save_silver_dataset(tmp_path, dataset) == snapshot_id
    assert archive_path.read_bytes() == original
    assert archive_path.stat().st_ino == original_inode


def test_provenance_mismatch_is_rejected(tmp_path, dataset):
    session = replace(
        dataset.sessions[0],
        metadata=replace(dataset.sessions[0].metadata, source_id="other"),
    )
    invalid = replace(dataset, sessions=(session, *dataset.sessions[1:]))

    with pytest.raises(SilverStorageError, match="provenance"):
        save_silver_dataset(tmp_path, invalid)


def test_corrupt_sessions_are_rejected_and_existing_file_is_preserved(
    tmp_path, dataset
):
    snapshot_id = save_silver_dataset(tmp_path, dataset)
    archive_path = tmp_path / f"{snapshot_id}.zip"
    with ZipFile(archive_path) as archive:
        manifest = archive.read("manifest.json")
        sessions = archive.read("sessions.jsonl").replace(b"100.1234500", b"99.0")
    with ZipFile(archive_path, "w", compression=ZIP_STORED) as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr("sessions.jsonl", sessions)

    with pytest.raises(SilverStorageError, match="checksum"):
        load_silver_dataset(tmp_path, snapshot_id)
    damaged = archive_path.read_bytes()
    with pytest.raises(SilverStorageError):
        save_silver_dataset(tmp_path, dataset)
    assert archive_path.read_bytes() == damaged


@pytest.mark.parametrize(
    "snapshot_id", ["", "../outside", "a" * 63, "A" * 64, "z" * 64]
)
def test_invalid_snapshot_id_is_rejected(tmp_path, snapshot_id):
    with pytest.raises(SilverStorageError, match="snapshot ID"):
        load_silver_dataset(tmp_path, snapshot_id)


def test_fsync_failure_cleans_temporary_file(tmp_path, dataset, monkeypatch):
    def fail_fsync(fd):
        raise OSError(errno.ENOSPC, "synthetic disk space failure")

    monkeypatch.setattr(iss_silver_storage.os, "fsync", fail_fsync)
    with pytest.raises(OSError, match="synthetic disk space failure"):
        save_silver_dataset(tmp_path, dataset)

    assert list(tmp_path.iterdir()) == []


def test_publication_failure_cleans_temporary_file(tmp_path, dataset, monkeypatch):
    def fail_link(source, destination):
        with ZipFile(source) as archive:
            assert archive.testzip() is None
        raise OSError(errno.EIO, "synthetic publication failure")

    monkeypatch.setattr(iss_silver_storage.os, "link", fail_link)
    with pytest.raises(OSError, match="synthetic publication failure"):
        save_silver_dataset(tmp_path, dataset)

    assert list(tmp_path.iterdir()) == []


def test_malformed_archive_is_reported_as_storage_error(tmp_path, dataset):
    snapshot_id = save_silver_dataset(tmp_path, dataset)
    archive_path = tmp_path / f"{snapshot_id}.zip"
    archive_path.write_bytes(b"not a zip")

    with pytest.raises(SilverStorageError):
        load_silver_dataset(tmp_path, snapshot_id)
