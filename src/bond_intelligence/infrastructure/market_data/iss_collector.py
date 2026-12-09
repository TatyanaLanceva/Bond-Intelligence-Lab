"""Bounded ISS pagination using an injected transport, with no HTTP client."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .iss_parser import IssParseError, parse_iss_response


class CollectionError(ValueError):
    """Collection cannot be certified complete."""


@dataclass(frozen=True, slots=True)
class CollectionLimits:
    max_pages: int = 100
    max_rows: int = 100_000
    max_page_bytes: int = 4 * 1024 * 1024
    max_total_bytes: int = 64 * 1024 * 1024

    def __post_init__(self) -> None:
        for name in (
            "max_pages",
            "max_rows",
            "max_page_bytes",
            "max_total_bytes",
        ):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class CollectedPages:
    """Complete ordered raw payloads; no inferred domain values."""

    block: str
    columns: tuple[str, ...]
    key_columns: tuple[str, ...]
    payloads: tuple[bytes, ...]
    row_count: int
    total_bytes: int


def collect_pages(
    fetch: Callable[[int], bytes],
    *,
    key_columns: tuple[str, ...],
    block: str = "history",
    limits: CollectionLimits = CollectionLimits(),
) -> CollectedPages:
    """Collect a stable full-page sequence starting at offset zero.

    The caller supplies a transport that returns original UTF-8 bytes for
    exactly the requested offset. This function never opens a connection.
    The caller must enforce source rights and snapshot consistency.
    """
    if not callable(fetch):
        raise TypeError("fetch must be callable")
    if not isinstance(limits, CollectionLimits):
        raise TypeError("limits must be CollectionLimits")
    if not isinstance(block, str) or not block.strip() or block != block.strip():
        raise ValueError("block must be a canonical nonblank string")
    if (
        not isinstance(key_columns, tuple)
        or not key_columns
        or any(
            not isinstance(k, str) or not k.strip() or k != k.strip()
            for k in key_columns
        )
        or len(set(key_columns)) != len(key_columns)
    ):
        raise ValueError("key_columns must contain unique nonblank strings")

    payloads: list[bytes] = []
    seen: set[tuple[str, ...]] = set()
    total_bytes = 0
    expected_total: int | None = None
    expected_size: int | None = None
    expected_columns: tuple[str, ...] = ()
    start = 0

    while len(payloads) < limits.max_pages:
        try:
            payload = fetch(start)
        except Exception as exc:
            raise CollectionError(f"Transport failed at offset {start}") from exc
        if type(payload) is not bytes:
            raise CollectionError(f"Expected raw bytes at offset {start}")
        if len(payload) > limits.max_page_bytes:
            raise CollectionError(f"Page byte limit exceeded at offset {start}")
        total_bytes += len(payload)
        if total_bytes > limits.max_total_bytes:
            raise CollectionError(f"Total byte limit exceeded at offset {start}")
        try:
            page = parse_iss_response(
                payload,
                block=block,
                required_columns=key_columns,
                require_cursor=True,
            )
        except IssParseError as exc:
            raise CollectionError(f"Invalid page at offset {start}") from exc

        cursor = page.cursor
        if cursor is None or cursor.index != start:
            raise CollectionError(f"Unexpected cursor index at offset {start}")
        if expected_total is None:
            expected_total = cursor.total
            expected_size = cursor.page_size
            expected_columns = page.table.columns
            if expected_total > limits.max_rows:
                raise CollectionError("Total row limit exceeded")
            if (
                expected_size
                and (expected_total + expected_size - 1) // expected_size
                > limits.max_pages
            ):
                raise CollectionError("Required page count exceeds limit")
        if (
            cursor.total != expected_total
            or cursor.page_size != expected_size
            or page.table.columns != expected_columns
        ):
            raise CollectionError(f"Cursor or column drift at offset {start}")

        for row in page.table.rows:
            key = tuple(row[k] for k in key_columns)
            if any(
                not isinstance(v, str) or not v.strip() or v != v.strip() for v in key
            ):
                raise CollectionError(f"Invalid row key at offset {start}")
            if key in seen:
                raise CollectionError(f"Duplicate row key at offset {start}")
            seen.add(key)

        payloads.append(payload)
        next_start = cursor.next_start
        if next_start is None:
            if len(seen) != expected_total:
                raise CollectionError("Collected row count differs from TOTAL")
            return CollectedPages(
                block,
                expected_columns,
                key_columns,
                tuple(payloads),
                len(seen),
                total_bytes,
            )
        if next_start <= start:
            raise CollectionError(f"Nonadvancing cursor at offset {start}")
        start = next_start

    raise CollectionError("Page limit exceeded")
