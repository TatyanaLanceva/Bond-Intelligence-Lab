"""Synthetic board-aware ISS quote mapping tests; no network or live data."""

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.bond_quote import QuotePriceSource
from bond_intelligence.domain.daily_market_session import PriceUnit, VolumeUnit
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_quote_mapper import (
    IssQuoteTables,
    QuoteMappingContext,
    map_iss_quote_tables,
    parse_iss_quote_response,
)
from bond_intelligence.infrastructure.market_data.iss_source_profile import (
    IssSourceProfile,
)


@pytest.fixture
def context():
    return QuoteMappingContext(
        metadata=SourceMetadata(
            source_id="synthetic",
            dataset_id="quotes",
            retrieved_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
            schema_version="synthetic-v1",
            provenance="unit test",
        ),
        price_unit=PriceUnit.PERCENT_OF_NOMINAL,
        volume_unit=VolumeUnit.LOTS,
        settlement_currency="RUB",
        yield_percent_confirmed=True,
        duration_days_confirmed=True,
        accrued_interest_confirmed=True,
    )


def _payload(*, with_yields=True):
    yields = (
        ',"marketdata_yields":{"columns":["SECID","BOARDID","YIELD",'
        '"DURATION"],"data":[["BOND1","BOARD_A",0,0],'
        '["BOND1","BOARD_B",6.25,20]]}'
        if with_yields
        else ""
    )
    return (
        '{"securities":{"columns":["SECID","BOARDID","FACEVALUE",'
        '"PREVPRICE"],"data":[["BOND1","BOARD_A",1000,90],'
        '["BOND1","BOARD_B",2000,98]]},'
        '"marketdata":{"columns":["SECID","BOARDID","LAST",'
        '"MARKETPRICE","PREVPRICE","BID","OFFER","VOLTODAY",'
        '"VALTODAY","NUMTRADES","ACCINT"],"data":['
        '["BOND1","BOARD_A",null,null,91,90,92,10,910,0,0],'
        '["BOND1","BOARD_B",101,null,null,100,102,2,202,3,1.5]]' + "}" + yields + "}"
    )


def test_board_alignment_price_priority_and_zero_preservation(context):
    tables = parse_iss_quote_response(_payload().encode("utf-8"))
    result = map_iss_quote_tables(tables, context=context)

    first, second = result
    assert [(item.secid, item.boardid) for item in result] == [
        ("BOND1", "BOARD_A"),
        ("BOND1", "BOARD_B"),
    ]
    assert first.nominal == Decimal("1000")
    assert first.selected_price == Decimal("91")
    assert first.price_source is QuotePriceSource.PREVPRICE
    assert first.yield_percent == Decimal(0)
    assert first.duration_days == Decimal(0)
    assert first.num_trades == 0
    assert first.volume == Decimal("10")
    assert second.nominal == Decimal("2000")
    assert second.selected_price == Decimal("101")
    assert second.price_source is QuotePriceSource.LAST
    assert second.yield_percent == Decimal("6.25")
    assert second.accrued_interest == Decimal("1.5")


def test_missing_yields_are_allowed(context):
    tables = parse_iss_quote_response(_payload(with_yields=False))
    result = map_iss_quote_tables(tables, context=context)
    assert len(result) == 2
    assert all(item.yield_percent is None for item in result)
    assert all(item.duration_days is None for item in result)


def test_extended_quote_payload_uses_the_same_mapping_contract(context):
    payload = (
        '[{"securities":[{"SECID":"BOND1","BOARDID":"BOARD",'
        '"FACEVALUE":1000}]},'
        '{"marketdata":[{"SECID":"BOND1","BOARDID":"BOARD",'
        '"LAST":100}]}]'
    )
    tables = parse_iss_quote_response(payload, extended=True)
    result = map_iss_quote_tables(tables, context=context)
    assert result[0].selected_price == Decimal("100")
    assert result[0].nominal == Decimal("1000")


def test_unconfirmed_semantics_reject_populated_fields(context):
    tables = parse_iss_quote_response(_payload())
    with pytest.raises(ValueError, match="yield semantics"):
        map_iss_quote_tables(
            tables, context=replace(context, yield_percent_confirmed=False)
        )
    with pytest.raises(ValueError, match="duration semantics"):
        map_iss_quote_tables(
            tables, context=replace(context, duration_days_confirmed=False)
        )
    with pytest.raises(ValueError, match="accrued-interest semantics"):
        map_iss_quote_tables(
            tables, context=replace(context, accrued_interest_confirmed=False)
        )


def test_ambiguous_reference_without_board_is_rejected(context):
    payload = (
        '{"securities":{"columns":["SECID","FACEVALUE"],"data":['
        '["BOND1",1000],["BOND1",2000]]},'
        '"marketdata":{"columns":["SECID","BOARDID","LAST"],'
        '"data":[["BOND1","BOARD",100]]}}'
    )
    with pytest.raises(ValueError, match="Ambiguous securities"):
        map_iss_quote_tables(parse_iss_quote_response(payload), context=context)


def test_duplicate_market_key_is_rejected(context):
    payload = (
        '{"securities":{"columns":["SECID"],"data":[["BOND1"]]},'
        '"marketdata":{"columns":["SECID","BOARDID","LAST"],'
        '"data":[["BOND1","BOARD",100],["BOND1","BOARD",101]]}}'
    )
    with pytest.raises(ValueError, match="Duplicate key"):
        map_iss_quote_tables(parse_iss_quote_response(payload), context=context)


def test_quote_without_price_has_explicit_none_source(context):
    payload = (
        '{"securities":{"columns":["SECID"],"data":[["BOND1"]]},'
        '"marketdata":{"columns":["SECID","BOARDID","LAST",'
        '"MARKETPRICE","PREVPRICE"],"data":[["BOND1","BOARD",null,null,null]]}}'
    )
    result = map_iss_quote_tables(parse_iss_quote_response(payload), context=context)
    assert result[0].selected_price is None
    assert result[0].price_source is QuotePriceSource.NONE


def test_profile_is_descriptive_and_validated():
    profile = IssSourceProfile(
        source_id="synthetic",
        dataset_id="bond-quotes",
        schema_version="candidate-v1",
        endpoint_template="/synthetic/quotes.json",
        blocks=("securities", "marketdata", "marketdata_yields"),
        notes="synthetic contract only",
    )
    assert profile.blocks[-1] == "marketdata_yields"
    with pytest.raises(ValueError, match="unique"):
        IssSourceProfile(
            source_id="synthetic",
            dataset_id="bond-quotes",
            schema_version="candidate-v1",
            endpoint_template="/synthetic/quotes.json",
            blocks=("marketdata", "marketdata"),
        )


def test_tables_reject_wrong_block_names(context):
    tables = parse_iss_quote_response(_payload())
    with pytest.raises(ValueError, match="securities table"):
        map_iss_quote_tables(
            IssQuoteTables(
                securities=replace(tables.securities, name="history"),
                marketdata=tables.marketdata,
                marketdata_yields=tables.marketdata_yields,
            ),
            context=context,
        )
