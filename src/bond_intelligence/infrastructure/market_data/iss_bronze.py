"""Local Bronze bundles for complete collections of original ISS page bytes."""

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
from .iss_collector import CollectedPages

_FORMAT_VERSION = 1
_MANIFEST = "manifest.json"
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")


class BronzeStorageError(ValueError):
    """A Bronze snapshot has an invalid identifier, manifest or contents."""


@dataclass(frozen=True, slots=True)
class BronzeSnapshot:
    metadata: SourceMetadata
    pages: CollectedPages


def _manifest_bytes(pages: CollectedPages, metadata: SourceMetadata) -> bytes:
    if (
        type(pages.payloads) is not tuple
        or not pages.payloads
        or any(type(payload) is not bytes or not payload for payload in pages.payloads)
    ):
        raise BronzeStorageError("Expected a nonempty tuple of original page bytes")
    if type(pages.row_count) is not int or pages.row_count < 0:
        raise BronzeStorageError("Invalid collection row count")
    if type(pages.total_bytes) is not int or pages.total_bytes != sum(
        map(len, pages.payloads)
    ):
        raise BronzeStorageError("Inconsistent collection byte count")
    if (
        not isinstance(pages.block, str)
        or not pages.block.strip()
        or pages.block != pages.block.strip()
    ):
        raise BronzeStorageError("Invalid collection block name")
    for columns in (pages.columns, pages.key_columns):
        if (
            type(columns) is not tuple
            or not columns
            or any(not isinstance(name, str) or not name.strip() for name in columns)
            or len(set(columns)) != len(columns)
        ):
            raise BronzeStorageError("Invalid collection columns")
    if not set(pages.key_columns).issubset(pages.columns):
        raise BronzeStorageError("Collection key columns must be present")

    source = asdict(metadata)
    source["retrieved_at"] = metadata.retrieved_at.astimezone(timezone.utc).isoformat()
    if metadata.event_at is not None:
        source["event_at"] = metadata.event_at.astimezone(timezone.utc).isoformat()
    if metadata.data_date is not None:
        source["data_date"] = metadata.data_date.isoformat()
    manifest = {
        "format_version": _FORMAT_VERSION,
        "source": source,
        "collection": {
            "block": pages.block,
            "columns": pages.columns,
            "key_columns": pages.key_columns,
            "row_count": pages.row_count,
            "total_bytes": pages.total_bytes,
        },
        "pages": [
            {"size": len(payload), "sha256": sha256(payload).hexdigest()}
            for payload in pages.payloads
        ],
    }
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("ascii")


def save_snapshot(root: Path, pages: CollectedPages, metadata: SourceMetadata) -> str:
    """Publish a complete collection atomically and return its snapshot ID."""
    if not isinstance(pages, CollectedPages) or not isinstance(
        metadata, SourceMetadata
    ):
        raise TypeError("Expected CollectedPages and SourceMetadata")
    manifest = _manifest_bytes(pages, metadata)
    snapshot_id = sha256(manifest).hexdigest()
    root = Path(root)
    destination = root / f"{snapshot_id}.zip"
    try:
        load_snapshot(root, snapshot_id)
    except FileNotFoundError:
        pass
    else:
        return snapshot_id

    root.mkdir(parents=True, exist_ok=True)
    pending = NamedTemporaryFile(dir=root, prefix=".iss-", suffix=".tmp", delete=False)
    try:
        with pending:
            with ZipFile(pending, "w", compression=ZIP_STORED) as archive:
                archive.writestr(_MANIFEST, manifest)
                for index, payload in enumerate(pages.payloads):
                    archive.writestr(f"pages/{index}.json", payload)
            pending.flush()
            os.fsync(pending.fileno())
        try:
            os.link(pending.name, destination)
        except FileExistsError:
            load_snapshot(root, snapshot_id)
    finally:
        Path(pending.name).unlink(missing_ok=True)

    return snapshot_id


def load_snapshot(root: Path, snapshot_id: str) -> BronzeSnapshot:
    """Verify the manifest identity and all members before returning the snapshot."""
    if not isinstance(snapshot_id, str) or not _SNAPSHOT_ID.fullmatch(snapshot_id):
        raise BronzeStorageError("Invalid snapshot ID")
    try:
        with ZipFile(Path(root) / f"{snapshot_id}.zip") as archive:
            members = archive.infolist()
            if (
                not members
                or members[0].filename != _MANIFEST
                or any(
                    member.compress_type != ZIP_STORED
                    or member.file_size != member.compress_size
                    or member.flag_bits
                    for member in members
                )
            ):
                raise BronzeStorageError("Invalid Bronze archive members")
            raw_manifest = archive.read(members[0])
            if sha256(raw_manifest).hexdigest() != snapshot_id:
                raise BronzeStorageError("Snapshot ID does not match the manifest")
            manifest = json.loads(raw_manifest)
            if manifest["format_version"] != _FORMAT_VERSION:
                raise BronzeStorageError("Unsupported Bronze format version")
            page_entries = manifest["pages"]
            if not isinstance(page_entries, list) or not page_entries:
                raise BronzeStorageError("Missing Bronze page manifest")
            names = [_MANIFEST, *(f"pages/{i}.json" for i in range(len(page_entries)))]
            if archive.namelist() != names:
                raise BronzeStorageError("Invalid Bronze page order or members")
            if any(
                member.file_size != entry["size"]
                for member, entry in zip(members[1:], page_entries, strict=True)
            ):
                raise BronzeStorageError(
                    "Archive page size does not match the manifest"
                )

            source = manifest["source"]
            source["retrieved_at"] = datetime.fromisoformat(source["retrieved_at"])
            if source["event_at"] is not None:
                source["event_at"] = datetime.fromisoformat(source["event_at"])
            if source["data_date"] is not None:
                source["data_date"] = date.fromisoformat(source["data_date"])
            metadata = SourceMetadata(**source)
            collection = manifest["collection"]
            collection["columns"] = tuple(collection["columns"])
            collection["key_columns"] = tuple(collection["key_columns"])
            pages = CollectedPages(
                payloads=tuple(archive.read(member) for member in members[1:]),
                **collection,
            )
            # Rebuilding verifies all fields and SHA-256 hashes against the bytes
            # without decoding or re-serializing any of the source pages.
            if _manifest_bytes(pages, metadata) != raw_manifest:
                raise BronzeStorageError("Snapshot contents do not match the manifest")
            return BronzeSnapshot(metadata, pages)
    except BronzeStorageError:
        raise
    except (
        BadZipFile,
        EOFError,
        KeyError,
        NotImplementedError,
        OverflowError,
        RecursionError,
        TypeError,
        ValueError,
    ) as exc:
        raise BronzeStorageError("Invalid Bronze snapshot") from exc
