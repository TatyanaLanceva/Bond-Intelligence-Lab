"""Offline conversion of verified Bronze ISS pages into Silver sessions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    PriceUnit,
    VolumeUnit,
)
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_bronze import BronzeSnapshot, load_snapshot
from .iss_collector import (
    CollectedPages,
    CollectionLimits,
    collect_pages,
)
from .iss_mapper import MappingContext, map_daily_market_sessions
from .iss_parser import IssParseError, parse_iss_response

_REQUIRED_HISTORY_COLUMNS = ("SECID", "BOARDID", "TRADEDATE")


class SilverMappingError(ValueError):
    """Bronze content cannot be converted into one complete Silver result."""


@dataclass(frozen=True, slots=True)
class SilverDataset:
    """All mapped sessions from one verified Bronze snapshot."""

    metadata: SourceMetadata
    sessions: tuple[DailyMarketSession, ...]


def _validate_collection(pages: CollectedPages) -> CollectedPages:
    if pages.block != "history":
        raise SilverMappingError("Silver daily mapping requires the history block")
    if type(pages.payloads) is not tuple or not pages.payloads:
        raise SilverMappingError("Bronze snapshot contains no pages")
    if type(pages.row_count) is not int or type(pages.total_bytes) is not int:
        raise SilverMappingError("Bronze collection counts are invalid")

    position = 0

    def fetch(_: int) -> bytes:
        nonlocal position
        if position == len(pages.payloads):
            raise IndexError("Bronze snapshot has fewer pages than its cursor requires")
        payload = pages.payloads[position]
        position += 1
        return payload

    limits = CollectionLimits(
        max_pages=len(pages.payloads),
        max_rows=max(1, pages.row_count),
        max_page_bytes=max(map(len, pages.payloads)),
        max_total_bytes=max(1, pages.total_bytes),
    )
    try:
        validated = collect_pages(
            fetch,
            key_columns=pages.key_columns,
            block=pages.block,
            limits=limits,
        )
    except (TypeError, ValueError) as exc:
        raise SilverMappingError("Bronze pagination validation failed") from exc
    if position != len(pages.payloads) or validated != pages:
        raise SilverMappingError("Bronze collection metadata does not match pages")
    return validated


def map_bronze_snapshot(
    snapshot: BronzeSnapshot, *, context: MappingContext
) -> SilverDataset:
    """Validate and map every Bronze page, returning no partial result on failure."""
    if not isinstance(snapshot, BronzeSnapshot):
        raise TypeError("snapshot must be BronzeSnapshot")
    if not isinstance(snapshot.metadata, SourceMetadata):
        raise TypeError("snapshot.metadata must be SourceMetadata")
    if not isinstance(snapshot.pages, CollectedPages):
        raise TypeError("snapshot.pages must be CollectedPages")
    if not isinstance(context, MappingContext):
        raise TypeError("context must be MappingContext")
    if context.metadata != snapshot.metadata:
        raise SilverMappingError("Mapping context metadata must match Bronze metadata")

    pages = _validate_collection(snapshot.pages)
    sessions: list[DailyMarketSession] = []
    seen: set[tuple[str, str, str, date]] = set()
    for index, payload in enumerate(pages.payloads):
        try:
            page = parse_iss_response(
                payload,
                block="history",
                required_columns=_REQUIRED_HISTORY_COLUMNS,
                require_cursor=True,
            )
            mapped = map_daily_market_sessions(page.table, context=context)
        except IssParseError as exc:
            raise SilverMappingError(f"Invalid Bronze history page {index}") from exc
        except (TypeError, ValueError) as exc:
            raise SilverMappingError(f"Invalid Silver row on page {index}") from exc
        for session in mapped:
            if session.logical_key in seen:
                raise SilverMappingError(
                    f"Duplicate Silver session key on page {index}"
                )
            seen.add(session.logical_key)
            sessions.append(session)
    return SilverDataset(metadata=snapshot.metadata, sessions=tuple(sessions))


def load_silver_dataset(
    root: Path,
    snapshot_id: str,
    *,
    price_unit: PriceUnit = PriceUnit.UNKNOWN,
    volume_unit: VolumeUnit | None = None,
    settlement_currency: str | None = None,
    trade_count_semantics_confirmed: bool = False,
) -> SilverDataset:
    """Load a verified Bronze archive and convert it using explicit semantics."""
    snapshot = load_snapshot(root, snapshot_id)
    context = MappingContext(
        metadata=snapshot.metadata,
        price_unit=price_unit,
        volume_unit=volume_unit,
        settlement_currency=settlement_currency,
        trade_count_semantics_confirmed=trade_count_semantics_confirmed,
    )
    return map_bronze_snapshot(snapshot, context=context)
