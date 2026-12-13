"""Reconcile local exchange listings and IZI bond cards for one snapshot."""

from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256

from bond_intelligence.domain.validators import validate_calendar_date
from bond_intelligence.infrastructure.market_data.iss_catalog import (
    CatalogPage,
    Listing,
    read_catalog_page,
)
from bond_intelligence.infrastructure.market_data.izi_catalog import parse_catalog_cards

VERSION = "bond-market-catalog-v1"
_BATCH_SIZE = 10
_MAX_FILES = 100
_MAX_LISTINGS = 10_000


def _reference(pages: list[CatalogPage]) -> tuple[dict, list[Listing]]:
    by_board: dict[tuple[str, str], Listing] = {}
    files = []
    for page in pages:
        cursor = page.cursor
        files.append(
            {
                "sha256": page.digest,
                "rows": len(page.listings),
                "cursor": (
                    None
                    if cursor is None
                    else {
                        "index": cursor.index,
                        "total": cursor.total,
                        "page_size": cursor.page_size,
                    }
                ),
            }
        )
        for row in page.listings:
            key = row.secid, row.boardid
            previous = by_board.setdefault(key, row)
            if previous != row:
                raise ValueError("Conflicting rows for one SECID and BOARDID")
            if len(by_board) > _MAX_LISTINGS:
                raise ValueError("Reference listing count exceeds the supported limit")
    if not by_board:
        raise ValueError("Expected at least one bond listing")
    return (
        {
            "scope": "provided_securities_pages",
            "pages": sorted(files, key=lambda row: row["sha256"]),
            "rows": len(by_board),
        },
        [by_board[key] for key in sorted(by_board)],
    )


def _issue(
    secid: str, boards: list[Listing], card: dict | None, card_digests: list[str]
) -> dict:
    isins = sorted({row.isin for row in boards if row.isin is not None})
    if len(isins) > 1:
        status = "moex_isin_conflict"
    elif card is None:
        status = "missing_izi"
    elif not isins or card["isin"] is None:
        status = "secid_only"
    elif card["isin"] != isins[0]:
        status = "izi_isin_conflict"
    else:
        status = "isin_match"
    return {
        "secid": secid,
        "boards": [
            {"boardid": row.boardid, "isin": row.isin, "short_name": row.short_name}
            for row in boards
        ],
        "isin": isins[0] if len(isins) == 1 else None,
        "status": status,
        "izi": card if status in {"isin_match", "secid_only"} else None,
        "izi_sha256": sorted(card_digests),
        "conflicting_izi_isin": (
            card["isin"] if status == "izi_isin_conflict" else None
        ),
    }


def build_catalog(
    reference_files: tuple[bytes, ...],
    *,
    as_of: date,
    card_files: tuple[bytes, ...] = (),
    extended: bool = False,
) -> dict:
    """Prepare a bounded local inventory; status never represents eligibility."""
    validate_calendar_date(as_of, "as_of")
    if not 1 <= len(reference_files) <= _MAX_FILES or len(card_files) > _MAX_FILES:
        raise ValueError("Expected 1..100 reference files and up to 100 card files")
    reference, listings = _reference(
        [
            read_catalog_page(raw, extended=extended)
            for raw in dict.fromkeys(reference_files)
        ]
    )
    grouped: dict[str, list[Listing]] = defaultdict(list)
    for row in listings:
        grouped[row.secid].append(row)

    cards = {}
    card_sources = defaultdict(list)
    card_inputs = []
    for raw in dict.fromkeys(card_files):
        parsed = parse_catalog_cards(raw, as_of=as_of)
        if parsed.keys() - grouped.keys():
            raise ValueError("The IZI export contains an unlisted SECID")
        digest = sha256(raw).hexdigest()
        for secid, card in parsed.items():
            previous = cards.setdefault(secid, card)
            if previous != card:
                raise ValueError("Conflicting IZI cards for one SECID")
            card_sources[secid].append(digest)
        card_inputs.append({"sha256": digest, "cards": len(parsed)})

    issues = [
        _issue(secid, grouped[secid], cards.get(secid), card_sources[secid])
        for secid in sorted(grouped)
    ]
    pending = [
        row["secid"] + ":moex" for row in issues if row["status"] == "missing_izi"
    ]
    batches = []
    for start in range(0, len(pending), _BATCH_SIZE):
        batch = pending[start : start + _BATCH_SIZE]
        batches.append(
            {"uid": batch[0], "uids": batch, "date": as_of.isoformat(), "points": 0}
        )
    return {
        "version": VERSION,
        "as_of": as_of.isoformat(),
        "reference": reference,
        "izi_inputs": sorted(card_inputs, key=lambda row: row["sha256"]),
        "issue_count": len(issues),
        "status_counts": dict(sorted(Counter(row["status"] for row in issues).items())),
        "issues": issues,
        "pending_izi_requests": batches,
    }
