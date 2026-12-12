"""Bounded parsing boundary for a non-paginated ISS securities response.

The reference service is intentionally separate from current quotes and daily
history.  It preserves the exact response bytes, limits the number of rows and
does not infer bond semantics.  Callers may pass the validated table to the
existing ``iss_reference_mapper`` only after confirming current source-field
semantics.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .iss_parser import (
    IssPage,
    IssParseError,
    IssTable,
    parse_iss_extended_response,
    parse_iss_response,
)


class MoexIssReferenceError(ValueError):
    """The MOEX ISS securities response violates the reference contract."""


@dataclass(frozen=True, slots=True)
class MoexIssReference:
    """Validated securities table plus the exact original response bytes."""

    raw: bytes
    securities: IssTable

    def __post_init__(self) -> None:
        if type(self.raw) is not bytes:
            raise TypeError("raw must be original response bytes")
        if not isinstance(self.securities, IssTable):
            raise TypeError("securities must be IssTable")
        if self.securities.name != "securities":
            raise ValueError("securities table must be named securities")

    @property
    def row_count(self) -> int:
        """Return the number of discovered security rows."""

        return len(self.securities.rows)

    @property
    def secids(self) -> tuple[str, ...]:
        """Return nonempty SECID values without selecting a primary board."""

        return tuple(row["SECID"] for row in self.securities.rows)


def parse_moex_iss_reference(
    payload: bytes,
    *,
    extended: bool = False,
    max_rows: int = 1_000,
) -> MoexIssReference:
    """Parse one compact or extended ISS ``securities`` response."""

    if type(payload) is not bytes:
        raise TypeError("payload must be original response bytes")
    if type(extended) is not bool:
        raise TypeError("extended must be bool")
    if type(max_rows) is not int or max_rows <= 0:
        raise ValueError("max_rows must be a positive integer")

    parser: Callable[..., IssPage] = (
        parse_iss_extended_response if extended else parse_iss_response
    )
    try:
        securities = parser(
            payload,
            block="securities",
            required_columns=("SECID",),
        ).table
    except IssParseError as exc:
        raise MoexIssReferenceError(
            "Invalid MOEX ISS securities reference response"
        ) from exc

    if len(securities.rows) > max_rows:
        raise MoexIssReferenceError("Securities reference row limit exceeded")
    for index, row in enumerate(securities.rows):
        value: Any = row.get("SECID")
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise MoexIssReferenceError(f"Invalid SECID at securities row {index}")
    return MoexIssReference(raw=payload, securities=securities)


class MoexIssReferenceService:
    """Injectable fetch-and-parse boundary for bounded SECID discovery."""

    def __init__(
        self,
        fetch: Callable[[], bytes],
        *,
        extended: bool = False,
        max_rows: int = 1_000,
    ) -> None:
        if not callable(fetch):
            raise TypeError("fetch must be callable")
        if type(extended) is not bool:
            raise TypeError("extended must be bool")
        if type(max_rows) is not int or max_rows <= 0:
            raise ValueError("max_rows must be a positive integer")
        self._fetch = fetch
        self._extended = extended
        self._max_rows = max_rows

    def fetch(self) -> MoexIssReference:
        """Fetch and parse one bounded response, preserving original bytes."""

        payload = self._fetch()
        return parse_moex_iss_reference(
            payload,
            extended=self._extended,
            max_rows=self._max_rows,
        )


__all__ = [
    "MoexIssReference",
    "MoexIssReferenceError",
    "MoexIssReferenceService",
    "parse_moex_iss_reference",
]
