"""Assemble the private ASGI application without starting any server or worker."""

from bond_intelligence.infrastructure.market_data.collection_https import (
    CollectionHttpsGateway,
)
from bond_intelligence.infrastructure.market_data.collection_service import (
    CollectionService,
)
from bond_intelligence.infrastructure.market_data.collection_state import (
    CollectionState,
)
from examples.board_quote_schedule import MIN_WINDOW_REMAINDER, load_calendar


def build_gateway(*, host, database, calendar, credential_digests):
    """Use a commissioned database, reviewed windows and server UTC only."""
    windows = load_calendar(calendar)
    state = CollectionState(database)
    state.status()  # Check existing schema; never initialize on startup.

    def open_window(now):
        return any(start <= now <= end - MIN_WINDOW_REMAINDER for start, end in windows)

    service = CollectionService(
        state, credential_digests=credential_digests, window_guard=open_window
    )
    return CollectionHttpsGateway(service, host=host)
