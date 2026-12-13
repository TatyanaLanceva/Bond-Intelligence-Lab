"""One-step predictions on Silver closes or sampled bond prices.

Train on changes whose target dates do not exceed train_end. Both models
use the preceding observed price at each step. No model is refitted during
validation or testing. This retrospective diagnostic measures forecast
errors in quoted units and cannot establish historically available prices,
executable returns, cash flows, or the absence of subsequent revisions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, DecimalException, Underflow, localcontext
from itertools import pairwise

from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    PriceUnit,
    TradingStatus,
)
from bond_intelligence.domain.financial_math import _calculation_context
from bond_intelligence.domain.validators import (
    validate_calendar_date,
    validate_positive_decimal,
)
from bond_intelligence.infrastructure.market_data.iss_gold import build_gold_activity
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset


@dataclass(frozen=True, slots=True)
class Window:
    """Coverage of a split using the target date of each adjacent pair."""

    first_target_date: date
    last_target_date: date
    pair_count: int
    skipped_pairs: int
    unknown_status_pairs: int


@dataclass(frozen=True, slots=True)
class Evaluation(Window):
    """Mean absolute errors for two predictors on identical usable pairs."""

    naive_mae: Decimal
    mean_change_mae: Decimal


@dataclass(frozen=True, slots=True)
class PriceBacktest:
    """Error metrics per observed step, without trading-session assumptions."""

    train_end: date
    validation_end: date
    train: Window
    train_mean_change: Decimal
    validation: Evaluation
    test: Evaluation


@dataclass(frozen=True, slots=True)
class CloseBacktest:
    secid: str
    boardid: str
    price_unit: PriceUnit
    settlement_currency: str | None
    train_end: date
    validation_end: date
    train: Window
    train_mean_change: Decimal
    validation: Evaluation
    test: Evaluation


@dataclass(frozen=True, slots=True)
class _Observation:
    day: date
    price: Decimal | None
    unknown_status: bool


@dataclass(frozen=True, slots=True)
class _Change:
    target: date
    delta: Decimal
    unknown_status: bool


def _usable(session: DailyMarketSession) -> bool:
    # UNKNOWN does not confirm a trade, but a recorded close can be studied.
    return (
        session.trading_status is not TradingStatus.NO_TRADES
        and session.close_price is not None
        and session.close_price > 0
    )


def _window(pairs: list[_Change], skipped: int, name: str) -> Window:
    if not pairs:
        raise ValueError(f"No usable price pairs in {name}")
    return Window(
        first_target_date=pairs[0].target,
        last_target_date=pairs[-1].target,
        pair_count=len(pairs),
        skipped_pairs=skipped,
        unknown_status_pairs=sum(pair.unknown_status for pair in pairs),
    )


def _fit_mean_change(train: list[_Change]) -> Decimal:
    """Fit one constant by least squares on training changes only."""
    return sum(pair.delta for pair in train) / len(train)


def _mae(pairs: list[_Change], predicted_change: Decimal) -> Decimal:
    # |C_t - (C_{t-1} + drift)| expressed in changes, without any price ratios.
    return sum(abs(pair.delta - predicted_change) for pair in pairs) / len(pairs)


def _evaluate(window: Window, pairs: list[_Change], drift: Decimal) -> Evaluation:
    return Evaluation(
        first_target_date=window.first_target_date,
        last_target_date=window.last_target_date,
        pair_count=window.pair_count,
        skipped_pairs=window.skipped_pairs,
        unknown_status_pairs=window.unknown_status_pairs,
        naive_mae=_mae(pairs, Decimal(0)),
        mean_change_mae=_mae(pairs, drift),
    )


def run_close_backtest(
    dataset: SilverDataset, *, train_end: date, validation_end: date
) -> CloseBacktest:
    """Study the next archived CLOSE for one security, board and price unit."""
    activity = build_gold_activity(dataset)
    if len(activity.summaries) != 1:
        raise ValueError("Expected exactly one nonempty SECID and BOARDID series")
    (series,) = activity.summaries
    sessions = dataset.sessions
    units = {(row.price_unit, row.settlement_currency) for row in sessions}
    if len(units) != 1:
        raise ValueError("Mixed price units or settlement currencies")
    ((unit, currency),) = units
    observations = [
        _Observation(
            row.trade_date, row.close_price if _usable(row) else None, row.is_unknown
        )
        for row in sessions
    ]
    result = _backtest(observations, train_end, validation_end)
    return CloseBacktest(
        secid=series.secid,
        boardid=series.boardid,
        price_unit=unit,
        settlement_currency=currency,
        train_end=train_end,
        validation_end=validation_end,
        train=result.train,
        train_mean_change=result.train_mean_change,
        validation=result.validation,
        test=result.test,
    )


def run_price_backtest(
    prices: tuple[tuple[date, Decimal | None], ...],
    *,
    train_end: date,
    validation_end: date,
) -> PriceBacktest:
    """Study successive samples of one price series in percent of nominal.

    Errors are percentage points per observation, even for irregular dates.
    No closing time, trading status, market calendar or currency is inferred.
    """
    observations = [
        _Observation(
            validate_calendar_date(day, "observation date"),
            validate_positive_decimal(price, "price"),
            unknown_status=True,
        )
        for day, price in prices
    ]
    return _backtest(observations, train_end, validation_end)


def _backtest(
    observations: list[_Observation], train_end: date, validation_end: date
) -> PriceBacktest:
    """Split by inclusive target date and never bridge explicit missing prices."""
    validate_calendar_date(train_end, "train_end")
    validate_calendar_date(validation_end, "validation_end")
    if train_end >= validation_end:
        raise ValueError("train_end must precede validation_end")
    observations.sort(key=lambda row: row.day)

    splits: dict[str, list[_Change]] = {"train": [], "validation": [], "test": []}
    skipped = dict.fromkeys(splits, 0)
    try:
        with localcontext(_calculation_context(50)) as context:
            context.traps[Underflow] = True
            for previous, current in pairwise(observations):
                if current.day == previous.day:
                    raise ValueError("Duplicate observation date")
                if current.day <= train_end:
                    split = "train"
                elif current.day <= validation_end:
                    split = "validation"
                else:
                    split = "test"
                if previous.price is None or current.price is None:
                    skipped[split] += 1
                    continue
                splits[split].append(
                    _Change(
                        current.day,
                        current.price - previous.price,
                        previous.unknown_status or current.unknown_status,
                    )
                )

            coverage = {
                name: _window(pairs, skipped[name], name)
                for name, pairs in splits.items()
            }
            drift = _fit_mean_change(splits["train"])
            return PriceBacktest(
                train_end=train_end,
                validation_end=validation_end,
                train=coverage["train"],
                train_mean_change=drift,
                validation=_evaluate(
                    coverage["validation"], splits["validation"], drift
                ),
                test=_evaluate(coverage["test"], splits["test"], drift),
            )
    except DecimalException as exc:
        raise ValueError(
            "Price calculation exceeds the supported numeric range"
        ) from exc
