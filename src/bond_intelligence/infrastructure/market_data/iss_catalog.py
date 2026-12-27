"""Read local ISS securities pages without inferring the market scope."""

import re
from dataclasses import dataclass
from hashlib import sha256

from bond_intelligence.domain.validators import validate_isin_check_digit

from .iss_parser import IssCursor, parse_iss_extended_response, parse_iss_response

MAX_REFERENCE_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Listing:
    secid: str
    boardid: str
    isin: str | None
    short_name: str | None


@dataclass(frozen=True, slots=True)
class CatalogPage:
    listings: tuple[Listing, ...]
    cursor: IssCursor | None
    digest: str


def _identifier(value: object, pattern: str, name: str) -> str:
    if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
        raise ValueError(f"Invalid {name} in securities row")
    return value


def _text(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("Invalid text in securities row")
    return value


def read_catalog_page(data: bytes, *, extended: bool = False) -> CatalogPage:
    """Retain board identity and pagination evidence without extrapolation."""
    if type(data) is not bytes or len(data) > MAX_REFERENCE_BYTES:
        raise ValueError("Expected up to 4 MiB of original securities bytes")
    parser = parse_iss_extended_response if extended else parse_iss_response
    page = parser(data, block="securities", required_columns=("SECID", "BOARDID"))
    if len(page.table.rows) > 1000:
        raise ValueError("At most 1000 rows per reference page")
    listings = []
    for row in page.table.rows:
        isin = _text(row.get("ISIN"))
        listings.append(
            Listing(
                secid=_identifier(row["SECID"], r"[A-Z0-9][A-Z0-9_.-]{0,31}", "SECID"),
                boardid=_identifier(row["BOARDID"], r"[A-Z0-9]{1,16}", "BOARDID"),
                isin=None if isin is None else validate_isin_check_digit(isin),
                short_name=_text(row.get("SHORTNAME")),
            )
        )
    return CatalogPage(tuple(listings), page.cursor, sha256(data).hexdigest())
