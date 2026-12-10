"""Deterministic Gold activity projection from normalized Silver data."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    TradingStatus,
)
from bond_intelligence.domain.source_metadata import SourceMetadata

from .iss_silver import SilverDataset


class GoldProjectionError(ValueError):
    """Silver content cannot be projected into one complete Gold result."""


@dataclass(frozen=True, slots=True)
class GoldActivitySummary:
    """One deterministic activity summary for an instrument and board.

    Observation counts deliberately preserve missingness.  A zero-valued
    observation is counted as present, while ``None`` is counted as missing by
    the corresponding observation count.  No liquidity score or amount
    aggregation is inferred here.
    """

    metadata: SourceMetadata
    secid: str
    boardid: str
    first_trade_date: date | None
    last_trade_date: date | None
    session_count: int
    traded_session_count: int
    no_trade_session_count: int
    unknown_session_count: int
    close_price_observation_count: int
    weighted_avg_price_observation_count: int
    volume_observation_count: int
    turnover_observation_count: int
    num_trades_observation_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        for name in ("secid", "boardid"):
            value = getattr(self, name)
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != value.strip()
            ):
                raise ValueError(f"{name} must be a canonical nonblank string")
        if (
            self.first_trade_date is not None
            and type(self.first_trade_date) is not date
        ):
            raise TypeError("first_trade_date must be date or None")
        if self.last_trade_date is not None and type(self.last_trade_date) is not date:
            raise TypeError("last_trade_date must be date or None")
        if (self.first_trade_date is None) != (self.last_trade_date is None) or (
            self.first_trade_date is not None
            and self.last_trade_date is not None
            and self.first_trade_date > self.last_trade_date
        ):
            raise ValueError("activity date range is invalid")

        count_fields = (
            "session_count",
            "traded_session_count",
            "no_trade_session_count",
            "unknown_session_count",
            "close_price_observation_count",
            "weighted_avg_price_observation_count",
            "volume_observation_count",
            "turnover_observation_count",
            "num_trades_observation_count",
        )
        for name in count_fields:
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if (
            self.traded_session_count
            + self.no_trade_session_count
            + self.unknown_session_count
            != self.session_count
        ):
            raise ValueError("trading status counts must equal session_count")
        if self.session_count == 0 and (
            self.first_trade_date is not None or self.last_trade_date is not None
        ):
            raise ValueError("empty activity summary cannot have dates")
        if self.session_count > 0 and self.first_trade_date is None:
            raise ValueError("non-empty activity summary must have dates")

    @property
    def logical_key(self) -> tuple[str, str, str]:
        """Return the source/instrument/board identity of this summary."""
        return self.metadata.source_id, self.secid, self.boardid


@dataclass(frozen=True, slots=True)
class GoldActivityDataset:
    """Immutable Gold activity summaries derived from one Silver dataset."""

    metadata: SourceMetadata
    summaries: tuple[GoldActivitySummary, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, SourceMetadata):
            raise TypeError("metadata must be SourceMetadata")
        if type(self.summaries) is not tuple or any(
            not isinstance(summary, GoldActivitySummary) for summary in self.summaries
        ):
            raise TypeError("summaries must be a tuple of GoldActivitySummary")
        seen: set[tuple[str, str, str]] = set()
        for summary in self.summaries:
            if summary.metadata != self.metadata:
                raise GoldProjectionError(
                    "Gold summary provenance must match dataset metadata"
                )
            if summary.logical_key in seen:
                raise GoldProjectionError("Duplicate Gold activity summary key")
            seen.add(summary.logical_key)


def _same_provenance(left: SourceMetadata, right: SourceMetadata) -> bool:
    """Compare row and dataset provenance while allowing row data_date."""
    return replace(left, data_date=None) == replace(right, data_date=None)


def _validate_silver_dataset(dataset: SilverDataset) -> None:
    if not isinstance(dataset, SilverDataset):
        raise TypeError("dataset must be SilverDataset")
    if not isinstance(dataset.metadata, SourceMetadata):
        raise TypeError("dataset.metadata must be SourceMetadata")
    if type(dataset.sessions) is not tuple or any(
        not isinstance(session, DailyMarketSession) for session in dataset.sessions
    ):
        raise TypeError("dataset.sessions must be a tuple of DailyMarketSession")

    seen: set[tuple[str, str, str, date]] = set()
    for session in dataset.sessions:
        if not _same_provenance(dataset.metadata, session.metadata):
            raise GoldProjectionError(
                "Silver session provenance does not match dataset metadata"
            )
        if session.metadata.data_date not in (None, session.trade_date):
            raise GoldProjectionError(
                "Silver session metadata date does not match trade_date"
            )
        if (
            dataset.metadata.data_date is not None
            and session.trade_date != dataset.metadata.data_date
        ):
            raise GoldProjectionError(
                "Silver session date does not match dataset metadata date"
            )
        if session.logical_key in seen:
            raise GoldProjectionError("Duplicate Silver session key")
        seen.add(session.logical_key)


def build_gold_activity(dataset: SilverDataset) -> GoldActivityDataset:
    """Build deterministic activity summaries from a complete Silver dataset.

    The projection groups rows by ``(secid, boardid)`` and reports date range,
    trading-status counts and non-null observation counts.  It never fills
    missing values, combines amounts with incompatible units, or assigns a
    liquidity score.
    """
    _validate_silver_dataset(dataset)
    groups: dict[tuple[str, str], list[DailyMarketSession]] = {}
    for session in dataset.sessions:
        groups.setdefault((session.secid, session.boardid), []).append(session)

    summaries: list[GoldActivitySummary] = []
    for secid, boardid in sorted(groups):
        sessions = sorted(groups[(secid, boardid)], key=lambda item: item.trade_date)
        summaries.append(
            GoldActivitySummary(
                metadata=dataset.metadata,
                secid=secid,
                boardid=boardid,
                first_trade_date=sessions[0].trade_date,
                last_trade_date=sessions[-1].trade_date,
                session_count=len(sessions),
                traded_session_count=sum(
                    session.trading_status is TradingStatus.TRADED
                    for session in sessions
                ),
                no_trade_session_count=sum(
                    session.trading_status is TradingStatus.NO_TRADES
                    for session in sessions
                ),
                unknown_session_count=sum(
                    session.trading_status is TradingStatus.UNKNOWN
                    for session in sessions
                ),
                close_price_observation_count=sum(
                    session.close_price is not None for session in sessions
                ),
                weighted_avg_price_observation_count=sum(
                    session.weighted_avg_price is not None for session in sessions
                ),
                volume_observation_count=sum(
                    session.volume is not None for session in sessions
                ),
                turnover_observation_count=sum(
                    session.turnover is not None for session in sessions
                ),
                num_trades_observation_count=sum(
                    session.num_trades is not None for session in sessions
                ),
            )
        )
    return GoldActivityDataset(dataset.metadata, tuple(summaries))


__all__ = [
    "GoldActivityDataset",
    "GoldActivitySummary",
    "GoldProjectionError",
    "build_gold_activity",
]
