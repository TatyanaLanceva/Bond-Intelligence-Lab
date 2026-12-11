"""Immutable Bronze archives for one non-paginated ISS response.

History collections use :mod:`iss_bronze` because they have validated pages
and cursors.  A current quote has no pagination contract, so it is stored as
one exact response body in a separate, deliberately small archive format.
The module does not open a network connection or decode the response.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from ...domain.source_metadata import SourceMetadata

_FORMAT_VERSION = 1
_MANIFEST = "manifest.json"
_RESPONSE = "response.bin"
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")


class QuoteBronzeStorageError(ValueError):
    """A current-quote Bronze snapshot has invalid structure or contents."""


@dataclass(frozen=True, slots=True)
class QuoteBronzeSnapshot:
    """One verified current-quote response and its source metadata."""

    metadata: SourceMetadata
    payload: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        if type(self.payload) is not bytes or not self.payload:
            raise TypeError("payload must be nonempty original response bytes")


def _metadata_dict(metadata: SourceMetadata) -> dict[str, object]:
    value = asdict(metadata)
    value["retrieved_at"] = metadata.retrieved_at.astimezone(timezone.utc).isoformat()
    if metadata.event_at is not None:
        value["event_at"] = metadata.event_at.astimezone(timezone.utc).isoformat()
    if metadata.data_date is not None:
        value["data_date"] = metadata.data_date.isoformat()
    return value


def _metadata_from_dict(value: object) -> SourceMetadata:
    fields = {
        "source_id",
        "dataset_id",
        "retrieved_at",
        "event_at",
        "data_date",
        "schema_version",
        "provenance",
        "delay_seconds",
    }
    if not isinstance(value, dict) or set(value) != fields:
        raise QuoteBronzeStorageError("Invalid current-quote metadata")
    try:
        event_at_raw = value["event_at"]
        event_at = (
            datetime.fromisoformat(event_at_raw) if event_at_raw is not None else None
        )
        data_date_raw = value["data_date"]
        data_date = (
            date.fromisoformat(data_date_raw) if data_date_raw is not None else None
        )
        return SourceMetadata(
            source_id=value["source_id"],
            dataset_id=value["dataset_id"],
            retrieved_at=datetime.fromisoformat(value["retrieved_at"]),
            event_at=event_at,
            data_date=data_date,
            schema_version=value["schema_version"],
            provenance=value["provenance"],
            delay_seconds=value["delay_seconds"],
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise QuoteBronzeStorageError("Invalid current-quote metadata") from exc


def _manifest_bytes(payload: bytes, metadata: SourceMetadata) -> bytes:
    if type(payload) is not bytes or not payload:
        raise QuoteBronzeStorageError("Expected nonempty original response bytes")
    if not isinstance(metadata, SourceMetadata):
        raise TypeError("metadata must be SourceMetadata")
    manifest = {
        "format_version": _FORMAT_VERSION,
        "source": _metadata_dict(metadata),
        "response": {
            "size": len(payload),
            "sha256": sha256(payload).hexdigest(),
        },
    }
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("ascii")


def save_quote_snapshot(
    root: str | os.PathLike[str], payload: bytes, metadata: SourceMetadata
) -> str:
    """Publish one exact current-quote response atomically.

    The returned identifier is the SHA-256 digest of the canonical manifest.
    Existing snapshots are verified and reused; they are never overwritten.
    """

    if not isinstance(metadata, SourceMetadata):
        raise TypeError("metadata must be SourceMetadata")
    manifest = _manifest_bytes(payload, metadata)
    snapshot_id = sha256(manifest).hexdigest()
    root = Path(root)
    destination = root / f"{snapshot_id}.zip"
    try:
        load_quote_snapshot(root, snapshot_id)
    except FileNotFoundError:
        pass
    else:
        return snapshot_id

    root.mkdir(parents=True, exist_ok=True)
    pending = NamedTemporaryFile(
        dir=root,
        prefix=".iss-quote-",
        suffix=".tmp",
        delete=False,
    )
    try:
        with pending:
            with ZipFile(pending, "w", compression=ZIP_STORED) as archive:
                archive.writestr(_MANIFEST, manifest)
                archive.writestr(_RESPONSE, payload)
            pending.flush()
            os.fsync(pending.fileno())
        try:
            os.link(pending.name, destination)
        except FileExistsError:
            load_quote_snapshot(root, snapshot_id)
    finally:
        Path(pending.name).unlink(missing_ok=True)
    return snapshot_id


def load_quote_snapshot(
    root: str | os.PathLike[str], snapshot_id: str
) -> QuoteBronzeSnapshot:
    """Verify and load one immutable current-quote Bronze archive."""

    if not isinstance(snapshot_id, str) or _SNAPSHOT_ID.fullmatch(snapshot_id) is None:
        raise QuoteBronzeStorageError("Invalid current-quote snapshot ID")
    try:
        with ZipFile(Path(root) / f"{snapshot_id}.zip") as archive:
            members = archive.infolist()
            if [member.filename for member in members] != [_MANIFEST, _RESPONSE]:
                raise QuoteBronzeStorageError("Invalid current-quote archive members")
            if any(
                member.compress_type != ZIP_STORED
                or member.file_size != member.compress_size
                or member.flag_bits
                for member in members
            ):
                raise QuoteBronzeStorageError("Invalid current-quote archive members")

            raw_manifest = archive.read(_MANIFEST)
            if sha256(raw_manifest).hexdigest() != snapshot_id:
                raise QuoteBronzeStorageError(
                    "Current-quote snapshot ID does not match the manifest"
                )
            manifest = json.loads(raw_manifest)
            if (
                not isinstance(manifest, dict)
                or set(manifest) != {"format_version", "source", "response"}
                or type(manifest["format_version"]) is not int
                or manifest["format_version"] != _FORMAT_VERSION
            ):
                raise QuoteBronzeStorageError("Invalid current-quote manifest")

            response = manifest["response"]
            if (
                not isinstance(response, dict)
                or set(response) != {"size", "sha256"}
                or type(response["size"]) is not int
                or response["size"] <= 0
                or not isinstance(response["sha256"], str)
                or re.fullmatch(r"[0-9a-f]{64}", response["sha256"]) is None
            ):
                raise QuoteBronzeStorageError("Invalid current-quote response manifest")

            metadata = _metadata_from_dict(manifest["source"])
            payload = archive.read(_RESPONSE)
            if (
                len(payload) != response["size"]
                or sha256(payload).hexdigest() != response["sha256"]
            ):
                raise QuoteBronzeStorageError(
                    "Current-quote response checksum mismatch"
                )
            if _manifest_bytes(payload, metadata) != raw_manifest:
                raise QuoteBronzeStorageError(
                    "Current-quote manifest does not match contents"
                )
            return QuoteBronzeSnapshot(metadata=metadata, payload=payload)
    except QuoteBronzeStorageError:
        raise
    except (
        BadZipFile,
        EOFError,
        KeyError,
        json.JSONDecodeError,
        NotImplementedError,
        OverflowError,
        RecursionError,
        TypeError,
        UnicodeError,
        ValueError,
    ) as exc:
        raise QuoteBronzeStorageError("Invalid current-quote Bronze snapshot") from exc


__all__ = [
    "QuoteBronzeSnapshot",
    "QuoteBronzeStorageError",
    "load_quote_snapshot",
    "save_quote_snapshot",
]
