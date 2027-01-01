"""Shared JSON bounds for both sides of the collection service."""

import json

MAX_BODY = 4096


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _invalid_constant(value):
    raise ValueError("invalid JSON constant")


def decode_object(body: bytes) -> dict:
    """Read one bounded UTF-8 object with unique keys at every level."""
    if type(body) is not bytes or not 1 <= len(body) <= MAX_BODY:
        raise ValueError("invalid body")
    request = json.loads(
        body.decode("utf-8"),
        object_pairs_hook=_unique,
        parse_constant=_invalid_constant,
    )
    if not isinstance(request, dict):
        raise ValueError("expected a JSON object")
    return request
