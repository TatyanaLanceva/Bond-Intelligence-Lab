"""Generate a repeatable, entirely synthetic daily market report offline."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from bond_intelligence.application.market_export import build_market_bundle
from bond_intelligence.domain.daily_market_session import (
    DailyMarketSession,
    PriceUnit,
    TradingStatus,
    VolumeUnit,
)
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_silver import SilverDataset
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    load_silver_dataset,
    save_silver_dataset,
)
from bond_intelligence.infrastructure.market_data.market_export_storage import (
    save_market_bundle,
)

_DATES = tuple(date(2026, 12, day) for day in range(7, 12))
_BOARD = "TQDEMO"
_CLOSES = {
    "DEMO-A": ("98.20", "98.42", "98.10", "98.55", "98.61"),
    "DEMO-B": ("101.60", "101.52", "101.49", "101.83", None),
}


def _dataset(secid: str, closes: tuple[str | None, ...]) -> SilverDataset:
    metadata = SourceMetadata(
        source_id="synthetic",
        dataset_id=f"demo-history-{secid}",
        retrieved_at=datetime(2026, 12, 11, 19, 30, tzinfo=UTC),
        schema_version="demo-v1",
    )
    rows = []
    for day, close in zip(_DATES, closes, strict=True):
        price = Decimal(close) if close is not None else None
        rows.append(
            DailyMarketSession(
                secid=secid,
                boardid=_BOARD,
                trade_date=day,
                trading_status=(
                    TradingStatus.TRADED
                    if price is not None
                    else TradingStatus.NO_TRADES
                ),
                price_unit=PriceUnit.PERCENT_OF_NOMINAL,
                open_price=None,
                high_price=None,
                low_price=None,
                close_price=price,
                weighted_avg_price=price,
                volume=Decimal(100) if price is not None else Decimal(0),
                volume_unit=VolumeUnit.SECURITIES,
                turnover=None,
                settlement_currency="RUB",
                num_trades=8 if price is not None else 0,
                nominal=Decimal(1000),
                accrued_interest=None,
                metadata=metadata,
            )
        )
    return SilverDataset(metadata, tuple(rows))


def main() -> None:
    silver_root = Path("data/silver-demo")
    snapshots = {}
    watch = []
    for secid, closes in _CLOSES.items():
        snapshot_id = save_silver_dataset(silver_root, _dataset(secid, closes))
        watch.append([secid, _BOARD, snapshot_id])
        snapshots[snapshot_id] = load_silver_dataset(silver_root, snapshot_id)
    payloads = build_market_bundle(
        snapshots,
        session_dates=_DATES,
        generated_at=datetime(2026, 12, 11, 20, tzinfo=UTC),
        synthetic=True,
    )
    destination = save_market_bundle(Path("reports/market-demo"), payloads)
    print(
        json.dumps(
            {
                "synthetic": True,
                "package": destination.as_posix(),
                "silver_root": silver_root.as_posix(),
                "watch": watch,
                "session_dates": [day.isoformat() for day in _DATES],
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
