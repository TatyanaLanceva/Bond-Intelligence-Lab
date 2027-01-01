"""One-shot HTTPS commands for the private coordinator. No listener or scheduler."""

import asyncio
import json
import re
import ssl
from contextlib import closing
from http.client import HTTPSConnection

from .collection_client import CoordinatorError
from .collection_protocol import MAX_BODY, decode_object
from .collection_service import CollectionService

_PATH = "/v1/collection"
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_FORBIDDEN = {
    b"content-encoding",
    b"transfer-encoding",
    b"expect",
    b"forwarded",
    b"upgrade",
    b"trailer",
}


def _settings(host: str, timeout: float) -> None:
    if type(host) is not str or len(host) > 253:
        raise ValueError("a single coordinator DNS name is required")
    labels = host.split(".")
    if (
        len(labels) < 2
        or not all(_LABEL.fullmatch(label) for label in labels)
        or not labels[-1].isalpha()
    ):
        raise ValueError("expected a canonical lower-case coordinator DNS name")
    if type(timeout) not in (int, float) or not 0 < timeout <= 30:
        raise ValueError("invalid coordinator timeout")


def _length(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,3}", value) or int(value) > MAX_BODY:
        raise ValueError("invalid command length")
    return int(value)


def _reply(response) -> dict:
    headers = response.headers
    lengths = headers.get_all("Content-Length", [])
    if (
        response.version != 11
        or len(lengths) != 1
        or headers.get_all("Content-Type") != ["application/json"]
        or "Content-Encoding" in headers
        or "Transfer-Encoding" in headers
        or response.chunked
        or headers.defects
    ):
        raise ValueError("invalid coordinator response headers")
    length = _length(lengths[0])
    data = response.read(length)
    if len(data) != length:
        raise ValueError("incomplete coordinator response")
    return decode_object(data)


class CollectionHttpsTransport:
    """Pass an instance to CollectionClient. One connection per command."""

    def __init__(self, host: str, *, credential: str, timeout: float = 10.0):
        _settings(host, timeout)
        if type(credential) is not str or not re.fullmatch(r"[a-f0-9]{64}", credential):
            raise ValueError("a coordinator credential is required")
        self._host = host
        self._authorization = "Bearer " + credential
        self._timeout = timeout
        # Avoid implicit TLS key logging via SSLKEYLOGFILE.
        self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self._tls.hostname_checks_common_name = False
        self._tls.load_default_certs(ssl.Purpose.SERVER_AUTH)

    def __call__(self, body: bytes) -> tuple[int, dict]:
        if type(body) is not bytes or not 1 <= len(body) <= MAX_BODY:
            raise CoordinatorError("invalid command size")
        if self._tls.verify_mode != ssl.CERT_REQUIRED or not self._tls.check_hostname:
            raise CoordinatorError("TLS verification is required")
        try:
            with closing(
                HTTPSConnection(
                    self._host, 443, timeout=self._timeout, context=self._tls
                )
            ) as connection:
                connection.set_debuglevel(0)
                connection.request(
                    "POST",
                    _PATH,
                    body=body,
                    headers={
                        "Authorization": self._authorization,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                    },
                )
                with closing(connection.getresponse()) as response:
                    if response.status != 200:
                        # Neither consume an error page nor follow a redirect.
                        return response.status, {}
                    return 200, _reply(response)
        except Exception:
            # Do not let a remote header, partial reply or token escape in a chain.
            pass
        raise CoordinatorError("coordinator outcome unknown")


class _Rejected(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


async def _read_command(receive, length):
    data = bytearray()
    for _ in range(length + 1):
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        chunk = message.get("body", b"")
        if (
            message["type"] != "http.request"
            or type(chunk) is not bytes
            or len(chunk) > length - len(data)
        ):
            break
        data.extend(chunk)
        if not message.get("more_body", False):
            if len(data) == length:
                return bytes(data)
            break
    raise _Rejected(400, "INVALID_BODY")


class CollectionHttpsGateway:
    """ASGI 3 app for a trusted private TLS server with proxy headers disabled."""

    def __init__(self, service: CollectionService, *, host: str, timeout: float = 10.0):
        _settings(host, timeout)
        self._host = host.encode("ascii")
        self._service = service
        self._timeout = timeout

    def _validate(self, scope):
        if scope.get("scheme") != "https" or scope.get("http_version") != "1.1":
            raise _Rejected(400, "HTTPS_REQUIRED")
        if (
            scope.get("path") != _PATH
            or scope.get("raw_path") != _PATH.encode("ascii")
            or scope.get("root_path")
            or scope.get("query_string") != b""
        ):
            raise _Rejected(404, "NOT_FOUND")
        if scope.get("method") != "POST":
            raise _Rejected(405, "POST_REQUIRED")
        headers = {}
        for key, value in scope["headers"]:
            key = key.lower()
            if key in headers or key in _FORBIDDEN or key.startswith(b"x-forwarded-"):
                raise _Rejected(400, "INVALID_HEADERS")
            headers[key] = value
        if headers.get(b"host") != self._host:
            raise _Rejected(400, "INVALID_HOST")
        if headers.get(b"content-type") != b"application/json":
            raise _Rejected(415, "JSON_REQUIRED")
        try:
            length = _length(headers.get(b"content-length", b"").decode("ascii"))
        except ValueError:
            raise _Rejected(400, "INVALID_LENGTH") from None
        authorization = headers.get(b"authorization", b"").decode("latin-1")
        if not self._service.accepts_credentials(authorization):
            raise _Rejected(401, "UNAUTHORIZED")
        return authorization, length

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close"})
            return
        if scope["type"] != "http":
            raise NotImplementedError("HTTP only")
        try:
            authorization, length = self._validate(scope)
            async with asyncio.timeout(self._timeout):
                body = await _read_command(receive, length)
            if body is None:
                return
            # A caller disconnecting here cannot undo an SQLite commit.
            status, reply = await asyncio.to_thread(
                self._service.dispatch, authorization, body
            )
        except _Rejected as exc:
            status, reply = exc.status, {"error": exc.code}
        except TimeoutError:
            status, reply = 408, {"error": "TIMEOUT"}
        except Exception:
            status, reply = 503, {"error": "COORDINATOR_UNAVAILABLE"}

        try:
            data = json.dumps(reply, separators=(",", ":"), allow_nan=False).encode()
            if not isinstance(reply, dict) or len(data) > MAX_BODY:
                raise ValueError("invalid reply")
        except (ValueError, TypeError, RecursionError):
            status, data = 503, b'{"error":"COORDINATOR_UNAVAILABLE"}'
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(data)).encode("ascii")),
            (b"cache-control", b"no-store"),
        ]
        if status == 401:
            headers.append((b"www-authenticate", b"Bearer"))
        if status == 405:
            headers.append((b"allow", b"POST"))
        await send(
            {"type": "http.response.start", "status": status, "headers": headers}
        )
        await send({"type": "http.response.body", "body": data})
