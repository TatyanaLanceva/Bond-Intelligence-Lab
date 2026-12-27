"""Transport-neutral coordinator API; no listener or external requests."""

import hmac
import json
import re
from datetime import datetime, timezone
from hashlib import sha256

from bond_intelligence.infrastructure.market_data.collection_state import (
    StateError,
    _slot,
)

_ROLES = ("windows", "cloud", "operator")
_WORKER = {
    "start": set(),
    "reserve": {"token", "board"},
    "complete": {"token", "board", "result", "evidence"},
    "finish": {"token", "evidence"},
}
_OPERATOR = {
    "status": set(),
    "recover": {"site", "slot", "evidence"},
    "handoff": {"old_site", "new_site", "evidence"},
}
_MAX_BODY = 4096


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _invalid_constant(value):
    raise ValueError("invalid JSON constant")


def _request(body):
    if type(body) is not bytes or not 1 <= len(body) <= _MAX_BODY:
        raise ValueError("invalid body")
    request = json.loads(
        body.decode("utf-8"),
        object_pairs_hook=_unique,
        parse_constant=_invalid_constant,
    )
    if not isinstance(request, dict) or not all(
        type(item) is str and 0 < len(item) <= 128 for item in request.values()
    ):
        raise ValueError("invalid fields")
    return request


class CollectionService:
    """Authenticate and authorize one call; time and calendar are server-owned.

    This is not an HTTP server. The future authenticated HTTPS gateway must
    bound request size before reading and must not log credentials or tokens.
    """

    def __init__(self, state, *, credential_digests, window_guard, clock=None):
        if (
            not isinstance(credential_digests, dict)
            or set(credential_digests) != set(_ROLES)
            or not all(
                type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value)
                for value in credential_digests.values()
            )
            or len(set(credential_digests.values())) != len(_ROLES)
        ):
            raise ValueError("distinct credential digests are required")
        if not callable(window_guard) or (clock is not None and not callable(clock)):
            raise ValueError("a server calendar guard and clock are required")
        self._state = state
        self._digests = dict(credential_digests)
        self._guard = window_guard
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _role(self, authorization):
        if type(authorization) is not str or not re.fullmatch(
            r"Bearer [a-f0-9]{64}", authorization
        ):
            return None
        digest = sha256(authorization[7:].encode("ascii")).hexdigest()
        matches = [
            role for role in _ROLES if hmac.compare_digest(self._digests[role], digest)
        ]
        return matches[0] if len(matches) == 1 else None

    def dispatch(self, authorization, body):
        """Return (status, JSON-ready object); do not automatically retry."""
        role = self._role(authorization)
        if role is None:
            return 401, {"error": "UNAUTHORIZED"}
        try:
            request = _request(body)
        except (ValueError, RecursionError):
            return 400, {"error": "INVALID_REQUEST"}
        action = request.pop("op", None)
        allowed = _OPERATOR if role == "operator" else _WORKER
        if action not in allowed:
            return 403, {"error": "FORBIDDEN"}
        if set(request) != allowed[action]:
            return 400, {"error": "INVALID_FIELDS"}
        if "token" in request and not re.fullmatch(r"[a-f0-9]{32}", request["token"]):
            return 400, {"error": "INVALID_TOKEN"}
        try:
            if action == "status":
                return 200, self._state.status()
            now = self._clock()
            if action in ("start", "reserve") and self._guard(now) is not True:
                return 409, {"error": "OUTSIDE_ALLOWED_WINDOW"}
            if action == "start":
                token = self._state.start(site=role, now=now)
                return 200, {"token": token, "slot": _slot(now)}
            if action == "reserve":
                self._state.reserve_request(site=role, now=now, **request)
                return 200, {"reserved": True}
            if action == "complete":
                self._state.complete_request(site=role, now=now, **request)
            elif action == "finish":
                self._state.finish(site=role, now=now, **request)
            elif action == "recover":
                self._state.recover_slot(now=now, **request)
            elif action == "handoff":
                self._state.handoff(now=now, **request)
            return 200, {"recorded": True}
        except StateError:
            return 409, {"error": "STATE_BLOCKED"}
        except Exception:
            # Unknown outcomes are fail-closed. Never reveal backend details.
            return 503, {"error": "COORDINATOR_UNAVAILABLE"}
