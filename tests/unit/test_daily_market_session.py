"""Market session invariants; every negative test supplies all other fields."""

from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain import (
    DailyMarketSession,
    PriceUnit,
    SourceMetadata,
    TradingStatus,
    VolumeUnit,
    create_session_no_trades,
)


@pytest.fixture
def session_kwargs():
    return dict(
        secid="SYNTH-12345",
        boardid="TEST",
        trade_date=date(2024, 1, 15),
        trading_status=TradingStatus.TRADED,
        price_unit=PriceUnit.PERCENT_OF_NOMINAL,
        open_price=Decimal("100.50"),
        high_price=Decimal("106"),
        low_price=Decimal("99.50"),
        close_price=Decimal("105.50"),
        weighted_avg_price=Decimal("100.00"),
        volume=Decimal("1000"),
        volume_unit=VolumeUnit.SECURITIES,
        turnover=Decimal("100250"),
        settlement_currency="RUB",
        num_trades=5,
        nominal=Decimal("1000"),
        accrued_interest=Decimal("15.50"),
        metadata=SourceMetadata(
            source_id="synthetic",
            dataset_id="bonds",
            retrieved_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            schema_version="test-v1",
        ),
    )


def test_valid_creation(session_kwargs):
    session = DailyMarketSession(**session_kwargs)
    for key, value in session_kwargs.items():
        assert getattr(session, key) == value
    assert session.is_traded
    assert session.logical_key == (
        "synthetic",
        "SYNTH-12345",
        "TEST",
        date(2024, 1, 15),
    )


def test_no_trades_factory(session_kwargs):
    session = create_session_no_trades(
        secid=session_kwargs["secid"],
        boardid=session_kwargs["boardid"],
        trade_date=session_kwargs["trade_date"],
        metadata=session_kwargs["metadata"],
    )
    assert session.is_no_trades
    assert session.num_trades is None
    assert session.num_trades_meaning == "unknown (no information about trades)"
    assert session.volume is None


def test_volume_none_not_zero(session_kwargs):
    initial = DailyMarketSession(**session_kwargs)
    missing = replace(
        initial,
        trading_status=TradingStatus.UNKNOWN,
        volume=None,
        turnover=None,
        num_trades=None,
        open_price=None,
    )
    zero = replace(
        missing,
        trading_status=TradingStatus.NO_TRADES,
        volume=Decimal(0),
        turnover=Decimal(0),
        num_trades=0,
    )
    assert missing.is_unknown and zero.is_no_trades
    assert missing.volume is None and zero.volume == Decimal(0)
    assert missing.turnover is None and zero.turnover == Decimal(0)
    assert missing.num_trades is None and zero.num_trades == 0


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"num_trades": 0}, "TRADED.*num_trades"),
        ({"trading_status": TradingStatus.NO_TRADES}, "NO_TRADES.*num_trades"),
        (
            {"trading_status": TradingStatus.NO_TRADES, "num_trades": None},
            "NO_TRADES.*volume",
        ),
        ({"high_price": Decimal("90"), "low_price": Decimal("100")}, "high_price"),
        ({"volume": Decimal(-1)}, "volume"),
        ({"turnover": Decimal(-1)}, "turnover"),
        ({"num_trades": -1}, "num_trades"),
    ],
)
def test_invariant_violations(session_kwargs, changes, message):
    with pytest.raises(ValueError, match=message):
        DailyMarketSession(**(session_kwargs | changes))


@pytest.mark.parametrize(
    "field,value",
    [
        ("secid", 1),
        ("boardid", 1),
        ("trade_date", datetime(2024, 1, 15)),
        ("trading_status", "INVALID"),
        ("trading_status", "TRADED"),
        ("price_unit", "INVALID"),
        ("volume_unit", "INVALID"),
        ("open_price", "100"),
        ("high_price", 100.0),
        ("low_price", True),
        ("close_price", 100),
        ("weighted_avg_price", "100"),
        ("volume", 1.5),
        ("turnover", "100"),
        ("nominal", 1000),
        ("accrued_interest", "15"),
        ("num_trades", True),
        ("num_trades", 1.5),
        ("settlement_currency", 123),
        ("metadata", None),
    ],
)
def test_wrong_types(session_kwargs, field, value):
    with pytest.raises(TypeError):
        DailyMarketSession(**(session_kwargs | {field: value}))


@pytest.mark.parametrize(
    "field",
    [
        "open_price",
        "high_price",
        "low_price",
        "close_price",
        "weighted_avg_price",
        "volume",
        "turnover",
        "nominal",
        "accrued_interest",
    ],
)
@pytest.mark.parametrize("value", ["NaN", "sNaN", "Infinity", "-Infinity"])
def test_nonfinite(session_kwargs, field, value):
    with pytest.raises(ValueError, match="finite"):
        DailyMarketSession(**(session_kwargs | {field: Decimal(value)}))


def test_unknown_units_and_partial_data(session_kwargs):
    session = DailyMarketSession(
        **(
            session_kwargs
            | dict(
                price_unit=PriceUnit.UNKNOWN,
                volume_unit=VolumeUnit.UNKNOWN,
                open_price=None,
                high_price=None,
                low_price=None,
                close_price=Decimal("105.50"),
                weighted_avg_price=None,
                accrued_interest=Decimal("1200"),
            )
        )
    )
    assert session.price_unit is PriceUnit.UNKNOWN
    assert session.close_price == Decimal("105.50")
    assert session.accrued_interest == Decimal("1200")


def test_different_boards_sources_and_immutable(session_kwargs):
    first = DailyMarketSession(**session_kwargs)
    second = replace(first, boardid="TEST2", settlement_currency="USD")
    third = replace(first, metadata=replace(first.metadata, source_id="other"))
    assert first.logical_key != second.logical_key != third.logical_key
    assert first.logical_key != third.logical_key
    with pytest.raises(FrozenInstanceError):
        first.num_trades = 0
