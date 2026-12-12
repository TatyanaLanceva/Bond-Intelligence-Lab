"""Synthetic daily observations for a local Gold report."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_gold import GoldProjectionError
from bond_intelligence.infrastructure.market_data.iss_gold_observations import (
    build_gold_observations,
)
from bond_intelligence.infrastructure.market_data.iss_mapper import (
    MappingContext,
    map_daily_market_session,
)
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset

METADATA = SourceMetadata(
    source_id="synthetic",
    dataset_id="history",
    retrieved_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
    schema_version="test-v1",
)


def _session(day, *, board="B1", close=None, volume=None):
    return map_daily_market_session(
        {
            "SECID": "SYNTH",
            "BOARDID": board,
            "TRADEDATE": f"2026-01-{day:02d}",
            "CLOSE": close,
            "VOLUME": volume,
        },
        context=MappingContext(metadata=METADATA),
    )


def test_observations_preserve_missing_last_row_and_separate_boards():
    missing = _session(4)
    other_board = _session(4, board="B2", close=0, volume=8)
    sessions = (
        other_board,
        missing,
        _session(2, close=Decimal("98.50"), volume=0),
        _session(3, close=0, volume=None),
    )
    result = build_gold_observations(SilverDataset(METADATA, sessions))
    assert result == build_gold_observations(SilverDataset(METADATA, sessions[::-1]))
    first, second = result
    assert first.latest is missing
    assert first.latest.close_price is None
    assert first.latest.volume is None
    assert first.activity.session_count == 3
    assert first.activity.unknown_session_count == 3
    assert first.activity.close_price_observation_count == 2
    assert first.nonzero_close_price == 1
    assert first.activity.volume_observation_count == 1
    assert first.nonzero_volume == 0
    assert second.latest is other_board
    assert second.latest.close_price == 0
    assert second.nonzero_close_price == 0
    assert second.nonzero_volume == 1
    with pytest.raises(FrozenInstanceError):
        first.nonzero_volume = 1


def test_observations_separate_instruments_on_the_same_board():
    first = _session(2, close=100, volume=5)
    second = replace(first, secid="SYNTH2", volume=None)
    rows = build_gold_observations(SilverDataset(METADATA, (second, first)))
    assert [row.latest for row in rows] == [first, second]
    assert [row.nonzero_volume for row in rows] == [1, 0]


def test_empty_observations():
    assert build_gold_observations(SilverDataset(METADATA, ())) == ()


def test_observations_reject_duplicate_sessions():
    session = _session(2)
    with pytest.raises(GoldProjectionError, match="Duplicate Silver session key"):
        build_gold_observations(SilverDataset(METADATA, (session, session)))
