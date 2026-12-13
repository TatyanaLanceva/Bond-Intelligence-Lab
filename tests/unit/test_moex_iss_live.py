"""Tests for the explicit live-mode gate; no network call is made."""

import json

import pytest

from bond_intelligence.interfaces import moex_iss_live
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


def test_current_probe_uses_injected_synthetic_transport(monkeypatch, capsys):
    monkeypatch.setenv("MOEX_ISS_LIVE_CONFIRM", "I_UNDERSTAND_MOEX_LIVE_REQUESTS")

    class SyntheticTransport:
        def __init__(self, endpoint, *, permission, policy):
            assert endpoint.endswith("securities/SYNTH.json?iss.meta=off")
            assert permission.endpoint == endpoint
            assert policy.max_page_bytes > 0

        def fetch_current(self):
            return (
                b'{"marketdata":{"columns":["SECID","BOARDID","LAST"],'
                b'"data":[["SYNTH","TQBR",101.25]]}}'
            )

    monkeypatch.setattr(moex_iss_live, "MoexIssTransport", SyntheticTransport)
    assert (
        main(
            [
                "--security",
                "SYNTH",
                "--market",
                "shares",
                "--board",
                "TQBR",
                "--mode",
                "current",
                "--confirm-live",
                "--permission-evidence",
                "synthetic test evidence",
            ]
        )
        == 0
    )

    summary = json.loads(capsys.readouterr().out)
    assert summary["mode"] == "current"
    assert summary["marketdata_rows"] == 1


def test_reference_probe_uses_bounded_injected_synthetic_transport(monkeypatch, capsys):
    monkeypatch.setenv("MOEX_ISS_LIVE_CONFIRM", "I_UNDERSTAND_MOEX_LIVE_REQUESTS")

    class SyntheticTransport:
        def __init__(self, endpoint, *, permission, policy):
            assert endpoint.endswith(
                "securities.json?iss.meta=off&iss.only=securities&limit=2"
            )
            assert permission.endpoint == endpoint
            assert policy.max_page_bytes > 0

        def fetch_current(self):
            return (
                b'{"securities":{"columns":["SECID","SHORTNAME"],'
                b'"data":[["SYNTH1","One"],["SYNTH2","Two"]]}}'
            )

    monkeypatch.setattr(moex_iss_live, "MoexIssTransport", SyntheticTransport)
    assert (
        main(
            [
                "--market",
                "bonds",
                "--board",
                "TQOB",
                "--mode",
                "reference",
                "--reference-limit",
                "2",
                "--confirm-live",
                "--permission-evidence",
                "synthetic test evidence",
            ]
        )
        == 0
    )

    summary = json.loads(capsys.readouterr().out)
    assert summary["mode"] == "reference"
    assert summary["securities_rows"] == 2
    assert summary["sample_secids"] == ["SYNTH1", "SYNTH2"]


@pytest.mark.parametrize(
    "arguments",
    [
        [
            "--market",
            "bonds",
            "--board",
            "TQOB",
            "--mode",
            "reference",
            "--security",
            "SYNTH",
        ],
        ["--market", "bonds", "--board", "TQOB", "--mode", "current"],
    ],
)
def test_live_probe_validates_mode_security_requirements(monkeypatch, arguments):
    monkeypatch.setenv("MOEX_ISS_LIVE_CONFIRM", "I_UNDERSTAND_MOEX_LIVE_REQUESTS")
    with pytest.raises(SystemExit) as error:
        main([*arguments, "--confirm-live", "--permission-evidence", "synthetic"])
    assert error.value.code == 2
