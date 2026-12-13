"""Bounded parsing of one current MOEX ISS quote response.

The service is deliberately separate from the history collector.  It keeps
the original response bytes, validates the compact/extended ISS blocks and
does not infer price units, currencies or trading semantics.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .iss_parser import (
    InvalidTableError,
    IssPage,
    IssParseError,
    IssTable,
    parse_iss_extended_response,
    parse_iss_response,
)


class MoexIssQuoteError(ValueError):
    """The current quote response is missing or violates its contract."""


@dataclass(frozen=True, slots=True)
class MoexIssCurrentQuote:
    """Validated current quote tables plus the exact original response bytes."""

    raw: bytes
    marketdata: IssTable
    securities: IssTable | None = None
    marketdata_yields: IssTable | None = None

    def __post_init__(self) -> None:
        if type(self.raw) is not bytes:
            raise TypeError("raw must be original response bytes")
        if not isinstance(self.marketdata, IssTable):
            raise TypeError("marketdata must be IssTable")
        if self.marketdata.name != "marketdata":
            raise ValueError("marketdata table must be named marketdata")
        for name in ("securities", "marketdata_yields"):
            table = getattr(self, name)
            if table is not None and not isinstance(table, IssTable):
                raise TypeError(f"{name} must be IssTable or None")
        if self.securities is not None and self.securities.name != "securities":
            raise ValueError("securities table must be named securities")
        if (
            self.marketdata_yields is not None
            and self.marketdata_yields.name != "marketdata_yields"
        ):
            raise ValueError("yield table must be named marketdata_yields")

    @property
    def marketdata_rows(self) -> int:
        """Return the number of board-aware quote rows."""

        return len(self.marketdata.rows)


def _optional_table(
    payload: bytes,
    *,
    name: str,
    parser: Callable[..., IssPage],
    extended: bool,
) -> IssTable | None:
    try:
        page = parser(payload, block=name)
    except InvalidTableError as exc:
        expected = (
            f"Missing ISS extended block: {name!r}"
            if extended
            else f"Missing or malformed ISS block: {name!r}"
        )
        if str(exc) == expected:
            return None
        raise
    return page.table


def parse_moex_iss_current_quote(
    payload: bytes,
    *,
    extended: bool = False,
    max_rows: int = 10_000,
) -> MoexIssCurrentQuote:
    """Parse one current quote response without assigning financial semantics."""

    if type(payload) is not bytes:
        raise TypeError("payload must be original response bytes")
    if type(extended) is not bool:
        raise TypeError("extended must be bool")
    if type(max_rows) is not int or max_rows <= 0:
        raise ValueError("max_rows must be a positive integer")

    parser = parse_iss_extended_response if extended else parse_iss_response
    try:
        marketdata = parser(
            payload,
            block="marketdata",
            required_columns=("SECID", "BOARDID"),
        ).table
        securities = _optional_table(
            payload,
            name="securities",
            parser=parser,
            extended=extended,
        )
        yields = _optional_table(
            payload,
            name="marketdata_yields",
            parser=parser,
            extended=extended,
        )
    except IssParseError as exc:
        raise MoexIssQuoteError("Invalid current MOEX ISS quote response") from exc

    for table in (marketdata, securities, yields):
        if table is not None and len(table.rows) > max_rows:
            raise MoexIssQuoteError(f"{table.name} row limit exceeded")
    return MoexIssCurrentQuote(
        raw=payload,
        marketdata=marketdata,
        securities=securities,
        marketdata_yields=yields,
    )


class MoexIssCurrentQuoteService:
    """Injectable current-quote fetch and parser boundary."""

    def __init__(
        self,
        fetch: Callable[[], bytes],
        *,
        extended: bool = False,
        max_rows: int = 10_000,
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

    def fetch(self) -> MoexIssCurrentQuote:
        """Fetch and parse one response, preserving its original bytes."""

        payload = self._fetch()
        return parse_moex_iss_current_quote(
            payload,
            extended=self._extended,
            max_rows=self._max_rows,
        )


__all__ = [
    "MoexIssCurrentQuote",
    "MoexIssCurrentQuoteService",
    "MoexIssQuoteError",
    "parse_moex_iss_current_quote",
]
