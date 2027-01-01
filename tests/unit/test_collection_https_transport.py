"""Client wire limits with real http.client response parsing and no network."""

import secrets
from http.client import HTTPSConnection
from io import BytesIO

import pytest

from bond_intelligence.infrastructure.market_data.collection_client import (
    CollectionClient,
    CoordinatorError,
)
from bond_intelligence.infrastructure.market_data.collection_https import (
    CollectionHttpsTransport,
)

HOST = "coordinator.example.test"
CREDENTIAL = secrets.token_hex(32)
COMMAND = b'{"op":"start"}'
JSON = b"Content-Type: application/json\r\n"


class _Socket:
    connections = 0
    writes = 0
    body_bytes = 0
    last_read_limit = None

    def connect(self, conn):
        self.connections += 1
        conn.sock = self

    def sendall(self, data):
        self.writes += 1

    def makefile(self, mode):
        sock = self

        class Reply(BytesIO):
            def read(self, n=-1):
                sock.last_read_limit = n
                data = super().read(n)
                sock.body_bytes += len(data)
                return data

        return Reply(self.reply)

    def close(self):
        pass


@pytest.fixture(autouse=True)
def socket(monkeypatch):
    sock = _Socket()
    monkeypatch.setattr(HTTPSConnection, "connect", lambda conn: sock.connect(conn))
    return sock


@pytest.fixture
def transport():
    return CollectionHttpsTransport(HOST, credential=CREDENTIAL)


@pytest.mark.parametrize(
    "host",
    [
        None,
        "https://host.test",
        "user@host.test",
        "host.test:443",
        "host.test/abc",
        "host.test?x",
        "host.test#frag",
        "host..test",
        "host.test.",
        "127.0.0.1",
        "HOST.test",
        "host.test\r\n",
        "хост.test",
        "a" * 64 + ".test",
        "-host.test",
        "host",
    ],
)
def test_requires_pinned_dns_name(socket, host):
    with pytest.raises(ValueError):
        CollectionHttpsTransport(host, credential=CREDENTIAL)
    assert socket.connections == 0


@pytest.mark.parametrize("timeout", [True, 0, -1, 31, float("nan"), float("inf")])
def test_timeout_must_be_finite_and_limited(timeout):
    with pytest.raises(ValueError):
        CollectionHttpsTransport(HOST, credential=CREDENTIAL, timeout=timeout)


@pytest.mark.parametrize("credential", [None, "", CREDENTIAL + "\n", "wrong", "F" * 64])
def test_invalid_credential_is_never_echoed(credential):
    with pytest.raises(ValueError) as err:
        CollectionHttpsTransport(HOST, credential=credential)
    assert CREDENTIAL not in str(err.value)


@pytest.mark.parametrize("body", [b"", b" " * 4097, "not bytes", bytearray(COMMAND)])
def test_bad_request_never_connects(socket, transport, body):
    with pytest.raises(CoordinatorError):
        transport(body)
    assert socket.connections == 0


def test_reject_mutated_context_before_connect(socket, transport):
    transport._tls.check_hostname = False
    with pytest.raises(CoordinatorError, match="verification"):
        transport(COMMAND)
    assert socket.connections == 0


@pytest.mark.parametrize("status", [301, 302, 307, 308, 401, 409, 429, 503])
def test_no_redirect_retry_or_error_body_read(socket, transport, status):
    socket.reply = (
        f"HTTP/1.1 {status} Error\r\n".encode()
        + b"Location: https://other.example.test/\r\nRetry-After: 1\r\n"
        b"Content-Length: 7\r\n\r\nprivate"
    )
    with pytest.raises(CoordinatorError):
        CollectionClient(transport).start()
    assert socket.connections == 1 and socket.body_bytes == 0
    assert socket.last_read_limit is None


@pytest.mark.parametrize(
    "headers",
    [
        JSON,
        b"Content-Length: 2\r\n",
        b"Content-Type: text/plain\r\nContent-Length: 2\r\n",
        JSON + JSON + b"Content-Length: 2\r\n",
        JSON + b"Content-Length: 4097\r\n",
        JSON + b"Content-Length: 0\r\n",
        JSON + b"Content-Length: 2, 2\r\n",
        JSON + b"Content-Length: 2\r\ncontent-length: 2\r\n",
        JSON + b"Content-Length: 2\r\nContent-Encoding: gzip\r\n",
        JSON + b"Content-Length: 2\r\nTransfer-Encoding: chunked\r\n",
        JSON + b"Transfer-Encoding: chunked\r\n",
    ],
)
def test_bad_reply_framing_rejected_before_body(socket, transport, headers):
    socket.reply = b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n{}"
    with pytest.raises(CoordinatorError):
        transport(COMMAND)
    assert socket.connections == 1 and socket.last_read_limit is None


@pytest.mark.parametrize(
    "body",
    [
        b"not-json",
        b"[]",
        b"\xff",
        b'{"value":NaN}',
        b'{"x":{"y":true,"y":true}}',
        b'{"reserved":false,"reserved":true}',
        b"[" * 1400 + b"]" * 1400,
    ],
)
def test_invalid_reply_never_acknowledges_command(socket, transport, body):
    socket.reply = (
        b"HTTP/1.1 200 OK\r\n"
        + JSON
        + (f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    )
    with pytest.raises(CoordinatorError):
        transport(COMMAND)
    assert socket.last_read_limit == len(body) and socket.connections == 1


def test_exact_limit_and_truncated_body(socket, transport):
    header = b"HTTP/1.1 200 OK\r\n" + JSON + b"Content-Length: 4096\r\n\r\n"
    socket.reply = header + b'{"recorded":true}'.ljust(4096)
    assert transport(COMMAND) == (200, {"recorded": True})
    assert socket.last_read_limit == socket.body_bytes == 4096
    socket.reply = header + b'{"recorded":true}'
    with pytest.raises(CoordinatorError):
        transport(COMMAND)
    assert socket.connections == 2


def test_reject_legacy_http_version_before_read(socket, transport):
    socket.reply = b"HTTP/1.0 200 OK\r\n" + JSON + b"Content-Length: 2\r\n\r\n{}"
    with pytest.raises(CoordinatorError):
        transport(COMMAND)
    assert socket.last_read_limit is None
