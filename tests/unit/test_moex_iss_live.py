"""Tests for the explicit live-mode gate; no network call is made."""

import json
from hashlib import sha256
from pathlib import Path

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


def test_reference_archive_requires_opt_in_and_preserves_bytes(
    monkeypatch, tmp_path, capsys
):
    data = b' {"securities":{"columns":["SECID","BOARDID"],"data":[["DEMO","TQOB"]]}}\n'
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MOEX_ISS_LIVE_CONFIRM", "I_UNDERSTAND_MOEX_LIVE_REQUESTS")

    class SyntheticTransport:
        def __init__(self, endpoint, *, permission, policy):
            assert permission.endpoint == endpoint

        def fetch_current(self):
            return data

    monkeypatch.setattr(moex_iss_live, "MoexIssTransport", SyntheticTransport)
    args = [
        "--mode",
        "reference",
        "--market",
        "bonds",
        "--board",
        "TQOB",
        "--permission-evidence",
        "synthetic",
    ]
    with pytest.raises(SystemExit):
        main([*args, "--save-reference"])
    assert not list(tmp_path.iterdir())
    main([*args, "--confirm-live"])
    assert not list(tmp_path.iterdir())
    capsys.readouterr()
    for _ in range(2):
        assert main([*args, "--confirm-live", "--save-reference"]) == 0
        out = json.loads(capsys.readouterr().out)
        path = Path(out["reference_path"])
        assert (
            path == Path("data/bronze") / f"reference-{sha256(data).hexdigest()}.json"
        )
        assert path.read_bytes() == data
        assert out["retrieved_at"].endswith("+00:00")
    path.write_bytes(b"untouched")
    with pytest.raises(SystemExit):
        main([*args, "--confirm-live", "--save-reference"])
    assert path.read_bytes() == b"untouched"
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("market,mode", [("shares", "reference"), ("bonds", "current")])
def test_save_reference_only_accepts_bond_reference(monkeypatch, market, mode):
    monkeypatch.setenv("MOEX_ISS_LIVE_CONFIRM", "I_UNDERSTAND_MOEX_LIVE_REQUESTS")

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected attempt to prepare network transport")

    monkeypatch.setattr(moex_iss_live, "MoexIssTransport", forbidden)
    with pytest.raises(SystemExit):
        main(
            [
                "--mode",
                mode,
                "--market",
                market,
                "--board",
                "TQOB",
                "--confirm-live",
                "--permission-evidence",
                "synthetic",
                "--save-reference",
            ]
        )
