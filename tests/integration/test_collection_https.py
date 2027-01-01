"""Private coordinator boundary tests without network, quote data or real keys."""

import asyncio
import json
import secrets
import ssl
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPSConnection, parse_headers
from io import BytesIO
from unittest.mock import AsyncMock, Mock

import pytest

from bond_intelligence.infrastructure.market_data import collection_service
from bond_intelligence.infrastructure.market_data.collection_client import (
    CollectionClient,
    CoordinatorError,
)
from bond_intelligence.infrastructure.market_data.collection_https import (
    CollectionHttpsGateway,
    CollectionHttpsTransport,
)
from bond_intelligence.infrastructure.market_data.collection_state import (
    MIN_INTERVAL,
    CollectionState,
    StateError,
    initialize,
)
from examples.collection_gateway import build_gateway
from examples.coordinated_board_cycle import coordinated_cycle

HOST = "coordinator.example.test"
PATH = "/v1/collection"
NOW = datetime(2027, 1, 1, 10, tzinfo=timezone.utc)
START = b'{"op":"start"}'
EVIDENCE = sha256(b"protocol-only").hexdigest()
SECRETS = {role: secrets.token_hex(32) for role in ("windows", "cloud", "operator")}
DIGESTS = {k: sha256(v.encode()).hexdigest() for k, v in SECRETS.items()}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    class Clock(datetime):
        current = NOW

        @classmethod
        def now(cls, tz):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(collection_service, "datetime", Clock)
    path = tmp_path / "calendar.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "iss-collection-calendar-v1",
                "source": "test window",
                "windows": [
                    {
                        "start": NOW.isoformat(),
                        "end": (NOW + timedelta(minutes=10)).isoformat(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return dict(
        host=HOST,
        database=tmp_path / "state.sqlite",
        calendar=path,
        credential_digests=DIGESTS,
    )


@pytest.fixture
def gateway(settings):
    initialize(
        settings["database"], site="cloud", now=NOW - MIN_INTERVAL, evidence=EVIDENCE
    )
    return build_gateway(**settings)


def _scope(**changes):
    return {
        "type": "http",
        "scheme": "https",
        "http_version": "1.1",
        "path": PATH,
        "raw_path": PATH.encode(),
        "query_string": b"",
        "method": "POST",
        "headers": [
            (b"host", HOST.encode()),
            (b"content-type", b"application/json"),
            (b"authorization", b"Bearer " + SECRETS["cloud"].encode()),
            (b"content-length", str(len(START)).encode()),
        ],
        **changes,
    }


def _exchange(gateway, scope, receive):
    send = AsyncMock()
    asyncio.run(gateway(scope, receive, send))
    if not send.await_count:
        return None
    assert send.await_count == 2
    head, body = (call.args[0] for call in send.await_args_list)
    assert head["type"] == "http.response.start"
    assert body["type"] == "http.response.body"
    headers = dict(head["headers"])
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"content-type"] == b"application/json"
    assert int(headers[b"content-length"]) == len(body["body"]) <= 4096
    return head["status"], body["body"]


class _Wire:
    """Replace only the socket. Keep http.client framing and the full ASGI app."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.connections = 0
        self.calls = []
        self.drop = False

    def connect(self, conn):
        self.connections += 1
        assert (conn.host, conn.port, conn.timeout) == (HOST, 443, 10)
        assert conn._context.verify_mode == ssl.CERT_REQUIRED
        assert conn._context.check_hostname
        assert conn._context.minimum_version >= ssl.TLSVersion.TLSv1_2
        assert conn.debuglevel == 0
        self.data = BytesIO()
        conn.sock = self

    def sendall(self, data):
        self.data.write(data)

    def close(self):
        self.data.close()

    def makefile(self, mode):
        self.data.seek(0)
        assert self.data.readline() == b"POST /v1/collection HTTP/1.1\r\n"
        headers = parse_headers(self.data)
        assert headers["Connection"] == "close"
        assert headers["Accept-Encoding"] == "identity"
        body = self.data.read()
        assert int(headers["Content-Length"]) == len(body)
        self.calls.append(json.loads(body)["op"])
        scope = _scope(
            headers=[(k.lower().encode(), v.encode()) for k, v in headers.items()]
        )
        receive = AsyncMock(
            side_effect=[
                {"type": "http.request", "body": body[:5], "more_body": True},
                {"type": "http.request", "body": body[5:]},
            ]
        )
        status, reply = _exchange(self.gateway, scope, receive)
        if self.drop:
            raise TimeoutError("lost reply " + headers["Authorization"])
        return BytesIO(
            f"HTTP/1.1 {status} Response\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(reply)}\r\n\r\n".encode()
            + reply
        )


@pytest.fixture
def wire(gateway, monkeypatch):
    link = _Wire(gateway)
    monkeypatch.setattr(HTTPSConnection, "connect", lambda conn: link.connect(conn))
    return link


def _transport(role="cloud"):
    return CollectionHttpsTransport(HOST, credential=SECRETS[role])


def test_gateway_never_creates_missing_state(settings):
    with pytest.raises(StateError, match="missing"):
        build_gateway(**settings)
    assert not settings["database"].exists()


def test_role_bound_exchange_through_http_framing_and_persistent_state(wire):
    client = CollectionClient(_transport())
    operator = _transport("operator")
    assert operator(START) == (403, {})
    assert _transport("windows")(START) == (409, {})
    permit = client.start()
    assert permit.slot == "20270101T1000Z"
    assert permit.token not in repr(permit)
    for board in ("TQOB", "TQCB"):
        client.reserve(permit, board)
        client.complete(permit, board, "OBSERVED", EVIDENCE)
    client.finish(permit, EVIDENCE)
    status, state = operator(b'{"op":"status"}')
    assert status == 200 and state["active_slot"] is None
    assert state["site"] == "cloud" and "token" not in state
    assert wire.calls == ["start"] * 3 + ["reserve", "complete"] * 2 + [
        "finish",
        "status",
    ]
    assert wire.connections == len(wire.calls)


def test_lost_reply_reserves_once_and_never_discloses_credentials(wire, settings):
    client = CollectionClient(_transport())
    permit = client.start()
    wire.drop = True
    with pytest.raises(CoordinatorError, match="unknown") as caught:
        client.reserve(permit, "TQOB")
    assert SECRETS["cloud"] not in str(caught.value.__cause__)
    assert caught.value.__cause__.__context__ is None
    assert wire.calls == ["start", "reserve"]
    assert wire.connections == 2
    state = CollectionState(settings["database"])
    assert state.status()["requests"] == {"TQOB": None}
    wire.drop = False
    assert _transport()(START) == (409, {})


def test_server_time_and_calendar_rechecked_after_start(wire):
    client = CollectionClient(_transport())
    permit = client.start()
    collection_service.datetime.current = NOW + timedelta(minutes=8, microseconds=1)
    with pytest.raises(CoordinatorError, match="acknowledge"):
        client.reserve(permit, "TQOB")
    assert wire.calls == ["start", "reserve"]


@pytest.mark.parametrize(
    "changes,status",
    [
        ({"scheme": "http"}, 400),
        ({"http_version": "1.0"}, 400),
        ({"method": "GET"}, 405),
        ({"path": "/other"}, 404),
        ({"raw_path": b"/v1/%63ollection"}, 404),
        ({"query_string": b"secret=value"}, 404),
        ({"root_path": "/other"}, 404),
    ],
)
def test_bad_route_never_reads_body(gateway, changes, status):
    receive = AsyncMock()
    assert _exchange(gateway, _scope(**changes), receive)[0] == status
    receive.assert_not_awaited()


@pytest.mark.parametrize(
    "key,value,status",
    [
        (b"host", b"other.example.test", 400),
        (b"content-type", b"text/html", 415),
        (b"authorization", None, 401),
        (b"authorization", b"Bearer " + b"0" * 64, 401),
        (b"content-length", None, 400),
        (b"content-length", b"0", 400),
        (b"content-length", b"+15", 400),
        (b"content-length", b"015", 400),
        (b"content-length", b"4097", 400),
        (b"content-length", b"1" * 5000, 400),
        (b"content-length", b"\xff", 400),
        (b"transfer-encoding", b"chunked", 400),
        (b"content-encoding", b"gzip", 400),
        (b"x-forwarded-proto", b"https", 400),
        (b"forwarded", b"proto=https", 400),
        (b"expect", b"100-continue", 400),
    ],
)
def test_bad_headers_never_read_body(gateway, key, value, status):
    scope = _scope()
    scope["headers"] = [(k, v) for k, v in scope["headers"] if k != key]
    if value is not None:
        scope["headers"].append((key, value))
    receive = AsyncMock()
    assert _exchange(gateway, scope, receive)[0] == status
    receive.assert_not_awaited()


@pytest.mark.parametrize("key", [b"Host", b"Authorization", b"Content-Length"])
def test_duplicate_headers_blocked_before_body(gateway, key):
    scope = _scope()
    scope["headers"].append((key, dict(scope["headers"])[key.lower()]))
    receive = AsyncMock()
    assert _exchange(gateway, scope, receive)[0] == 400
    receive.assert_not_awaited()


@pytest.mark.parametrize("part", [START[:-1], START + b" ", START + bytes(4096)])
def test_wrong_length_never_starts_cycle(gateway, settings, part):
    receive = AsyncMock(return_value={"type": "http.request", "body": part})
    assert _exchange(gateway, _scope(), receive)[0] == 400
    assert CollectionState(settings["database"]).status()["active_slot"] is None


def test_disconnect_and_read_timeout_do_not_dispatch(gateway, settings):
    receive = AsyncMock(return_value={"type": "http.disconnect"})
    assert _exchange(gateway, _scope(), receive) is None
    short = CollectionHttpsGateway(gateway._service, host=HOST, timeout=0.01)
    assert _exchange(short, _scope(), asyncio.Event().wait)[0] == 408
    assert CollectionState(settings["database"]).status()["active_slot"] is None


@pytest.mark.parametrize("bad", [b"private", float("nan"), "private" * 4096])
def test_unserializable_or_oversized_state_is_not_returned(gateway, monkeypatch, bad):
    monkeypatch.setattr(gateway._service._state, "status", lambda: {"item": bad})
    scope = _scope()
    command = b'{"op":"status"}'
    scope["headers"][2] = (b"authorization", b"Bearer " + SECRETS["operator"].encode())
    scope["headers"][3] = (b"content-length", str(len(command)).encode())
    receive = AsyncMock(return_value={"type": "http.request", "body": command})
    status, body = _exchange(gateway, scope, receive)
    assert status == 503 and json.loads(body) == {"error": "COORDINATOR_UNAVAILABLE"}


def test_worker_stops_if_slot_changes_while_waiting_for_reserve(
    wire, tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "examples.board_quote_cycle.disk_usage", lambda _: Mock(free=2**40)
    )
    collect = Mock()
    clocks = iter([NOW, NOW + timedelta(minutes=15)])
    with pytest.raises(CoordinatorError, match="reconciliation"):
        coordinated_cycle(
            tmp_path / "private",
            "protocol-only",
            client=CollectionClient(_transport()),
            collect=collect,
            check_window=lambda now: True,
            clock=lambda: next(clocks),
            pause=lambda seconds: None,
        )
    assert wire.calls == ["start", "reserve"]
    collect.assert_not_called()
