"""Descriptive quality profile for an in-memory Silver dataset."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    TradingStatus,
)
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_silver import SilverDataset

_OPTIONAL_FIELDS = (
    "open_price",
    "high_price",
    "low_price",
    "close_price",
    "weighted_avg_price",
    "volume",
    "turnover",
    "num_trades",
    "nominal",
    "accrued_interest",
)


@dataclass(frozen=True, slots=True)
class SilverQualityReport:
    """Deterministic counts and ranges without a subjective quality score."""

    metadata: SourceMetadata
    row_count: int
    instrument_count: int
    board_count: int
    date_count: int
    first_trade_date: date | None
    last_trade_date: date | None
    trading_status_counts: tuple[tuple[TradingStatus, int], ...]
    missing_counts: tuple[tuple[str, int], ...]

    @property
    def unknown_status_count(self) -> int:
        return dict(self.trading_status_counts)[TradingStatus.UNKNOWN]

    def missing_count(self, field: str) -> int:
        if field not in _OPTIONAL_FIELDS:
            raise ValueError(f"Unsupported Silver field: {field}")
        return dict(self.missing_counts)[field]


def profile_silver_dataset(dataset: SilverDataset) -> SilverQualityReport:
    """Build a descriptive report from a complete Silver dataset."""
    if not isinstance(dataset, SilverDataset):
        raise TypeError("dataset must be SilverDataset")
    if not isinstance(dataset.metadata, SourceMetadata):
        raise TypeError("dataset.metadata must be SourceMetadata")
    if type(dataset.sessions) is not tuple or any(
        not isinstance(session, DailyMarketSession) for session in dataset.sessions
    ):
        raise TypeError("dataset.sessions must be a tuple of DailyMarketSession")

    instruments = {(session.secid, session.boardid) for session in dataset.sessions}
    boards = {session.boardid for session in dataset.sessions}
    dates = {session.trade_date for session in dataset.sessions}
    status_counts = tuple(
        (
            status,
            sum(session.trading_status is status for session in dataset.sessions),
        )
        for status in TradingStatus
    )
    missing_counts = tuple(
        (
            field,
            sum(getattr(session, field) is None for session in dataset.sessions),
        )
        for field in _OPTIONAL_FIELDS
    )
    return SilverQualityReport(
        metadata=dataset.metadata,
        row_count=len(dataset.sessions),
        instrument_count=len(instruments),
        board_count=len(boards),
        date_count=len(dates),
        first_trade_date=min(dates) if dates else None,
        last_trade_date=max(dates) if dates else None,
        trading_status_counts=status_counts,
        missing_counts=missing_counts,
    )
