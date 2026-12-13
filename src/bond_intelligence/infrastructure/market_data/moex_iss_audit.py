"""Bind collector requests to local snapshots without claiming source authenticity."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date

from bond_intelligence.domain.daily_market_session import PriceUnit, VolumeUnit
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_mapper import MappingContext
from .iss_silver import SilverDataset
from .moex_iss_quote import MoexIssCurrentQuote


class ArchiveAnalysisError(ValueError):
    """Local collector outputs disagree with the requested observation."""


def collection_provenance(
    endpoint: str,
    *,
    injected: bool,
    mapping: Mapping[str, object] | None = None,
) -> str:
    """Keep the request and its mapping options in the existing provenance field."""
    record = {
        "version": 1,
        "transport": "injected" if injected else "default_https",
        "endpoint": endpoint,
        "mapping": None
        if mapping is None
        else {
            "price_unit": mapping["price_unit"],
            "volume_unit": mapping["volume_unit"],
            "settlement_currency": mapping["settlement_currency"],
            "trade_count_semantics_confirmed": mapping[
                "trade_count_semantics_confirmed"
            ],
        },
    }
    return json.dumps(record, sort_keys=True, separators=(",", ":"))


def _read_record(
    metadata: SourceMetadata, endpoint: str, mode: str
) -> tuple[str, MappingContext | None]:
    try:
        record = json.loads(metadata.provenance)
        transport = record["transport"]
        options = record["mapping"]
        if (mode == "history") != isinstance(options, dict):
            raise ValueError
        if metadata.provenance != collection_provenance(
            endpoint, injected=transport == "injected", mapping=options
        ):
            raise ValueError
        if options is None:
            return transport, None
        options["price_unit"] = PriceUnit(options["price_unit"])
        if options["volume_unit"] is not None:
            options["volume_unit"] = VolumeUnit(options["volume_unit"])
        return transport, MappingContext(metadata=metadata, **options)
    except (TypeError, ValueError, KeyError, RecursionError) as exc:
        raise ArchiveAnalysisError("Archive provenance does not match request") from exc


def audit_source(
    metadata: SourceMetadata,
    summary: Mapping[str, object],
    *,
    dataset_id: str,
    endpoint: str,
) -> tuple[dict[str, str | None], MappingContext | None]:
    """Distinguish archive evidence from a mutable summary or an unknown origin."""
    mode = dataset_id.split(":", 1)[0]
    if (
        metadata.source_id != "moex_iss"
        or metadata.dataset_id != dataset_id
        or metadata.schema_version != f"iss-{mode}-v1"
    ):
        raise ArchiveAnalysisError("Archive source or dataset identity mismatch")
    if "endpoint" in summary and summary["endpoint"] != endpoint:
        raise ArchiveAnalysisError("Summary endpoint does not match request")

    legacy = {
        "current": "MOEX ISS current quote endpoint",
        "history": "MOEX ISS history endpoint",
    }
    if metadata.provenance == legacy[mode]:
        origin = "summary" if "endpoint" in summary else "not_recorded"
        transport = "unknown"
        context = None
    else:
        origin = "manifest"
        transport, context = _read_record(metadata, endpoint, mode)
    return {
        "endpoint": endpoint if origin != "not_recorded" else None,
        "endpoint_source": origin,
        "transport": transport,
        "retrieved_at": metadata.retrieved_at.isoformat(),
    }, context


def validate_quote(
    quote: MoexIssCurrentQuote, *, secid: str, boardid: str
) -> dict[str, Mapping[str, object]]:
    """Return only attributable rows for the requested security and board."""
    matched = {}
    for table in (quote.marketdata, quote.securities, quote.marketdata_yields):
        if table is None or not table.rows:
            continue
        for row in table.rows:
            if row.get("SECID") not in (secid, None) or row.get("BOARDID") not in (
                boardid,
                None,
            ):
                raise ArchiveAnalysisError(
                    f"Unexpected {table.name} instrument or board"
                )
            if row.get("SECID") is None or row.get("BOARDID") is None:
                # Optional blocks may omit key columns. Keep the original bytes
                # and counts, but never assign a value by row position.
                if table is quote.marketdata:
                    raise ArchiveAnalysisError("Incomplete marketdata key")
                continue
            if table.name in matched:
                raise ArchiveAnalysisError(f"Ambiguous {table.name} rows")
            matched[table.name] = row
    return matched


def validate_history(
    dataset: SilverDataset,
    *,
    secid: str,
    boardid: str,
    from_date: date,
    till_date: date,
) -> None:
    """Check all rows, including records between the first and last dates."""
    if from_date > till_date:
        raise ArchiveAnalysisError("Invalid history date range")
    for session in dataset.sessions:
        if (session.secid, session.boardid) != (secid, boardid):
            raise ArchiveAnalysisError("Unexpected history instrument or board")
        if not from_date <= session.trade_date <= till_date:
            raise ArchiveAnalysisError("History date outside requested range")
