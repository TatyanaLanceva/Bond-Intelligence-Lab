"""Strict offline parser for compact ISS JSON blocks.

This module preserves source values, not domain semantics. It performs no I/O
and grants no permission to obtain or use market data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


class IssParseError(ValueError):
    """Invalid or unsupported ISS payload."""


class InvalidJsonError(IssParseError):
    """Invalid JSON syntax, encoding, or duplicate object key."""


class InvalidTableError(IssParseError):
    """Malformed or missing named table."""


class MissingColumnsError(InvalidTableError):
    """Required column absent."""


class DuplicateColumnError(InvalidTableError):
    """A column name occurs more than once."""


class ColumnMismatchError(InvalidTableError):
    """A row has the wrong number of cells."""


class PaginationError(IssParseError):
    """Invalid or inconsistent cursor for a complete history page."""


@dataclass(frozen=True, slots=True)
class IssTable:
    """A validated compact table; row values retain their JSON types."""

    name: str
    columns: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]
    metadata: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class IssCursor:
    """Validated offsets for one page, not a guarantee of snapshot stability."""

    index: int
    total: int
    page_size: int

    @property
    def next_start(self) -> int | None:
        end = self.index + self.page_size
        return end if end < self.total else None


@dataclass(frozen=True, slots=True)
class IssPage:
    table: IssTable
    cursor: IssCursor | None


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            raise InvalidJsonError(f"Duplicate JSON key: {name!r}")
        result[name] = value
    return result


def _reject_constant(value: str) -> Any:
    raise InvalidJsonError(f"Non-standard JSON numeric constant: {value}")


def _decode_decimal(value: str) -> Decimal:
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise InvalidJsonError("Invalid JSON decimal") from exc
    if not result.is_finite():
        raise InvalidJsonError("Non-finite JSON decimal")
    return result


def _decode(payload: str | bytes) -> dict[str, Any]:
    if not isinstance(payload, (str, bytes)):
        raise TypeError("Expected original JSON text or UTF-8 bytes, not decoded data")
    try:
        raw = payload.decode("utf-8") if isinstance(payload, bytes) else payload
        result = json.loads(
            raw,
            parse_float=_decode_decimal,
            parse_constant=_reject_constant,
            object_pairs_hook=_unique_object,
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise InvalidJsonError("Malformed JSON or UTF-8 input") from exc
    except ValueError as exc:
        if isinstance(exc, InvalidJsonError):
            raise
        raise InvalidJsonError("Invalid JSON numeric input") from exc
    if not isinstance(result, dict):
        raise InvalidJsonError("ISS response must be a JSON object")
    return result


def _table(
    document: dict[str, Any], name: str, required: tuple[str, ...]
) -> IssTable:
    block = document.get(name)
    if not isinstance(block, dict):
        raise InvalidTableError(f"Missing or malformed ISS block: {name!r}")
    columns = block.get("columns")
    if not isinstance(columns, list) or not columns:
        raise InvalidTableError(f"{name}: expected nonempty columns array")
    if any(not isinstance(c, str) or not c.strip() for c in columns):
        raise InvalidTableError(f"{name}: invalid column name")
    if len(set(columns)) != len(columns):
        raise DuplicateColumnError(f"{name}: duplicate column name")
    missing = [c for c in required if c not in columns]
    if missing:
        raise MissingColumnsError(f"{name}: missing columns {missing!r}")
    data = block.get("data")
    if not isinstance(data, list):
        raise InvalidTableError(f"{name}: expected data array")
    rows: list[dict[str, Any]] = []
    for i, row in enumerate(data):
        if not isinstance(row, list):
            raise InvalidTableError(f"{name}: row {i} is not an array")
        if len(row) != len(columns):
            raise ColumnMismatchError(f"{name}: wrong column count in row {i}")
        if any(isinstance(v, (dict, list)) for v in row):
            raise InvalidTableError(f"{name}: non-scalar cell in row {i}")
        rows.append(dict(zip(columns, row, strict=True)))
    metadata = block.get("metadata")
    if "metadata" in block and not isinstance(metadata, dict):
        raise InvalidTableError(f"{name}: metadata must be an object when present")
    return IssTable(name, tuple(columns), tuple(rows), metadata)


def _cursor(
    document: dict[str, Any], table: IssTable, required: bool
) -> IssCursor | None:
    name = f"{table.name}.cursor"
    if name not in document:
        if required:
            raise PaginationError(f"Missing required cursor: {name!r}")
        return None
    try:
        cursor_table = _table(document, name, ("INDEX", "TOTAL", "PAGESIZE"))
    except InvalidTableError as exc:
        raise PaginationError(f"Malformed cursor: {name!r}") from exc
    if len(cursor_table.rows) != 1:
        raise PaginationError("Cursor must contain exactly one row")
    row = cursor_table.rows[0]
    index, total, page_size = (row[k] for k in ("INDEX", "TOTAL", "PAGESIZE"))
    if any(type(v) is not int or v < 0 for v in (index, total, page_size)):
        raise PaginationError("Cursor values must be nonnegative JSON integers")
    if index > total or (index < total and page_size == 0):
        raise PaginationError("Invalid cursor bounds or zero nonterminal page size")
    expected = min(page_size, total - index)
    if len(table.rows) != expected:
        raise PaginationError("Page length does not agree with cursor bounds")
    return IssCursor(index, total, page_size)


def parse_iss_response(
    payload: str | bytes,
    *,
    block: str = "history",
    required_columns: tuple[str, ...] = (),
    require_cursor: bool = False,
) -> IssPage:
    """Decode compact named blocks without interpreting financial field values.

    Empty tables are valid. The cursor, if present, must describe the selected
    complete page. Missing optional cursor means unknown pagination, not EOF.
    Extended ISS JSON, filtered/partial pages and already-decoded input are
    deliberately unsupported. The caller must handle authorization, requested
    offsets, changes across pages, transport limits and source-field mapping.
    """
    if not isinstance(block, str) or not block.strip():
        raise ValueError("block must be a nonempty string")
    if not isinstance(required_columns, tuple) or any(
        not isinstance(c, str) or not c.strip() for c in required_columns
    ):
        raise TypeError("required_columns must be a tuple of nonempty strings")
    if type(require_cursor) is not bool:
        raise TypeError("require_cursor must be bool")
    document = _decode(payload)
    table = _table(document, block, required_columns)
    return IssPage(table, _cursor(document, table, require_cursor))
