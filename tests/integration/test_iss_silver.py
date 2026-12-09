"""Synthetic Bronze-to-Silver integration tests; no network or market data."""

import json
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.daily_market_session import (
    PriceUnit,
    TradingStatus,
    VolumeUnit,
)
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_bronze import (
    BronzeSnapshot,
    save_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_collector import (
    CollectedPages,
    collect_pages,
)
from bond_intelligence.infrastructure.market_data.iss_mapper import MappingContext
from bond_intelligence.infrastructure.market_data.iss_silver import (
    SilverMappingError,
    load_silver_dataset,
    map_bronze_snapshot,
)


def _payload(index, total, rows, columns):
    document = {
        "history": {"columns": columns, "data": rows},
        "history.cursor": {
            "columns": ["INDEX", "TOTAL", "PAGESIZE"],
            "data": [[index, total, len(rows)]],
        },
    }
    return json.dumps(document, separators=(",", ":")).encode()


def _exact_payload(index, total, row):
    return (
        b'{"history":{"columns":["SECID","BOARDID","TRADEDATE","CLOSE",'
        b'"VOLUME","ACCINT","NUMTRADES"],"data":[' + row + b"]},"
        b'"history.cursor":{"columns":["INDEX","TOTAL","PAGESIZE"],'
        + f'"data":[[{index},{total},1]]}}'.encode()
        + b"}"
    )


@pytest.fixture
def metadata():
    return SourceMetadata(
        source_id="synthetic",
        dataset_id="daily-history",
        retrieved_at=datetime(2026, 1, 5, 12, tzinfo=timezone.utc),
        schema_version="synthetic-v1",
        provenance="synthetic fixture",
    )


@pytest.fixture
def pages():
    first = _exact_payload(
        0,
        2,
        b'["000123","BOARD","2026-01-02",100.123456789012345678901,0,null,2]',
    )
    second = _exact_payload(
        1,
        2,
        b'["000124","BOARD","2026-01-03",null,0,0,0]',
    )
    return collect_pages(
        {0: first, 1: second}.__getitem__,
        key_columns=("SECID", "BOARDID", "TRADEDATE"),
    )


def test_load_and_map_preserves_exact_values_and_provenance(tmp_path, pages, metadata):
    snapshot_id = save_snapshot(tmp_path, pages, metadata)
    result = load_silver_dataset(
        tmp_path,
        snapshot_id,
        price_unit=PriceUnit.PERCENT_OF_NOMINAL,
        volume_unit=VolumeUnit.SECURITIES,
        settlement_currency="RUB",
        trade_count_semantics_confirmed=True,
    )

    assert result.metadata == metadata
    assert len(result.sessions) == 2
    first, second = result.sessions
    assert first.close_price == Decimal("100.123456789012345678901")
    assert first.volume == Decimal(0)
    assert first.accrued_interest is None
    assert first.trading_status is TradingStatus.TRADED
    assert second.close_price is None
    assert second.accrued_interest == Decimal(0)
    assert second.trading_status is TradingStatus.NO_TRADES
    assert first.metadata.source_id == metadata.source_id
    assert first.metadata.data_date != second.metadata.data_date


def test_empty_history_returns_empty_silver_result(tmp_path, metadata):
    columns = ("SECID", "BOARDID", "TRADEDATE")
    raw = _payload(0, 0, [], columns)
    pages = collect_pages({0: raw}.__getitem__, key_columns=columns)
    snapshot_id = save_snapshot(tmp_path, pages, metadata)

    assert load_silver_dataset(tmp_path, snapshot_id).sessions == ()


def test_mapping_requires_exact_bronze_metadata(pages, metadata):
    snapshot = BronzeSnapshot(metadata, pages)
    context = MappingContext(metadata=replace(metadata, source_id="other"))

    with pytest.raises(SilverMappingError, match="metadata"):
        map_bronze_snapshot(snapshot, context=context)


def test_malformed_bronze_page_fails_without_partial_result(tmp_path, metadata):
    columns = ("SECID", "BOARDID", "TRADEDATE")
    pages = CollectedPages(
        block="history",
        columns=columns,
        key_columns=columns,
        payloads=(b"{",),
        row_count=1,
        total_bytes=1,
    )
    snapshot_id = save_snapshot(tmp_path, pages, metadata)

    with pytest.raises(SilverMappingError, match="pagination"):
        load_silver_dataset(tmp_path, snapshot_id)


def test_page_with_missing_mapping_columns_is_rejected(tmp_path, metadata):
    columns = ("SECID", "BOARDID")
    raw = _payload(0, 1, [["0001", "BOARD"]], columns)
    pages = CollectedPages(
        block="history",
        columns=columns,
        key_columns=columns,
        payloads=(raw,),
        row_count=1,
        total_bytes=len(raw),
    )
    snapshot_id = save_snapshot(tmp_path, pages, metadata)

    with pytest.raises(SilverMappingError, match="Invalid Bronze history page"):
        load_silver_dataset(tmp_path, snapshot_id)


def test_cross_page_duplicate_logical_key_is_rejected(tmp_path, metadata):
    columns = ("SECID", "BOARDID", "TRADEDATE", "TAG")
    first = _payload(0, 2, [["0001", "BOARD", "2026-01-02", "A"]], columns)
    second = _payload(1, 2, [["0001", "BOARD", "2026-01-02", "B"]], columns)
    pages = CollectedPages(
        block="history",
        columns=columns,
        key_columns=("TAG",),
        payloads=(first, second),
        row_count=2,
        total_bytes=len(first) + len(second),
    )
    snapshot_id = save_snapshot(tmp_path, pages, metadata)

    with pytest.raises(SilverMappingError, match="Duplicate Silver"):
        load_silver_dataset(tmp_path, snapshot_id)


def test_non_history_bronze_block_is_rejected(tmp_path, metadata):
    columns = ("SECID",)
    raw = json.dumps(
        {"securities": {"columns": list(columns), "data": [["0001"]]}},
        separators=(",", ":"),
    ).encode()
    pages = CollectedPages(
        block="securities",
        columns=columns,
        key_columns=columns,
        payloads=(raw,),
        row_count=1,
        total_bytes=len(raw),
    )
    snapshot_id = save_snapshot(tmp_path, pages, metadata)

    with pytest.raises(SilverMappingError, match="history"):
        load_silver_dataset(tmp_path, snapshot_id)
