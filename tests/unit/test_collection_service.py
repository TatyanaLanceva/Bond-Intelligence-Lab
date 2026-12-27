"""Offline tests of the role-bound coordinator command interface."""

import json
from datetime import datetime, timezone
from hashlib import sha256

import pytest

from bond_intelligence.infrastructure.market_data.collection_service import (
    CollectionService,
)
from bond_intelligence.infrastructure.market_data.collection_state import (
    MIN_INTERVAL,
    CollectionState,
    initialize,
)

NOW = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
READY = NOW + MIN_INTERVAL
EVIDENCE = "a" * 64
TOKENS = {"windows": "1" * 64, "cloud": "2" * 64, "operator": "3" * 64}
DIGESTS = {
    role: sha256(value.encode("ascii")).hexdigest() for role, value in TOKENS.items()
}


@pytest.fixture
def service(tmp_path):
    path = tmp_path / "coordinator.sqlite"
    initialize(path, site="windows", now=NOW, evidence=EVIDENCE)
    settings = {"now": READY, "open": True}
    api = CollectionService(
        CollectionState(path),
        credential_digests=DIGESTS,
        window_guard=lambda now: settings["open"],
        clock=lambda: settings["now"],
    )
    return api, settings


def call(api, role, op, **fields):
    body = json.dumps({"op": op, **fields}).encode("utf-8")
    return api.dispatch(f"Bearer {TOKENS[role]}", body)


def start(api):
    status, reply = call(api, "windows", "start")
    assert status == 200
    return reply["token"]


@pytest.mark.parametrize(
    "header", [None, "", "Bearer unknown", "Bearer " + "9" * 64, TOKENS["windows"]]
)
def test_invalid_authentication(service, header):
    api, _ = service
    assert api.dispatch(header, b'{"op":"start"}') == (401, {"error": "UNAUTHORIZED"})


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{} " * 2000,
        b'{"op":"start","op":"reserve"}',
        b'{"op":"start","extra":NaN}',
        b'{"op":"start","extra":true}',
        b"[]",
        b"\xff",
    ],
)
def test_invalid_or_oversized_json(service, body):
    api, _ = service
    assert api.dispatch(f"Bearer {TOKENS['windows']}", body)[0] == 400


@pytest.mark.parametrize(
    ("role", "op"),
    [
        ("windows", "status"),
        ("cloud", "recover"),
        ("windows", "handoff"),
        ("operator", "start"),
        ("operator", "reserve"),
    ],
)
def test_roles_are_separate(service, role, op):
    api, _ = service
    assert call(api, role, op)[0] == 403


def test_client_cannot_choose_time_or_site(service):
    api, _ = service
    assert call(api, "windows", "start", now=READY.isoformat())[0] == 400
    assert call(api, "cloud", "start", site="windows")[0] == 400
    assert call(api, "cloud", "start")[0] == 409
    assert start(api)


def test_lost_start_response_is_not_replayed(service):
    api, settings = service
    start(api)
    assert call(api, "windows", "start")[0] == 409
    status, result = call(api, "operator", "status")
    assert status == 200
    assert result["active_slot"] == "20260101T1015Z"
    assert "token" not in result
    response = call(
        api,
        "operator",
        "recover",
        site="windows",
        slot="20260101T1000Z",
        evidence=EVIDENCE,
    )
    assert response[0] == 409
    response = call(
        api,
        "operator",
        "recover",
        site="windows",
        slot=result["active_slot"],
        evidence=EVIDENCE,
    )
    assert response[0] == 200
    assert call(api, "windows", "start")[0] == 409
    settings["now"] += MIN_INTERVAL
    assert start(api)


def test_lost_reservation_blocks_replay_and_second_board(service):
    api, _ = service
    token = start(api)
    assert call(api, "windows", "reserve", token=token, board="TQOB")[0] == 200
    assert call(api, "windows", "reserve", token=token, board="TQOB")[0] == 409
    assert call(api, "windows", "reserve", token=token, board="TQCB")[0] == 409
    assert call(api, "cloud", "reserve", token=token, board="TQCB")[0] == 409
    _, status = call(api, "operator", "status")
    assert status["requests"] == {"TQOB": None}


def test_server_window_guard_blocks_new_requests_not_reconciliation(service):
    api, settings = service
    settings["open"] = False
    assert call(api, "windows", "start")[0] == 409
    settings["open"] = True
    token = start(api)
    assert call(api, "windows", "reserve", token=token, board="TQOB")[0] == 200
    settings["open"] = False
    response = call(
        api,
        "windows",
        "complete",
        token=token,
        board="TQOB",
        result="OBSERVED",
        evidence=EVIDENCE,
    )
    assert response[0] == 200
    assert call(api, "windows", "reserve", token=token, board="TQCB")[0] == 409
    assert call(api, "windows", "finish", token=token, evidence=EVIDENCE)[0] == 409


def test_unknown_backend_error_is_redacted(service, monkeypatch):
    api, _ = service

    def fail():
        raise OSError("private path or confidential detail")

    monkeypatch.setattr(api._state, "status", fail)
    response = call(api, "operator", "status")
    assert response == (503, {"error": "COORDINATOR_UNAVAILABLE"})


def test_reject_duplicate_role_credentials(service):
    api, _ = service
    with pytest.raises(ValueError, match="distinct"):
        CollectionService(
            api._state,
            credential_digests=dict.fromkeys(TOKENS, "a" * 64),
            window_guard=lambda now: True,
        )


def test_complete_cycle_and_operator_handoff(service):
    api, settings = service
    token = start(api)
    for board in ("TQOB", "TQCB"):
        assert call(api, "windows", "reserve", token=token, board=board)[0] == 200
        response = call(
            api,
            "windows",
            "complete",
            token=token,
            board=board,
            result="OBSERVED",
            evidence=EVIDENCE,
        )
        assert response[0] == 200
    assert call(api, "windows", "finish", token=token, evidence=EVIDENCE)[0] == 200
    response = call(
        api,
        "operator",
        "handoff",
        old_site="windows",
        new_site="cloud",
        evidence=EVIDENCE,
    )
    assert response[0] == 200
    assert call(api, "cloud", "start")[0] == 409
    settings["now"] += MIN_INTERVAL
    assert call(api, "windows", "start")[0] == 409
    assert call(api, "cloud", "start")[0] == 200
