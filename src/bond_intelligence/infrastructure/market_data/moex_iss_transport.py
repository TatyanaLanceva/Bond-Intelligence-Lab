"""Provider-gated MOEX ISS URL profile and transport.

The transport delegates all HTTPS safety properties to ``IssHttpTransport``
and only narrows the allowed host/path to the public ISS service.  It returns
the original response bytes and is therefore directly compatible with
``collect_pages``.  Constructing a profile or transport never grants source
permission; a matching ``SourcePermission`` is still required before a
connection is opened.
"""

from __future__ import annotations

import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPSConnection
from time import sleep
from urllib.parse import urlencode, urlsplit

from .iss_http_transport import (
    HttpPolicy,
    IssHttpTransport,
    SourcePermission,
)

_MOEX_ISS_HOST = "iss.moex.com"
_MOEX_ISS_PATH_PREFIX = "/iss/"
_SEGMENT_RE = re.compile(r"[A-Za-z0-9_.-]+\Z")
_DEFAULT_POLICY = HttpPolicy()


class MoexIssSourceError(ValueError):
    """Invalid MOEX ISS source profile or endpoint."""


def _segment(value: str, name: str) -> str:
    if (
        not isinstance(value, str)
        or value in {".", ".."}
        or _SEGMENT_RE.fullmatch(value) is None
    ):
        raise ValueError(f"{name} must be a nonblank ASCII path segment")
    return value


def _optional_segment(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    return _segment(value, name)


def _security(value: str) -> str:
    return _segment(value, "security")


@dataclass(frozen=True, slots=True)
class MoexIssSourceProfile:
    """Build candidate ISS endpoints without performing network I/O.

    ``engine``, ``market`` and ``board`` are source path components, not
    inferred trading semantics.  The caller must verify that the selected
    board and field units are appropriate for the requested instrument.
    """

    base_url: str = "https://iss.moex.com/iss"
    engine: str = "stock"
    market: str = "bonds"
    board: str | None = None
    meta: str = "off"

    def __post_init__(self) -> None:
        if not isinstance(self.base_url, str):
            raise TypeError("base_url must be str")
        parsed = urlsplit(self.base_url)
        if (
            parsed.scheme != "https"
            or parsed.hostname != _MOEX_ISS_HOST
            or parsed.port not in (None, 443)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path.rstrip("/") != "/iss"
        ):
            raise MoexIssSourceError(
                "base_url must be https://iss.moex.com/iss without query"
            )
        _segment(self.engine, "engine")
        _segment(self.market, "market")
        _optional_segment(self.board, "board")
        if not isinstance(self.meta, str) or self.meta not in {"off", "on"}:
            raise ValueError("meta must be 'off' or 'on'")

    @property
    def _root(self) -> str:
        return self.base_url.rstrip("/")

    def _query(self) -> str:
        return urlencode((("iss.meta", self.meta),))

    def _scope(self, *, board: str | None = None) -> str:
        selected_board = self.board if board is None else board
        _optional_segment(selected_board, "board")
        parts = ["engines", self.engine, "markets", self.market]
        if selected_board is not None:
            parts.extend(("boards", selected_board))
        return "/".join(parts)

    def current_endpoint(
        self, security: str | None = None, *, board: str | None = None
    ) -> str:
        """Build a current ``engines`` endpoint for one optional security."""

        path = f"{self._root}/{self._scope(board=board)}/securities"
        if security is not None:
            path += f"/{_security(security)}"
        return f"{path}.json?{self._query()}"

    def schedule_endpoint(self, security: str, block: str) -> str:
        """Request one independently paged bondization block."""
        if block not in ("coupons", "amortizations", "offers"):
            raise ValueError("unsupported bondization block")
        path = f"{self._root}/securities/{_security(security)}/bondization.json"
        return f"{path}?{self._query()}&iss.only={block},{block}.cursor"

    def reference_endpoint(self, *, board: str | None = None, limit: int = 100) -> str:
        """Build a bounded securities-only endpoint for SECID discovery.

        The endpoint is a candidate provider route.  ``limit`` is deliberately
        bounded before it reaches the URL; pagination and provider-specific
        completeness remain caller responsibilities.
        """

        if type(limit) is not int or not 0 < limit <= 1_000:
            raise ValueError("limit must be an integer from 1 through 1000")
        path = f"{self._root}/{self._scope(board=board)}/securities.json"
        query = (
            ("iss.meta", self.meta),
            ("iss.only", "securities"),
            ("limit", str(limit)),
        )
        return f"{path}?{urlencode(query)}"

    def history_endpoint(
        self,
        security: str | None = None,
        *,
        board: str | None = None,
        from_date: str | None = None,
        till_date: str | None = None,
    ) -> str:
        """Build a cursor-paginated ``history`` endpoint.

        Date strings are passed through as source query values only after a
        conservative YYYY-MM-DD check.  The ISS transport adds ``start``;
        callers must not add it here.
        """

        path = f"{self._root}/history/{self._scope(board=board)}/securities"
        if security is not None:
            path += f"/{_security(security)}"
        query: list[tuple[str, str]] = [("iss.meta", self.meta)]
        for name, value in (("from", from_date), ("till", till_date)):
            if value is not None:
                if not isinstance(value, str) or not re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
                ):
                    raise ValueError(f"{name} must be YYYY-MM-DD")
                query.append((name, value))
        return f"{path}.json?{urlencode(query)}"


class MoexIssTransport:
    """HTTPS transport restricted to ``iss.moex.com/iss``.

    The callable interface is ``fetch(start: int) -> bytes`` and matches the
    existing ``collect_pages`` contract.  ``fetch_current()`` supports a
    non-paginated current-quote endpoint.  No request is made unless the
    supplied ``SourcePermission.endpoint`` exactly matches the endpoint.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        permission: SourcePermission | None = None,
        policy: HttpPolicy = _DEFAULT_POLICY,
        tls_context_factory: Callable[[], ssl.SSLContext] = ssl.create_default_context,
        connection_factory: Callable[..., HTTPSConnection] = HTTPSConnection,
        wait: Callable[[float], None] = sleep,
    ) -> None:
        _validate_endpoint(endpoint)
        self._endpoint = endpoint
        self._transport = IssHttpTransport(
            endpoint,
            permission=permission,
            policy=policy,
            tls_context_factory=tls_context_factory,
            connection_factory=connection_factory,
            wait=wait,
        )

    @property
    def endpoint(self) -> str:
        """Return the configured endpoint; no credentials are stored."""

        return self._endpoint

    def __call__(self, start: int) -> bytes:
        """Fetch one raw ISS page for a zero-based offset."""

        return self._transport(start)

    def fetch_current(self) -> bytes:
        """Fetch one raw non-paginated ISS response without ``start``."""

        return self._transport.fetch_once()


def _validate_endpoint(endpoint: str) -> None:
    if not isinstance(endpoint, str):
        raise TypeError("endpoint must be str")
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "https"
        or parsed.hostname != _MOEX_ISS_HOST
        or parsed.port not in (None, 443)
        or not parsed.path.startswith(_MOEX_ISS_PATH_PREFIX)
        or "%" in parsed.path
        or any(part in {"", ".", ".."} for part in parsed.path.split("/")[1:])
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise MoexIssSourceError("MOEX ISS endpoint must use https://iss.moex.com/iss/")


__all__ = ["MoexIssSourceError", "MoexIssSourceProfile", "MoexIssTransport"]
