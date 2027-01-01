"""Fail-closed worker client for an injected coordinator transport."""

import json
import re
from dataclasses import dataclass, field


class CoordinatorError(ValueError):
    """No new work is allowed after a missing or invalid acknowledgement."""


@dataclass(frozen=True)
class CyclePermit:
    token: str = field(repr=False)
    slot: str


class CollectionClient:
    """One command, one transport call. No automatic retries.

    The injected transport must authenticate to the one trusted coordinator,
    validate TLS, enforce time and size limits and never retry on its own.
    """

    def __init__(self, send):
        if not callable(send):
            raise TypeError("a coordinator transport is required")
        self._send = send

    def _call(self, op, **fields):
        body = json.dumps({"op": op, **fields}, separators=(",", ":")).encode()
        try:
            status, reply = self._send(body)
        except Exception as exc:
            raise CoordinatorError("coordinator outcome unknown") from exc
        if type(status) is not int or status != 200 or type(reply) is not dict:
            raise CoordinatorError("coordinator did not acknowledge command")
        return reply

    def start(self):
        reply = self._call("start")
        if (
            set(reply) != {"token", "slot"}
            or type(reply["token"]) is not str
            or not re.fullmatch(r"[a-f0-9]{32}", reply["token"])
            or type(reply["slot"]) is not str
            or not re.fullmatch(r"[0-9]{8}T[0-9]{4}Z", reply["slot"])
        ):
            raise CoordinatorError("invalid cycle permit")
        return CyclePermit(reply["token"], reply["slot"])

    def _ack(self, op, key, **fields):
        reply = self._call(op, **fields)
        if set(reply) != {key} or reply[key] is not True:
            raise CoordinatorError("invalid coordinator acknowledgement")

    def reserve(self, permit, board):
        self._ack("reserve", "reserved", token=permit.token, board=board)

    def complete(self, permit, board, result, evidence):
        self._ack(
            "complete",
            "recorded",
            token=permit.token,
            board=board,
            result=result,
            evidence=evidence,
        )

    def finish(self, permit, evidence):
        self._ack("finish", "recorded", token=permit.token, evidence=evidence)
