"""Tests for the explicit live-mode gate; no network call is made."""

import pytest

from bond_intelligence.interfaces.moex_iss_live import main


def test_live_probe_requires_explicit_flag(monkeypatch):
    monkeypatch.setenv("MOEX_ISS_LIVE_CONFIRM", "I_UNDERSTAND_MOEX_LIVE_REQUESTS")
    with pytest.raises(SystemExit) as error:
        main(
            [
                "--security",
                "SYNTH",
                "--market",
                "shares",
                "--board",
                "TQBR",
                "--from-date",
                "2026-01-01",
                "--till-date",
                "2026-01-02",
            ]
        )
    assert error.value.code == 2


def test_live_probe_requires_environment_confirmation(monkeypatch):
    monkeypatch.delenv("MOEX_ISS_LIVE_CONFIRM", raising=False)
    with pytest.raises(SystemExit) as error:
        main(
            [
                "--security",
                "SYNTH",
                "--market",
                "shares",
                "--board",
                "TQBR",
                "--from-date",
                "2026-01-01",
                "--till-date",
                "2026-01-02",
                "--confirm-live",
            ]
        )
    assert error.value.code == 2
