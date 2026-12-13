"""Project the supplied IZI schedule for one unit of each selected bond."""

from collections import defaultdict
from dataclasses import asdict
from datetime import date
from decimal import Decimal, localcontext

from bond_intelligence.application.bond_plan import summarize_payments
from bond_intelligence.application.close_backtest import run_price_backtest
from bond_intelligence.application.payment_calendar import payment_calendar
from bond_intelligence.domain.financial_math import _calculation_context
from bond_intelligence.infrastructure.market_data.izi_bundle import IziBond


def _text(number: Decimal | None) -> str | None:
    return None if number is None else str(number)


def _position(
    bond: IziBond, train_end: date | None, validation_end: date | None
) -> dict:
    snapshot = bond.snapshot
    result = {
        "secid": bond.secid,
        "uid": snapshot.identifier,
        "quantity": 1,
        "maturity": bond.maturity.isoformat(),
        "nominal": _text(snapshot.nominal),
        "card_price_pct": _text(snapshot.price),
        "price_money": _text(bond.price_money),
        "price_at_date_pct": _text(bond.price_at_date),
        "provider_ytm_pct": _text(snapshot.yield_to_maturity),
        "observation_count": len(bond.prices),
        "first_date": bond.prices[0][0].isoformat() if bond.prices else None,
        "last_date": bond.prices[-1][0].isoformat() if bond.prices else None,
    }
    if train_end is not None:
        test = run_price_backtest(
            bond.prices, train_end=train_end, validation_end=validation_end
        )
        result["backtest"] = {
            "algorithm": "next-observed-price-v1",
            "mae_unit": "percentage_points_of_nominal",
            **asdict(test),
        }
    return result


def build_izi_report(
    bonds: tuple[IziBond, ...],
    *,
    train_end: date | None = None,
    validation_end: date | None = None,
) -> dict:
    """No accrued interest, position sizes or quote timestamps are inferred."""
    if (train_end is None) != (validation_end is None):
        raise ValueError("Both backtest cutoffs are required")
    if not bonds or len({b.secid for b in bonds}) != len(bonds):
        raise ValueError("Expected distinct bonds from one export")
    source = bonds[0].snapshot.metadata
    request = bonds[0].request_date
    by_currency = defaultdict(list)
    for bond in sorted(bonds, key=lambda item: item.secid):
        if bond.snapshot.metadata != source or bond.request_date != request:
            raise ValueError("Cannot combine different snapshots")
        by_currency[bond.snapshot.nominal_currency].append(bond)
    currencies = []
    with localcontext(_calculation_context(60)):
        for currency, group in sorted(by_currency.items()):
            maturities = {b.secid: b.maturity for b in group}
            payments = payment_calendar(
                (event for bond in group for event in bond.events),
                dict.fromkeys(maturities, 1),
                source.retrieved_at.date(),
                max(maturities.values()),
            )
            currencies.append(
                {
                    "currency": currency,
                    "positions": [
                        _position(b, train_end, validation_end) for b in group
                    ],
                    **summarize_payments(payments, maturities, currency),
                }
            )
    return {
        "kind": "izi",
        "synthetic": source.source_id == "synthetic",
        "version": source.schema_version,
        "input_sha256": source.dataset_id,
        "retrieved_at": source.retrieved_at.isoformat(),
        "request_date": request.isoformat(),
        "scenario": "one_bond_each",
        "currencies": currencies,
    }
