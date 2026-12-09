"""Atomic local storage for normalized Silver market sessions."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    PriceUnit,
    TradingStatus,
    VolumeUnit,
)
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_silver import SilverDataset

_FORMAT_VERSION = 1
_MANIFEST = "manifest.json"
_SESSIONS = "sessions.jsonl"
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")
_METADATA_FIELDS = frozenset(
    {
        "source_id",
        "dataset_id",
        "retrieved_at",
        "event_at",
        "data_date",
        "schema_version",
        "provenance",
        "delay_seconds",
    }
)
_SESSION_FIELDS = frozenset(
    {
        "secid",
        "boardid",
        "trade_date",
        "trading_status",
        "price_unit",
        "open_price",
        "high_price",
        "low_price",
        "close_price",
        "weighted_avg_price",
        "volume",
        "volume_unit",
        "turnover",
        "settlement_currency",
        "num_trades",
        "nominal",
        "accrued_interest",
        "metadata",
    }
)


class SilverStorageError(ValueError):
    """A Silver snapshot has invalid structure, identity or contents."""


@dataclass(frozen=True, slots=True)
class _ArchiveParts:
    manifest: bytes
    sessions: bytes


def _metadata_dict(metadata: SourceMetadata) -> dict[str, object]:
    return {
        "source_id": metadata.source_id,
        "dataset_id": metadata.dataset_id,
        "retrieved_at": metadata.retrieved_at.astimezone(timezone.utc).isoformat(),
        "event_at": (
            metadata.event_at.astimezone(timezone.utc).isoformat()
            if metadata.event_at is not None
            else None
        ),
        "data_date": (
            metadata.data_date.isoformat() if metadata.data_date is not None else None
        ),
        "schema_version": metadata.schema_version,
        "provenance": metadata.provenance,
        "delay_seconds": metadata.delay_seconds,
    }


def _decimal_text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _session_dict(session: DailyMarketSession) -> dict[str, object]:
    return {
        "secid": session.secid,
        "boardid": session.boardid,
        "trade_date": session.trade_date.isoformat(),
        "trading_status": session.trading_status.value,
        "price_unit": session.price_unit.value,
        "open_price": _decimal_text(session.open_price),
        "high_price": _decimal_text(session.high_price),
        "low_price": _decimal_text(session.low_price),
        "close_price": _decimal_text(session.close_price),
        "weighted_avg_price": _decimal_text(session.weighted_avg_price),
        "volume": _decimal_text(session.volume),
        "volume_unit": (
            session.volume_unit.value if session.volume_unit is not None else None
        ),
        "turnover": _decimal_text(session.turnover),
        "settlement_currency": session.settlement_currency,
        "num_trades": session.num_trades,
        "nominal": _decimal_text(session.nominal),
        "accrued_interest": _decimal_text(session.accrued_interest),
        "metadata": _metadata_dict(session.metadata),
    }


def _json_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("ascii")


def _sessions_bytes(sessions: tuple[DailyMarketSession, ...]) -> bytes:
    if not sessions:
        return b""
    return b"".join(_json_bytes(_session_dict(session)) + b"\n" for session in sessions)


def _archive_parts(dataset: SilverDataset) -> _ArchiveParts:
    if not isinstance(dataset, SilverDataset):
        raise TypeError("dataset must be SilverDataset")
    if not isinstance(dataset.metadata, SourceMetadata):
        raise TypeError("dataset.metadata must be SourceMetadata")
    if type(dataset.sessions) is not tuple or any(
        not isinstance(session, DailyMarketSession) for session in dataset.sessions
    ):
        raise TypeError("dataset.sessions must be a tuple of DailyMarketSession")

    base_metadata = _metadata_dict(dataset.metadata)
    base_metadata["data_date"] = None
    for session in dataset.sessions:
        session_metadata = _metadata_dict(session.metadata)
        session_metadata["data_date"] = None
        if session_metadata != base_metadata:
            raise SilverStorageError(
                "Session provenance does not match Silver dataset metadata"
            )

    sessions = _sessions_bytes(dataset.sessions)
    manifest = _json_bytes(
        {
            "format_version": _FORMAT_VERSION,
            "metadata": _metadata_dict(dataset.metadata),
            "row_count": len(dataset.sessions),
            "sessions_sha256": sha256(sessions).hexdigest(),
        }
    )
    return _ArchiveParts(manifest, sessions)


def _metadata_from_dict(value: object) -> SourceMetadata:
    if not isinstance(value, dict) or set(value) != _METADATA_FIELDS:
        raise SilverStorageError("Invalid Silver metadata")
    try:
        retrieved_at = datetime.fromisoformat(value["retrieved_at"])
        event_at_raw = value["event_at"]
        event_at = (
            datetime.fromisoformat(event_at_raw) if event_at_raw is not None else None
        )
        data_date_raw = value["data_date"]
        data_date = date.fromisoformat(data_date_raw) if data_date_raw else None
        return SourceMetadata(
            source_id=value["source_id"],
            dataset_id=value["dataset_id"],
            retrieved_at=retrieved_at,
            event_at=event_at,
            data_date=data_date,
            schema_version=value["schema_version"],
            provenance=value["provenance"],
            delay_seconds=value["delay_seconds"],
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise SilverStorageError("Invalid Silver metadata") from exc


def _decimal_from_value(value: object, field: str) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SilverStorageError(f"Invalid Decimal field: {field}")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise SilverStorageError(f"Invalid Decimal field: {field}") from exc
    if not result.is_finite():
        raise SilverStorageError(f"Invalid Decimal field: {field}")
    return result


def _session_from_dict(value: object) -> DailyMarketSession:
    if not isinstance(value, dict) or set(value) != _SESSION_FIELDS:
        raise SilverStorageError("Invalid Silver session fields")
    try:
        volume_unit_raw = value["volume_unit"]
        volume_unit = (
            VolumeUnit(volume_unit_raw) if volume_unit_raw is not None else None
        )
        num_trades = value["num_trades"]
        if type(num_trades) is not int and num_trades is not None:
            raise SilverStorageError("Invalid NUMTRADES in Silver session")
        return DailyMarketSession(
            secid=value["secid"],
            boardid=value["boardid"],
            trade_date=date.fromisoformat(value["trade_date"]),
            trading_status=TradingStatus(value["trading_status"]),
            price_unit=PriceUnit(value["price_unit"]),
            open_price=_decimal_from_value(value["open_price"], "open_price"),
            high_price=_decimal_from_value(value["high_price"], "high_price"),
            low_price=_decimal_from_value(value["low_price"], "low_price"),
            close_price=_decimal_from_value(value["close_price"], "close_price"),
            weighted_avg_price=_decimal_from_value(
                value["weighted_avg_price"], "weighted_avg_price"
            ),
            volume=_decimal_from_value(value["volume"], "volume"),
            volume_unit=volume_unit,
            turnover=_decimal_from_value(value["turnover"], "turnover"),
            settlement_currency=value["settlement_currency"],
            num_trades=num_trades,
            nominal=_decimal_from_value(value["nominal"], "nominal"),
            accrued_interest=_decimal_from_value(
                value["accrued_interest"], "accrued_interest"
            ),
            metadata=_metadata_from_dict(value["metadata"]),
        )
    except SilverStorageError:
        raise
    except (TypeError, ValueError, OverflowError) as exc:
        raise SilverStorageError("Invalid Silver session") from exc


def save_silver_dataset(root: Path, dataset: SilverDataset) -> str:
    """Publish a complete Silver dataset atomically and return its snapshot ID."""
    parts = _archive_parts(dataset)
    snapshot_id = sha256(parts.manifest).hexdigest()
    root = Path(root)
    destination = root / f"{snapshot_id}.zip"
    try:
        load_silver_dataset(root, snapshot_id)
    except FileNotFoundError:
        pass
    else:
        return snapshot_id

    root.mkdir(parents=True, exist_ok=True)
    pending = NamedTemporaryFile(
        dir=root, prefix=".silver-", suffix=".tmp", delete=False
    )
    try:
        with pending:
            with ZipFile(pending, "w", compression=ZIP_STORED) as archive:
                archive.writestr(_MANIFEST, parts.manifest)
                archive.writestr(_SESSIONS, parts.sessions)
            pending.flush()
            os.fsync(pending.fileno())
        try:
            os.link(pending.name, destination)
        except FileExistsError:
            load_silver_dataset(root, snapshot_id)
    finally:
        Path(pending.name).unlink(missing_ok=True)
    return snapshot_id


def load_silver_dataset(root: Path, snapshot_id: str) -> SilverDataset:
    """Verify and load one immutable Silver archive."""
    if not isinstance(snapshot_id, str) or not _SNAPSHOT_ID.fullmatch(snapshot_id):
        raise SilverStorageError("Invalid Silver snapshot ID")
    try:
        with ZipFile(Path(root) / f"{snapshot_id}.zip") as archive:
            members = archive.infolist()
            if [member.filename for member in members] != [_MANIFEST, _SESSIONS] or any(
                member.compress_type != ZIP_STORED
                or member.file_size != member.compress_size
                or member.flag_bits
                for member in members
            ):
                raise SilverStorageError("Invalid Silver archive members")
            raw_manifest = archive.read(_MANIFEST)
            if sha256(raw_manifest).hexdigest() != snapshot_id:
                raise SilverStorageError("Silver snapshot ID does not match manifest")
            manifest = json.loads(raw_manifest)
            if (
                not isinstance(manifest, dict)
                or set(manifest)
                != {
                    "format_version",
                    "metadata",
                    "row_count",
                    "sessions_sha256",
                }
                or manifest["format_version"] != _FORMAT_VERSION
                or type(manifest["row_count"]) is not int
                or manifest["row_count"] < 0
                or not isinstance(manifest["sessions_sha256"], str)
            ):
                raise SilverStorageError("Invalid Silver manifest")
            metadata = _metadata_from_dict(manifest["metadata"])
            sessions_raw = archive.read(_SESSIONS)
            if sha256(sessions_raw).hexdigest() != manifest["sessions_sha256"]:
                raise SilverStorageError("Silver sessions checksum mismatch")
            if sessions_raw and not sessions_raw.endswith(b"\n"):
                raise SilverStorageError("Silver JSONL must end with a newline")
            sessions = tuple(
                _session_from_dict(json.loads(line))
                for line in sessions_raw.splitlines()
                if line
            )
            dataset = SilverDataset(metadata, sessions)
            if len(sessions) != manifest["row_count"]:
                raise SilverStorageError("Silver row count mismatch")
            if _sessions_bytes(sessions) != sessions_raw:
                raise SilverStorageError("Silver JSONL is not canonical")
            if _archive_parts(dataset).manifest != raw_manifest:
                raise SilverStorageError("Silver manifest does not match contents")
            return dataset
    except SilverStorageError:
        raise
    except (
        BadZipFile,
        EOFError,
        InvalidOperation,
        KeyError,
        NotImplementedError,
        OverflowError,
        RecursionError,
        TypeError,
        ValueError,
    ) as exc:
        raise SilverStorageError("Invalid Silver snapshot") from exc
