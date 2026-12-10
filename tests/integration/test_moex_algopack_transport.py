"""Synthetic tests for the gated MOEX ALGOPACK transport."""

import io
import ssl
from http.client import HTTPSConnection

import pytest

from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    HttpTransportError,
    SourcePermission,
)
from bond_intelligence.infrastructure.market_data.moex_algopack_transport import (
    MoexAlgopackTransport,
)

ENDPOINT = (
    "https://apim.moex.com/iss/history/engines/stock/"
    "markets/bonds/securities.json?dataset=synthetic"
)
PERMISSION = SourcePermission(ENDPOINT, "Synthetic test only")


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


def wire(body=b"ok"):
    return (
        f"HTTP/1.1 200 Synthetic\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body
    )


def make_transport(*, token="synthetic-token", permission=PERMISSION, raw=None):
    sockets = []

    class SyntheticConnection(HTTPSConnection):
        def connect(self):
            self.sock = ScriptedSocket(raw if raw is not None else wire())
            sockets.append(self.sock)

    def connect(host, port, *, timeout, context):
        assert host == "apim.moex.com"
        assert port is None
        assert timeout == HttpPolicy().timeout
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
        return SyntheticConnection(host, port, timeout=timeout, context=context)

    fetch = MoexAlgopackTransport(
        ENDPOINT,
        token=token,
        permission=permission,
        connection_factory=connect,
    )
    return fetch, sockets


def test_bearer_token_is_sent_without_being_exposed():
    fetch, sockets = make_transport()

    assert fetch(7) == b"ok"
    (request,) = sockets[0].sent
    assert b"Authorization: Bearer synthetic-token\r\n" in request
    assert b"GET /iss/history/engines/stock/markets/bonds/securities.json?" in request
    assert b"dataset=synthetic&start=7" in request
    assert "synthetic-token" not in repr(fetch)
    assert fetch.endpoint == ENDPOINT


def test_token_can_be_read_from_environment(monkeypatch):
    monkeypatch.setenv("MOEX_API_TOKEN", "environment-token")
    fetch, sockets = make_transport(token=None)

    assert fetch(0) == b"ok"
    assert b"Authorization: Bearer environment-token\r\n" in sockets[0].sent[0]


def test_missing_token_is_rejected_before_transport_creation(monkeypatch):
    monkeypatch.delenv("MOEX_API_TOKEN", raising=False)
    with pytest.raises(ValueError, match="token is missing"):
        MoexAlgopackTransport(ENDPOINT)


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://iss.moex.com/iss/history.json",
        "http://apim.moex.com/iss/history.json",
        "https://apim.moex.com/data/history.json",
    ],
)
def test_non_algopack_endpoint_is_rejected(endpoint):
    with pytest.raises(ValueError, match="ALGOPACK endpoint"):
        MoexAlgopackTransport(endpoint, token="synthetic-token")


def test_permission_is_required_before_opening_connection():
    def forbidden(*args, **kwargs):
        pytest.fail("Connection factory called without permission")

    fetch = MoexAlgopackTransport(
        ENDPOINT,
        token="synthetic-token",
        connection_factory=forbidden,
    )
    with pytest.raises(HttpTransportError, match="Source permission"):
        fetch(0)


def test_insecure_tls_factory_is_rejected_before_connection():
    insecure = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    insecure.check_hostname = False
    insecure.verify_mode = ssl.CERT_NONE
    fetch = MoexAlgopackTransport(
        ENDPOINT,
        token="synthetic-token",
        permission=PERMISSION,
        tls_context_factory=lambda: insecure,
    )
    with pytest.raises(HttpTransportError, match="TLS context"):
        fetch(0)
