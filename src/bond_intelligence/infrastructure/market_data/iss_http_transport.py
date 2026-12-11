"""Explicitly authorized HTTPS page fetcher for collect_pages."""

from __future__ import annotations

import math
import re
import ssl
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPResponse, HTTPSConnection, IncompleteRead
from time import sleep
from urllib.parse import parse_qsl, urlencode, urlsplit

from .iss_collector import CollectionLimits

_RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
_RETRY_ERRORS = (TimeoutError, ConnectionError, IncompleteRead)
_ASCTIME_DATE = re.compile(
    r"[A-Za-z]{3} [A-Za-z]{3} (?: [0-9]|[0-9]{2}) "
    r"[0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4}"
)


class HttpTransportError(ValueError):
    """An HTTPS page could not be fetched safely."""


class _BoundedHttpResponse(HTTPResponse):
    def _read_next_chunk_size(self) -> int:
        size = super()._read_next_chunk_size()
        # HTTPResponse.read1 can pass a negative chunk size to the underlying
        # reader, treating it as a request to read without our byte limit.
        if size < 0:
            raise HTTPException("Invalid chunk size")
        return size


@dataclass(frozen=True, slots=True)
class SourcePermission:
    """Caller attestation of collection rights for the exact configured URL."""

    endpoint: str
    evidence: str

    def __post_init__(self) -> None:
        if not isinstance(self.evidence, str) or not self.evidence.strip():
            raise ValueError("Permission evidence must be a nonblank reference")


@dataclass(frozen=True, slots=True)
class HttpPolicy:
    max_page_bytes: int = CollectionLimits().max_page_bytes
    timeout: float = 10.0
    max_attempts: int = 3
    initial_backoff: float = 0.5
    max_backoff: float = 10.0

    def __post_init__(self) -> None:
        for name in ("max_page_bytes", "max_attempts"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for name in ("timeout", "initial_backoff", "max_backoff"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not 0 < value <= 3600:
                raise ValueError(f"{name} must be in (0, 3600] seconds")
        if self.initial_backoff > self.max_backoff:
            raise ValueError("initial_backoff must not exceed max_backoff")


def _retry_after(raw: str | None) -> float | None:
    if raw is None:
        return None
    raw = raw.strip()
    if raw.isascii() and raw.isdecimal():
        digits = raw.lstrip("0")
        # Avoid converting attacker-controlled, arbitrarily long integers.
        return float(digits or "0") if len(digits) <= 4 else math.inf
    try:
        date = parsedate_to_datetime(raw)
        if date.tzinfo is None and _ASCTIME_DATE.fullmatch(raw):
            # HTTP's obsolete asctime form represents UTC without a zone token.
            date = date.replace(tzinfo=timezone.utc)
        if date.tzinfo is not None:
            return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, OverflowError):
        pass
    return None


def _read_body(response: HTTPResponse, limit: int) -> bytes:
    encodings = response.headers.get_all("Content-Encoding", [])
    transfers = response.headers.get_all("Transfer-Encoding", [])
    lengths = response.headers.get_all("Content-Length", [])
    if encodings and [value.strip().lower() for value in encodings] != ["identity"]:
        raise HttpTransportError("Unsupported HTTP content encoding")
    if transfers:
        if (
            lengths
            or len(transfers) != 1
            or transfers[0].strip(" \t").lower() != "chunked"
        ):
            raise HttpTransportError("Unsupported HTTP transfer framing")
        if not response.chunked:
            # CPython does not strip trailing HTTP whitespace from this header.
            response.chunked = True
            response.chunk_left = None

    expected = None
    if lengths:
        length = lengths[0].strip()
        if len(lengths) != 1 or not length.isascii() or not length.isdecimal():
            raise HttpTransportError("Invalid HTTP Content-Length")
        try:
            expected = int(length)
        except ValueError:
            raise HttpTransportError("Invalid HTTP Content-Length") from None
        if expected > limit:
            raise HttpTransportError("HTTP page byte limit exceeded")

    body = bytearray()
    while chunk := response.read1(min(65536, limit - len(body) + 1)):
        if len(chunk) > limit - len(body):
            raise HttpTransportError("HTTP page byte limit exceeded")
        body.extend(chunk)
    if expected is not None and expected != len(body):
        raise IncompleteRead(b"", expected - len(body))
    return bytes(body)


class IssHttpTransport:
    """HTTPS adapter with injectable connection factory and sleeper.

    Calling the instance fetches one cursor page and appends ``start``.  The
    ``fetch_once`` method fetches the configured endpoint without adding a
    pagination parameter, which is used by non-paginated quote endpoints.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        permission: SourcePermission | None = None,
        policy: HttpPolicy = HttpPolicy(),
        authorization: str | None = None,
        tls_context_factory: Callable[[], ssl.SSLContext] = ssl.create_default_context,
        connection_factory: Callable[..., HTTPSConnection] = HTTPSConnection,
        wait: Callable[[float], None] = sleep,
    ) -> None:
        if (
            not isinstance(endpoint, str)
            or not endpoint.isascii()
            or any(ord(char) <= 32 or ord(char) == 127 for char in endpoint)
            or "#" in endpoint
        ):
            raise ValueError("Expected an ASCII HTTPS URL without a fragment")
        url = urlsplit(endpoint)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or "\\" in url.netloc + url.path
            or url.port == 0
            or url.path.startswith("//")
        ):
            raise ValueError("Expected an HTTPS endpoint without credentials")
        query = parse_qsl(url.query, keep_blank_values=True, errors="strict")
        if any(key == "start" for key, _ in query):
            raise ValueError("Endpoint must not set start")
        if authorization is not None and (
            not isinstance(authorization, str)
            or not authorization.isascii()
            or not authorization.strip()
            or authorization != authorization.strip()
            or any(ord(char) < 0x20 or ord(char) == 0x7F for char in authorization)
        ):
            raise ValueError("authorization must be a canonical ASCII header value")
        if not callable(tls_context_factory):
            raise TypeError("tls_context_factory must be callable")
        self._endpoint = endpoint
        self._host = url.hostname
        self._port = url.port
        self._path = url.path or "/"
        self._query = query
        self._permission = permission
        self._policy = policy
        self._authorization = authorization
        self._tls_context_factory = tls_context_factory
        self._connection_factory = connection_factory
        self._wait = wait

    def __call__(self, start: int) -> bytes:
        if type(start) is not int or start < 0:
            raise ValueError("start must be a nonnegative integer")
        return self._fetch(start)

    def fetch_once(self) -> bytes:
        """Fetch the configured endpoint without adding ``start``."""

        return self._fetch(None)

    def _fetch(self, start: int | None) -> bytes:
        if (
            not isinstance(self._permission, SourcePermission)
            or self._permission.endpoint != self._endpoint
        ):
            raise HttpTransportError("Source permission must match the HTTPS endpoint")

        policy = self._policy
        query = self._query if start is None else [*self._query, ("start", start)]
        target = self._path
        if query:
            target = f"{target}?{urlencode(query)}"
        try:
            context = self._tls_context_factory()
        except Exception as exc:
            raise HttpTransportError("TLS context creation failed") from exc
        if (
            not isinstance(context, ssl.SSLContext)
            or context.verify_mode != ssl.CERT_REQUIRED
            or not context.check_hostname
        ):
            raise HttpTransportError(
                "TLS context must require certificate and hostname verification"
            )
        backoff = policy.initial_backoff
        for attempt in range(1, policy.max_attempts + 1):
            retry_after = None
            try:
                with closing(
                    self._connection_factory(
                        self._host, self._port, timeout=policy.timeout, context=context
                    )
                ) as connection:
                    connection.response_class = _BoundedHttpResponse
                    headers = {
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                    }
                    if self._authorization is not None:
                        headers["Authorization"] = self._authorization
                    connection.request(
                        "GET",
                        target,
                        headers=headers,
                    )
                    with closing(connection.getresponse()) as response:
                        if response.status == 200:
                            return _read_body(response, policy.max_page_bytes)
                        if (
                            response.status not in _RETRY_STATUSES
                            or attempt == policy.max_attempts
                        ):
                            raise HttpTransportError(f"HTTP status {response.status}")
                        retry_after = _retry_after(response.getheader("Retry-After"))
            except _RETRY_ERRORS as exc:
                if attempt == policy.max_attempts:
                    raise HttpTransportError("HTTPS page attempts exhausted") from exc
            except HTTPException as exc:
                raise HttpTransportError("Invalid HTTP response") from exc
            except OSError as exc:
                raise HttpTransportError("HTTPS connection failed") from exc

            if retry_after is not None and retry_after > policy.max_backoff:
                raise HttpTransportError("Retry-After exceeds the permitted wait")
            self._wait(max(backoff, retry_after or 0.0))
            backoff = min(policy.max_backoff, backoff * 2)
        raise AssertionError("Unreachable retry state")
