"""Synthetic tests of mapping; no provider data or network."""

from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal, localcontext

import pytest

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    PriceUnit,
    TradingStatus,
    VolumeUnit,
)
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_mapper import (
    MappingContext,
    map_daily_market_session,
    map_daily_market_sessions,
)
from bond_intelligence.infrastructure.market_data.iss_parser import parse_iss_response


@pytest.fixture
def context():
    return MappingContext(
        metadata=SourceMetadata(
            source_id="synthetic",
            dataset_id="history",
            retrieved_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
            schema_version="synthetic-v1",
            provenance="unit test",
        )
    )


@pytest.fixture
def row():
    return {"SECID": "000123", "BOARDID": "TEST", "TRADEDATE": "2026-01-02"}


def test_full_record(context, row):
    context = replace(
        context,
        price_unit=PriceUnit.PERCENT_OF_NOMINAL,
        volume_unit=VolumeUnit.SECURITIES,
        settlement_currency="RUB",
        trade_count_semantics_confirmed=True,
    )
    row.update(
        OPEN=99,
        HIGH=101,
        LOW=98,
        CLOSE=Decimal("100.05"),
        WAPRICE=100,
        VOLUME=5,
        VALUE=5000,
        NUMTRADES=2,
        FACEVALUE=1000,
        ACCINT=Decimal("1.25"),
    )
    result = map_daily_market_session(row, context=context)
    assert isinstance(result, DailyMarketSession)
    assert result.secid == "000123" and result.boardid == "TEST"
    assert result.trade_date == date(2026, 1, 2)
    assert result.trading_status is TradingStatus.TRADED
    assert result.price_unit is PriceUnit.PERCENT_OF_NOMINAL
    assert result.volume_unit is VolumeUnit.SECURITIES
    assert result.settlement_currency == "RUB"
    fields = {
        "open_price": 99,
        "high_price": 101,
        "low_price": 98,
        "close_price": Decimal("100.05"),
        "weighted_avg_price": 100,
        "volume": 5,
        "turnover": 5000,
        "nominal": 1000,
        "accrued_interest": Decimal("1.25"),
    }
    for field, value in fields.items():
        assert isinstance(getattr(result, field), Decimal)
        assert getattr(result, field) == value
    assert result.num_trades == 2
    assert result.metadata == replace(context.metadata, data_date=result.trade_date)


def test_minimal_record(context, row):
    result = map_daily_market_session(row, context=context)
    assert result.trading_status is TradingStatus.UNKNOWN
    assert result.price_unit is PriceUnit.UNKNOWN
    assert result.volume_unit is result.settlement_currency is None
    assert result.close_price is result.num_trades is result.nominal is None


@pytest.mark.parametrize("field", ["SECID", "BOARDID", "TRADEDATE"])
def test_missing_required(context, row, field):
    del row[field]
    with pytest.raises(ValueError, match=field):
        map_daily_market_session(row, context=context)


@pytest.mark.parametrize("field", ["SECID", "BOARDID"])
@pytest.mark.parametrize("value", [None, 123, True, "", "  ", " A "])
def test_invalid_identifiers(context, row, field, value):
    row[field] = value
    with pytest.raises((ValueError, TypeError), match=field):
        map_daily_market_session(row, context=context)


@pytest.mark.parametrize(
    "value", [None, 20260102, "20260102", "2026-02-30", "2026-1-2"]
)
def test_bad_dates(context, row, value):
    row["TRADEDATE"] = value
    with pytest.raises((ValueError, TypeError), match="TRADEDATE"):
        map_daily_market_session(row, context=context)


@pytest.mark.parametrize(
    "field",
    [
        "OPEN",
        "HIGH",
        "LOW",
        "CLOSE",
        "WAPRICE",
        "VOLUME",
        "VALUE",
        "FACEVALUE",
        "ACCINT",
    ],
)
@pytest.mark.parametrize(
    "value", [True, 1.5, "1.5", Decimal("NaN"), Decimal("Infinity")]
)
def test_bad_numbers(context, row, field, value):
    row[field] = value
    with pytest.raises((ValueError, TypeError), match=field):
        map_daily_market_session(row, context=context)


@pytest.mark.parametrize("value", [-1, True, 1.0, Decimal("1"), "1"])
def test_bad_counts(context, row, value):
    row["NUMTRADES"] = value
    with pytest.raises((ValueError, TypeError), match="NUMTRADES"):
        map_daily_market_session(row, context=context)


@pytest.mark.parametrize("confirmed", [False, True])
@pytest.mark.parametrize("count", [None, 0, 3])
def test_trade_status(context, row, confirmed, count):
    context = replace(context, trade_count_semantics_confirmed=confirmed)
    row.update(NUMTRADES=count, CLOSE=100)
    result = map_daily_market_session(row, context=context)
    expected = TradingStatus.UNKNOWN
    if confirmed and count is not None:
        expected = TradingStatus.NO_TRADES if count == 0 else TradingStatus.TRADED
    assert result.trading_status is expected
    assert result.num_trades == count


@pytest.mark.parametrize("field", ["VOLUME", "VALUE"])
def test_contradiction(context, row, field):
    context = replace(context, trade_count_semantics_confirmed=True)
    row.update(NUMTRADES=0)
    row[field] = 1
    with pytest.raises(ValueError):
        map_daily_market_session(row, context=context)


@pytest.mark.parametrize(
    "fields",
    [{"HIGH": 90, "LOW": 100}, {"VOLUME": -1}, {"VALUE": -1}, {"FACEVALUE": 0}],
)
def test_domain_invariants(context, row, fields):
    row.update(fields)
    with pytest.raises(ValueError):
        map_daily_market_session(row, context=context)


def test_metadata_mismatch(context, row):
    context = replace(
        context, metadata=replace(context.metadata, data_date=date(2026, 1, 3))
    )
    with pytest.raises(ValueError, match="data_date"):
        map_daily_market_session(row, context=context)


def test_exact_end_to_end(context):
    payload = (
        '{"history":{"columns":["SECID","BOARDID","TRADEDATE",'
        '"CLOSE","VOLUME","ACCINT"],'
        '"data":[["000123","TEST","2026-01-02",100.123456789012345678901,0,null],'
        '["000124","TEST","2026-01-02",null,2,0]]}}'
    )
    with localcontext() as ctx:
        ctx.prec = 5
        result = map_daily_market_sessions(
            parse_iss_response(payload).table, context=context
        )
        assert ctx.prec == 5
    assert len(result) == 2
    assert result[0].close_price == Decimal("100.123456789012345678901")
    assert result[0].volume == Decimal(0) and result[0].accrued_interest is None
    assert result[1].close_price is None and result[1].accrued_interest == Decimal(0)
    assert result[0].secid == "000123" and result[1].secid == "000124"


def test_empty_and_missing_columns(context):
    table = parse_iss_response(
        '{"history":{"columns":["SECID","BOARDID","TRADEDATE"],"data":[]}}'
    ).table
    assert map_daily_market_sessions(table, context=context) == ()
    with pytest.raises(ValueError, match="required columns"):
        map_daily_market_sessions(replace(table, columns=("SECID",)), context=context)


def test_duplicate_or_bad_row(context, row):
    table = parse_iss_response(
        '{"history":{"columns":["SECID","BOARDID","TRADEDATE"],"data":[]}}'
    ).table
    with pytest.raises(ValueError, match="row 1: Duplicate"):
        map_daily_market_sessions(replace(table, rows=(row, row)), context=context)
    with pytest.raises(TypeError, match="row 1: SECID"):
        map_daily_market_sessions(
            replace(table, rows=(row, dict(row, SECID=1))), context=context
        )
    with pytest.raises(ValueError, match="history block"):
        map_daily_market_sessions(replace(table, name="securities"), context=context)
