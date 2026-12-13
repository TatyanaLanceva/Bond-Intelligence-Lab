"""Run the collector and stdlib HTTP parser against in-memory HTTPS responses."""

import io
import json
import ssl
from datetime import datetime, timezone
from http.client import HTTPSConnection

import pytest

from bond_intelligence.infrastructure.market_data import iss_http_transport
from bond_intelligence.infrastructure.market_data.iss_collector import (
    CollectionError,
    collect_pages,
)
from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    HttpTransportError,
    IssHttpTransport,
    SourcePermission,
)

ENDPOINT = "https://iss.example.invalid/synthetic?dataset=test&empty="
PERMISSION = SourcePermission(ENDPOINT, "Synthetic test only")
DEFAULT_POLICY = HttpPolicy()


class TrackedFile(io.BytesIO):
    def close(self):
        if not self.closed:
            self.closed_at = self.tell()
        super().close()


class ScriptedSocket:
    def __init__(self, raw):
        self.file = TrackedFile(raw)
        self.sent = []
        self.closed = False

    def makefile(self, mode):
        assert mode == "rb"
        return self.file

    def sendall(self, data):
        self.sent.append(data)

    def close(self):
        self.closed = True


def transport(*responses, policy=DEFAULT_POLICY, permission=PERMISSION):
    scripts = iter(responses)
    sockets = []
    waits = []

    class SyntheticConnection(HTTPSConnection):
        def connect(self):
            raw = next(scripts)
            if isinstance(raw, Exception):
                raise raw
            self.sock = ScriptedSocket(raw)
            sockets.append(self.sock)

    def connect(host, port, *, timeout, context):
        assert host == "iss.example.invalid"
        assert port is None
        assert timeout == policy.timeout
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
        return SyntheticConnection(host, port, timeout=timeout, context=context)

    def wait(seconds):
        assert all(sock.closed and sock.file.closed for sock in sockets)
        waits.append(seconds)

    fetch = IssHttpTransport(
        ENDPOINT,
        permission=permission,
        policy=policy,
        connection_factory=connect,
        wait=wait,
    )
    return fetch, sockets, waits


def wire(status=200, headers=b"", body=b""):
    return f"HTTP/1.1 {status} Synthetic\r\n".encode() + headers + b"\r\n" + body


def fixed(body):
    return wire(headers=f"Content-Length: {len(body)}\r\n".encode(), body=body)


def page(start, key):
    return (
        json.dumps(
            {
                "history": {"columns": ["SECID"], "data": [[key]]},
                "history.cursor": {
                    "columns": ["INDEX", "TOTAL", "PAGESIZE"],
                    "data": [[start, 2, 1]],
                },
            },
            indent=2,
        ).encode()
        + b"\n"
    )


def test_collector_retries_same_offset_and_preserves_original_bytes():
    first, second = page(0, "001"), page(1, "002")
    fetch, sockets, waits = transport(
        fixed(first),
        wire(429, b"Retry-After: 2\r\n"),
        fixed(second),
    )
    result = collect_pages(fetch, key_columns=("SECID",))
    assert result.payloads == (first, second)
    assert result.row_count == 2
    assert result.total_bytes == len(first) + len(second)
    assert waits == [2]
    for sock, offset in zip(sockets, [0, 1, 1], strict=True):
        assert sock.closed and sock.file.closed
        (request,) = sock.sent
        assert request.startswith(
            f"GET /synthetic?dataset=test&empty=&start={offset} HTTP/1.1\r\n".encode()
        )
        assert b"Accept-Encoding: identity\r\n" in request


def test_fetch_once_does_not_append_pagination_offset():
    body = b'{"marketdata":{"columns":["SECID"],"data":[]}}'
    fetch, sockets, waits = transport(fixed(body))

    assert fetch.fetch_once() == body
    assert waits == []
    assert len(sockets) == 1 and sockets[0].closed
    (request,) = sockets[0].sent
    assert request.startswith(b"GET /synthetic?dataset=test&empty= HTTP/1.1\r\n")
    assert b"start=" not in request


@pytest.mark.parametrize(
    "permission", [None, SourcePermission(ENDPOINT + "&other=1", "Synthetic test")]
)
def test_permission_checked_before_opening_connection(permission):
    def forbidden(*args, **kwargs):
        pytest.fail("Connection factory called without permission")

    fetch = IssHttpTransport(
        ENDPOINT, permission=permission, connection_factory=forbidden
    )
    with pytest.raises(HttpTransportError, match="Source permission"):
        fetch(0)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://iss.example.invalid",
        "https://someone@iss.example.invalid",
        "https://iss.example.invalid/?%73tart=0",
        "https://iss.example.invalid/#fragment",
        "https://iss.example.invalid//other",
    ],
)
def test_unsafe_endpoint_rejected(endpoint):
    with pytest.raises(ValueError):
        IssHttpTransport(endpoint)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": float("nan")},
        {"timeout": 0},
        {"max_attempts": True},
        {"max_attempts": 0},
        {"max_page_bytes": -1},
        {"initial_backoff": 2, "max_backoff": 1},
    ],
)
def test_invalid_http_policy(kwargs):
    with pytest.raises(ValueError):
        HttpPolicy(**kwargs)


@pytest.mark.parametrize(
    "retry_after",
    [
        b"Tue, 01 Jan 2030 00:00:04 GMT",
        b"Tuesday, 01-Jan-30 00:00:04 GMT",
        b"Tue Jan  1 00:00:04 2030",
    ],
)
def test_future_retry_after_date_is_respected(monkeypatch, retry_after):
    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2030, 1, 1, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(iss_http_transport, "datetime", Clock)
    fetch, _, waits = transport(
        wire(503, b"Retry-After: " + retry_after + b"\r\n"),
        fixed(b"ok"),
    )
    assert fetch(0) == b"ok"
    assert waits == [4]


@pytest.mark.parametrize("status", [206, 301, 302, 307, 308, 400, 401, 403, 404, 501])
def test_permanent_status_fails_without_following_location(status):
    fetch, sockets, waits = transport(
        wire(status, b"Location: https://other.example.invalid/\r\n")
    )
    with pytest.raises(HttpTransportError, match=f"HTTP status {status}"):
        fetch(0)
    assert len(sockets) == 1 and sockets[0].closed and sockets[0].file.closed
    assert waits == []


def test_exhaustion_stops_collection_and_caps_exponential_wait():
    policy = HttpPolicy(max_attempts=4, initial_backoff=1, max_backoff=2)
    fetch, sockets, waits = transport(
        wire(503), wire(502), wire(504), wire(500), policy=policy
    )
    with pytest.raises(CollectionError) as error:
        collect_pages(fetch, key_columns=("SECID",))
    assert str(error.value.__cause__) == "HTTP status 500"
    assert len(sockets) == 4
    assert waits == [1, 2, 2]


@pytest.mark.parametrize(
    ("retry_after", "wait_seconds"),
    [(b"Thu, 01 Jan 1970 00:00:00 GMT", 0.5), (b"unparseable", 0.5)],
)
def test_unusable_retry_after_falls_back(retry_after, wait_seconds):
    fetch, _, waits = transport(
        wire(408, b"Retry-After: " + retry_after + b"\r\n"), fixed(b"ok")
    )
    assert fetch(0) == b"ok"
    assert waits == [wait_seconds]


@pytest.mark.parametrize(
    "retry_after", [b"9999999999999999999", b"Fri, 01 Jan 9999 00:00:00 GMT"]
)
def test_long_retry_after_stops_instead_of_retrying_early(retry_after):
    fetch, sockets, waits = transport(
        wire(503, b"Retry-After: " + retry_after + b"\r\n")
    )
    with pytest.raises(HttpTransportError, match="Retry-After"):
        fetch(0)
    assert len(sockets) == 1
    assert waits == []


def test_timeout_and_truncated_response_retry_from_scratch():
    fetch, sockets, waits = transport(
        TimeoutError("synthetic timeout"),
        wire(headers=b"Content-Length: 4\r\n", body=b"xx"),
        fixed(b"abcd"),
    )
    assert fetch(0) == b"abcd"
    assert waits == [0.5, 1.0]
    assert all(sock.closed and sock.file.closed for sock in sockets)


def test_certificate_error_is_terminal():
    fetch, _, waits = transport(ssl.SSLCertVerificationError("synthetic TLS failure"))
    with pytest.raises(HttpTransportError, match="HTTPS connection failed") as error:
        fetch(0)
    assert isinstance(error.value.__cause__, ssl.SSLCertVerificationError)
    assert waits == []


@pytest.mark.parametrize(
    ("raw", "body_start", "bytes_read"),
    [
        (fixed(b"oversized"), b"oversized", 0),
        (wire(body=b"oversized"), b"oversized", 5),
        (
            wire(headers=b"Transfer-Encoding: chunked\r\n", body=b"9\r\noversized\r\n"),
            b"oversized",
            5,
        ),
    ],
)
def test_body_limit_while_reading(raw, body_start, bytes_read):
    fetch, sockets, waits = transport(raw, policy=HttpPolicy(max_page_bytes=4))
    with pytest.raises(HttpTransportError, match="byte limit"):
        fetch(0)
    assert sockets[0].file.closed_at == raw.index(body_start) + bytes_read
    assert waits == []
    assert sockets[0].closed


@pytest.mark.parametrize(
    "raw",
    [
        fixed(b"abcd"),
        wire(body=b"abcd"),
        wire(headers=b"Transfer-Encoding: chunked\r\n", body=b"4\r\nabcd\r\n0\r\n\r\n"),
    ],
)
def test_exact_byte_limit_is_valid(raw):
    fetch, _, _ = transport(raw, policy=HttpPolicy(max_page_bytes=4))
    assert fetch(0) == b"abcd"


def test_collector_accepts_chunked_transfer_encoding_with_trailing_whitespace():
    first, second = page(0, "001"), page(1, "002")
    chunked = wire(
        headers=b"Transfer-Encoding: chunked \t\r\n",
        body=f"{len(first):x}\r\n".encode() + first + b"\r\n0\r\n\r\n",
    )
    fetch, _, _ = transport(chunked, fixed(second))
    assert collect_pages(fetch, key_columns=("SECID",)).payloads == (first, second)


def test_negative_chunk_size_rejected_before_reading_chunk():
    raw = wire(
        headers=b"Transfer-Encoding: chunked\r\n", body=b"-1\r\nabcd\r\n0\r\n\r\n"
    )
    fetch, sockets, waits = transport(raw, policy=HttpPolicy(max_page_bytes=4))
    with pytest.raises(HttpTransportError, match="Invalid HTTP response") as error:
        fetch(0)
    assert str(error.value.__cause__) == "Invalid chunk size"
    assert sockets[0].file.closed_at == raw.index(b"abcd")
    assert waits == []


@pytest.mark.parametrize(
    ("headers", "message"),
    [
        (b"Content-Encoding: gzip\r\n", "content encoding"),
        (b"Transfer-Encoding: gzip, chunked\r\n", "transfer framing"),
        (b"Transfer-Encoding: chunked\r\nContent-Length: 9\r\n", "transfer framing"),
        (b"Content-Length: 1\r\nContent-Length: 1\r\n", "Content-Length"),
    ],
)
def test_unsupported_framing_is_terminal(headers, message):
    fetch, sockets, waits = transport(wire(headers=headers))
    with pytest.raises(HttpTransportError, match=message):
        fetch(0)
    assert len(sockets) == 1 and sockets[0].closed
    assert waits == []
