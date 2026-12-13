"""Latest observed sessions and nonzero counts for local Gold reports."""

from collections import Counter
from dataclasses import dataclass

from bond_intelligence.domain.daily_market_session import DailyMarketSession

from .iss_gold import GoldActivitySummary, build_gold_activity
from .iss_silver import SilverDataset


@dataclass(frozen=True, slots=True)
class GoldObservation:
    """Activity and the complete last session for one instrument and board."""

    activity: GoldActivitySummary
    latest: DailyMarketSession
    nonzero_close_price: int
    nonzero_volume: int


def build_gold_observations(dataset: SilverDataset) -> tuple[GoldObservation, ...]:
    """Preserve the latest row, including missing cells, in Gold activity order.

    Activity counts include observed zeros. Nonzero counts exclude both zeros
    and missing values. Neither count implies that trading occurred.
    """
    activity = build_gold_activity(dataset)
    summaries = {(s.secid, s.boardid): s for s in activity.summaries}
    latest: dict[tuple[str, str], DailyMarketSession] = {}
    closes: Counter[tuple[str, str]] = Counter()
    volumes: Counter[tuple[str, str]] = Counter()
    for session in dataset.sessions:
        key = session.secid, session.boardid
        if session.trade_date == summaries[key].last_trade_date:
            latest[key] = session
        if session.close_price is not None and session.close_price != 0:
            closes[key] += 1
        if session.volume is not None and session.volume != 0:
            volumes[key] += 1

    return tuple(
        GoldObservation(summary, latest[key], closes[key], volumes[key])
        for key, summary in summaries.items()
    )
