"""Synthetic end-to-end MOEX ISS transport and collector tests."""

import io
import json
import ssl
from http.client import HTTPSConnection

import pytest

from bond_intelligence.infrastructure.market_data.iss_collector import collect_pages
from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    HttpTransportError,
    SourcePermission,
)
from bond_intelligence.infrastructure.market_data.moex_iss_quote import (
    MoexIssCurrentQuoteService,
)
from bond_intelligence.infrastructure.market_data.moex_iss_reference import (
    MoexIssReferenceService,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
    MoexIssTransport,
)

PROFILE = MoexIssSourceProfile(market="shares", board="TQBR")
ENDPOINT = PROFILE.history_endpoint(
    "SYNTH", from_date="2026-01-01", till_date="2026-01-31"
)
PERMISSION = SourcePermission(ENDPOINT, "Synthetic test only")
CURRENT_ENDPOINT = PROFILE.current_endpoint("SYNTH")
CURRENT_PERMISSION = SourcePermission(CURRENT_ENDPOINT, "Synthetic test only")
REFERENCE_ENDPOINT = PROFILE.reference_endpoint(limit=2)
REFERENCE_PERMISSION = SourcePermission(REFERENCE_ENDPOINT, "Synthetic test only")


class ScriptedSocket:
    def __init__(self, raw):
        self.file = io.BytesIO(raw)
        self.sent = []
        self.closed = False

    def makefile(self, mode):
        assert mode == "rb"
        return self.file

    def sendall(self, data):
        self.sent.append(data)

    def close(self):
        self.closed = True


def page():
    return (
        json.dumps(
            {
                "history": {
                    "columns": ["SECID", "BOARDID", "TRADEDATE", "CLOSE"],
                    "data": [["SYNTH", "TQBR", "2026-01-30", 101.25]],
                },
                "history.cursor": {
                    "columns": ["INDEX", "TOTAL", "PAGESIZE"],
                    "data": [[0, 1, 1]],
                },
            },
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )


def current_page():
    return (
        json.dumps(
            {
                "marketdata": {
                    "columns": ["SECID", "BOARDID", "LAST"],
                    "data": [["SYNTH", "TQBR", 101.25]],
                }
            },
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )


def reference_page():
    return (
        json.dumps(
            {
                "securities": {
                    "columns": ["SECID", "SHORTNAME"],
                    "data": [["SYNTH1", "One"], ["SYNTH2", "Two"]],
                }
            },
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )


def fixed(body):
    return (
        f"HTTP/1.1 200 Synthetic\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body
    )


def make_transport(*, endpoint=ENDPOINT, permission=PERMISSION, raw=None):
    sockets = []
    body = page() if raw is None else raw

    class SyntheticConnection(HTTPSConnection):
        def connect(self):
            self.sock = ScriptedSocket(fixed(body))
            sockets.append(self.sock)

    def connect(host, port, *, timeout, context):
        assert host == "iss.moex.com"
        assert port is None
        assert timeout == HttpPolicy().timeout
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
        return SyntheticConnection(host, port, timeout=timeout, context=context)

    fetch = MoexIssTransport(
        endpoint,
        permission=permission,
        connection_factory=connect,
    )
    return fetch, sockets


def test_moex_iss_transport_works_with_collect_pages_and_keeps_raw_bytes():
    fetch, sockets = make_transport()
    result = collect_pages(
        fetch,
        key_columns=("SECID", "BOARDID", "TRADEDATE"),
    )

    assert result.payloads == (page(),)
    assert result.columns == ("SECID", "BOARDID", "TRADEDATE", "CLOSE")
    assert result.row_count == 1
    assert result.total_bytes == len(page())
    assert fetch.endpoint == ENDPOINT
    assert sockets[0].closed
    (request,) = sockets[0].sent
    assert request.startswith(
        b"GET /iss/history/engines/stock/markets/shares/boards/TQBR/"
        b"securities/SYNTH.json?iss.meta=off&from=2026-01-01&"
        b"till=2026-01-31&start=0 HTTP/1.1\r\n"
    )


def test_moex_iss_transport_fetches_current_response_without_start():
    fetch, sockets = make_transport(
        endpoint=CURRENT_ENDPOINT,
        permission=CURRENT_PERMISSION,
        raw=current_page(),
    )

    quote = MoexIssCurrentQuoteService(fetch.fetch_current).fetch()

    assert quote.raw == current_page()
    assert quote.marketdata_rows == 1
    assert sockets[0].closed
    (request,) = sockets[0].sent
    assert request.startswith(
        b"GET /iss/engines/stock/markets/shares/boards/TQBR/"
        b"securities/SYNTH.json?iss.meta=off HTTP/1.1\r\n"
    )
    assert b"start=" not in request


def test_moex_iss_transport_fetches_reference_without_start():
    fetch, sockets = make_transport(
        endpoint=REFERENCE_ENDPOINT,
        permission=REFERENCE_PERMISSION,
        raw=reference_page(),
    )

    reference = MoexIssReferenceService(fetch.fetch_current).fetch()

    assert reference.raw == reference_page()
    assert reference.secids == ("SYNTH1", "SYNTH2")
    assert sockets[0].closed
    (request,) = sockets[0].sent
    assert request.startswith(
        b"GET /iss/engines/stock/markets/shares/boards/TQBR/"
        b"securities.json?iss.meta=off&iss.only=securities&limit=2 HTTP/1.1\r\n"
    )
    assert b"start=" not in request


def test_permission_is_checked_before_connection_factory():
    def forbidden(*args, **kwargs):
        pytest.fail("Connection factory called without permission")

    fetch = MoexIssTransport(ENDPOINT, connection_factory=forbidden)
    with pytest.raises(HttpTransportError, match="Source permission"):
        fetch(0)
