"""One-step forecasting diagnostics on synthetic chronological observations."""

from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal, Inexact, localcontext

import pytest

from bond_intelligence.application.close_backtest import (
    run_close_backtest,
    run_price_backtest,
)
from bond_intelligence.domain.daily_market_session import PriceUnit, TradingStatus
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_mapper import (
    MappingContext,
    map_daily_market_session,
)
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset

METADATA = SourceMetadata(
    source_id="synthetic",
    dataset_id="history",
    schema_version="test",
    retrieved_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
)


def _day(day):
    return date(2026, 1, day)


def _data(prices=(100, 103, 104, 110, 108, 108, 111)):
    sessions = tuple(
        map_daily_market_session(
            {
                "SECID": "SYNTH",
                "BOARDID": "TEST",
                "TRADEDATE": _day(day).isoformat(),
                "CLOSE": price,
                "NUMTRADES": 1,
            },
            context=MappingContext(
                metadata=METADATA, trade_count_semantics_confirmed=True
            ),
        )
        for day, price in enumerate(prices, start=1)
    )
    return SilverDataset(METADATA, sessions)


def _run(dataset, train=3, validation=5):
    return run_close_backtest(
        dataset, train_end=_day(train), validation_end=_day(validation)
    )


def test_both_maes_use_the_same_pairs_by_target_date_and_fixed_drift():
    dataset = _data()
    result = _run(dataset)
    assert result == _run(replace(dataset, sessions=dataset.sessions[::-1]))
    assert result.train.pair_count == 2
    assert result.train.first_target_date == _day(2)
    assert result.train.last_target_date == _day(3)
    assert result.train_mean_change == 2  # 3, 1
    assert result.validation.first_target_date == _day(4)
    assert result.validation.last_target_date == _day(5)
    assert result.validation.naive_mae == 4  # 6, -2
    assert result.validation.mean_change_mae == 4
    assert result.test.first_target_date == _day(6)
    assert result.test.last_target_date == _day(7)
    assert result.test.naive_mae == Decimal("1.5")  # 0, 3
    assert result.test.mean_change_mae == Decimal("1.5")
    assert result.test.unknown_status_pairs == 0
    assert result.price_unit is PriceUnit.UNKNOWN


def test_future_changes_never_refit_the_model_or_change_earlier_scores():
    initial = _run(_data())
    changed_test = _run(_data((100, 103, 104, 110, 108, 110, 112)))
    changed_validation = _run(_data((100, 103, 104, 1000, 108, 108, 111)))
    assert (
        initial.train_mean_change
        == changed_test.train_mean_change
        == (changed_validation.train_mean_change)
    )
    assert initial.validation == changed_test.validation
    assert changed_test.test.naive_mae == 2
    assert changed_test.test.mean_change_mae == 0
    assert initial.test == changed_validation.test
    assert initial.validation != changed_validation.validation


def test_training_only_changes_the_fitted_model_and_validation_cannot_refit():
    initial = _run(_data((100, 103, 104, 110, 108, 110, 112)))
    changed_train = _run(_data((104, 103, 104, 110, 108, 110, 112)))
    assert changed_train.train_mean_change == 0
    assert changed_train.test.naive_mae == initial.test.naive_mae
    assert changed_train.test.mean_change_mae != initial.test.mean_change_mae
    assert changed_train.test.mean_change_mae == changed_train.test.naive_mae
    shifted = _run(_data((100, 103, 104, 110, 500, 502, 504)))
    assert shifted.train_mean_change == initial.train_mean_change
    assert shifted.test == initial.test


@pytest.mark.parametrize("price", [None, 0, -1])
def test_invalid_prices_break_both_adjacent_pairs(price):
    result = _run(_data((100, 102, price, 200, 201, 202, 203)))
    assert result.train.pair_count == result.train.skipped_pairs == 1
    assert result.train_mean_change == 2
    assert result.validation.skipped_pairs == result.validation.pair_count == 1
    assert result.validation.first_target_date == _day(5)
    assert result.validation.naive_mae == 1


def test_no_trades_excluded_and_unknown_status_counted_separately():
    dataset = _data()
    rows = list(dataset.sessions)
    rows[2] = replace(rows[2], trading_status=TradingStatus.NO_TRADES, num_trades=0)
    rows[4] = replace(rows[4], trading_status=TradingStatus.UNKNOWN, num_trades=None)
    result = _run(replace(dataset, sessions=tuple(rows)))
    assert result.train_mean_change == 3
    assert result.train.skipped_pairs == result.validation.skipped_pairs == 1
    assert (
        result.validation.unknown_status_pairs == result.test.unknown_status_pairs == 1
    )
    assert result.test.pair_count == 2


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"boardid": "OTHER"}, "one nonempty"),
        ({"secid": "OTHER"}, "one nonempty"),
        ({"price_unit": PriceUnit.CURRENCY}, "Mixed"),
        ({"settlement_currency": "RUB"}, "Mixed"),
        ({"trade_date": _day(2)}, "metadata date"),
    ],
)
def test_rejects_mixed_series_and_inconsistent_metadata(changes, message):
    dataset = _data()
    first, *rest = dataset.sessions
    with pytest.raises(ValueError, match=message):
        _run(replace(dataset, sessions=(replace(first, **changes), *rest)))


def test_duplicate_session_or_empty_dataset_rejected():
    dataset = _data()
    with pytest.raises(ValueError, match="Duplicate"):
        _run(replace(dataset, sessions=dataset.sessions * 2))
    with pytest.raises(ValueError, match="one nonempty"):
        _run(_data(()))


@pytest.mark.parametrize(
    ("train", "validation", "message"),
    [(1, 5, "in train"), (3, 7, "in test"), (5, 5, "precede"), (6, 5, "precede")],
)
def test_unusable_splits_rejected(train, validation, message):
    with pytest.raises(ValueError, match=message):
        _run(_data(), train, validation)


def test_entirely_missing_validation_split_rejected():
    with pytest.raises(ValueError, match="in validation"):
        _run(_data((100, 101, 102, None, 104, 105, 106)))


def test_decimal_context_does_not_change_fitted_parameters():
    dataset = _data((100, 101, 102, 104, 105, 106, 107))
    expected = _run(dataset, train=4)
    assert expected.train_mean_change == Decimal("1." + "3" * 49)
    with localcontext() as context:
        context.prec = 3
        context.traps[Inexact] = True
        assert _run(dataset, train=4) == expected


def _sample(prices):
    return run_price_backtest(prices, train_end=_day(7), validation_end=_day(12))


def test_price_samples_are_observations_with_unknown_trading_status():
    prices = (
        (_day(2), Decimal("93.1")),
        (_day(7), Decimal("93.4")),
        (_day(11), Decimal("94.0")),
        (_day(12), None),
        (_day(18), Decimal("92.1")),
        (_day(23), Decimal("92.0")),
    )
    expected = _sample(prices)
    assert _sample(prices[::-1]) == expected
    assert expected.train_mean_change == Decimal("0.3")
    assert expected.validation.skipped_pairs == expected.test.skipped_pairs == 1
    assert expected.validation.naive_mae == Decimal("0.6")
    assert expected.validation.mean_change_mae == Decimal("0.3")
    assert expected.test.first_target_date == _day(23)
    assert expected.test.naive_mae == Decimal("0.1")
    assert expected.test.mean_change_mae == Decimal("0.4")
    for window in (expected.train, expected.validation, expected.test):
        assert window.unknown_status_pairs == window.pair_count == 1
    changed = _sample((*prices[:-1], (_day(23), Decimal(120))))
    assert changed.train_mean_change == expected.train_mean_change
    assert changed.validation == expected.validation
    assert changed.test != expected.test
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.traps[Inexact] = True
        assert _sample(prices) == expected


def test_price_samples_reject_duplicate_dates_even_when_one_price_is_unknown():
    with pytest.raises(ValueError, match="Duplicate"):
        _sample(((_day(1), Decimal(101)), (_day(2), Decimal(99)), (_day(1), None)))
    with pytest.raises(TypeError, match="observation date"):
        _sample(((datetime(2026, 1, 1), Decimal(99)),))


@pytest.mark.parametrize(
    "value", [Decimal("NaN"), Decimal("Infinity"), Decimal(-1), Decimal(0)]
)
def test_price_samples_require_positive_finite_percentages(value):
    with pytest.raises(ValueError, match="price"):
        _sample(((_day(1), value),))
    with pytest.raises(TypeError, match="Decimal"):
        _sample(((_day(1), 99.0),))


def test_price_samples_reject_underflow_instead_of_reporting_zero_error():
    with pytest.raises(ValueError, match="numeric range"):
        _sample(((_day(1), Decimal("1e-1000500")), (_day(2), Decimal("2e-1000500"))))
