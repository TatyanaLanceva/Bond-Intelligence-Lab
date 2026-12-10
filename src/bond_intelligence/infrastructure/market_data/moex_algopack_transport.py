"""Explicitly gated Bearer transport for the MOEX ALGOPACK endpoint."""

from __future__ import annotations

import os
import ssl
from collections.abc import Callable
from http.client import HTTPSConnection
from time import sleep
from urllib.parse import urlsplit

from .iss_http_transport import (
    HttpPolicy,
    IssHttpTransport,
    SourcePermission,
)

_ALGOPACK_HOST = "apim.moex.com"
_ALGOPACK_PATH_PREFIX = "/iss/"
_DEFAULT_TOKEN_ENV = "MOEX_API_TOKEN"
_DEFAULT_POLICY = HttpPolicy()


class MoexAlgopackTransport:
    """Fetch authenticated MOEX pages for ``collect_pages``.

    The token is read once during construction and is never included in an
    exception, property or log value.  The exact endpoint still requires a
    matching :class:`SourcePermission` before the connection factory is
    touched.  This class does not validate the commercial subscription or
    redistribute any response data; the caller must provide evidence for that
    decision.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        token: str | None = None,
        token_env: str = _DEFAULT_TOKEN_ENV,
        permission: SourcePermission | None = None,
        policy: HttpPolicy = _DEFAULT_POLICY,
        tls_context_factory: Callable[[], ssl.SSLContext] = ssl.create_default_context,
        connection_factory: Callable[..., HTTPSConnection] = HTTPSConnection,
        wait: Callable[[float], None] = sleep,
    ) -> None:
        url = urlsplit(endpoint)
        if (
            url.scheme != "https"
            or url.hostname != _ALGOPACK_HOST
            or not url.path.startswith(_ALGOPACK_PATH_PREFIX)
        ):
            raise ValueError(
                "MOEX ALGOPACK endpoint must use https://apim.moex.com/iss/"
            )
        if (
            not isinstance(token_env, str)
            or not token_env
            or token_env != token_env.strip()
            or any(ord(char) <= 32 or ord(char) == 127 for char in token_env)
        ):
            raise ValueError("token_env must be a canonical environment name")
        token = token if token is not None else os.environ.get(token_env)
        if (
            not isinstance(token, str)
            or not token
            or token != token.strip()
            or not token.isascii()
            or any(ord(char) < 0x21 or ord(char) == 0x7F for char in token)
        ):
            raise ValueError("MOEX API token is missing or invalid")
        self._endpoint = endpoint
        self._transport = IssHttpTransport(
            endpoint,
            permission=permission,
            policy=policy,
            authorization=f"Bearer {token}",
            tls_context_factory=tls_context_factory,
            connection_factory=connection_factory,
            wait=wait,
        )

    @property
    def endpoint(self) -> str:
        """Return the configured endpoint without exposing the API token."""
        return self._endpoint

    def __call__(self, start: int) -> bytes:
        """Fetch one authenticated raw page for a zero-based offset."""
        return self._transport(start)


__all__ = ["MoexAlgopackTransport"]
