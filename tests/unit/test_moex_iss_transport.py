"""Synthetic tests for the provider-specific MOEX ISS adapter."""

import pytest

from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceError,
    MoexIssSourceProfile,
    MoexIssTransport,
)


def test_profile_builds_current_and_history_endpoints():
    profile = MoexIssSourceProfile(market="shares", board="TQBR")

    assert profile.current_endpoint("SBER") == (
        "https://iss.moex.com/iss/engines/stock/markets/shares/"
        "boards/TQBR/securities/SBER.json?iss.meta=off"
    )
    assert profile.history_endpoint(
        "SBER", from_date="2026-01-01", till_date="2026-01-31"
    ) == (
        "https://iss.moex.com/iss/history/engines/stock/markets/shares/"
        "boards/TQBR/securities/SBER.json?iss.meta=off&from=2026-01-01&"
        "till=2026-01-31"
    )


def test_profile_can_build_market_wide_endpoint_without_board():
    profile = MoexIssSourceProfile(market="bonds")
    assert profile.current_endpoint() == (
        "https://iss.moex.com/iss/engines/stock/markets/bonds/securities.json?"
        "iss.meta=off"
    )


def test_profile_builds_bounded_reference_endpoint():
    profile = MoexIssSourceProfile(market="bonds", board="TQOB")
    assert profile.reference_endpoint(limit=25) == (
        "https://iss.moex.com/iss/engines/stock/markets/bonds/boards/TQOB/"
        "securities.json?iss.meta=off&iss.only=securities&limit=25"
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"base_url": "http://iss.moex.com/iss"},
        {"base_url": "https://example.invalid/iss"},
        {"base_url": "https://iss.moex.com:8443/iss"},
        {"engine": ".."},
        {"market": "."},
        {"board": ".."},
        {"base_url": "https://iss.moex.com/iss?start=0"},
        {"engine": "stock/other"},
        {"market": "shares?x"},
        {"board": "TQ BR"},
        {"meta": "maybe"},
    ],
)
def test_profile_rejects_unsafe_or_noncanonical_values(kwargs):
    with pytest.raises((MoexIssSourceError, TypeError, ValueError)):
        MoexIssSourceProfile(**kwargs)


@pytest.mark.parametrize(
    "method,args",
    [
        ("current_endpoint", ("SBER/OTHER",)),
        ("current_endpoint", ("..",)),
        ("current_endpoint", (".",)),
        ("history_endpoint", ("SBER",)),
    ],
)
def test_profile_rejects_invalid_security_or_dates(method, args):
    profile = MoexIssSourceProfile(market="shares", board="TQBR")
    if method == "current_endpoint":
        with pytest.raises(ValueError):
            getattr(profile, method)(*args)
    else:
        with pytest.raises(ValueError):
            profile.history_endpoint("SBER", from_date="01-01-2026")


@pytest.mark.parametrize("limit", [0, -1, 1.0, True, 1001])
def test_profile_rejects_unbounded_reference_limit(limit):
    profile = MoexIssSourceProfile(market="bonds", board="TQOB")
    with pytest.raises(ValueError):
        profile.reference_endpoint(limit=limit)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://iss.moex.com/iss/engines/stock/markets/shares/securities.json",
        "https://example.invalid/iss/engines/stock/markets/shares/securities.json",
        "https://iss.moex.com/data/engines/stock/markets/shares/securities.json",
        "https://iss.moex.com:8443/iss/securities.json",
        "https://iss.moex.com/iss/../data/securities.json",
        "https://iss.moex.com/iss/./securities.json",
        "https://iss.moex.com/iss/%2e%2e/data/securities.json",
        "https://iss.moex.com/iss//securities.json",
        "https://user:password@iss.moex.com/iss/engines/stock/markets/shares/securities.json",
    ],
)
def test_transport_restricts_provider_endpoint(endpoint):
    with pytest.raises((MoexIssSourceError, ValueError)):
        MoexIssTransport(endpoint)


def test_transport_accepts_standard_https_port_and_dotted_security():
    profile = MoexIssSourceProfile(base_url="https://iss.moex.com:443/iss")
    endpoint = profile.current_endpoint("SYNTH.1")
    assert MoexIssTransport(endpoint).endpoint == endpoint
