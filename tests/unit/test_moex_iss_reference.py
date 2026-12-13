"""Synthetic tests for the bounded MOEX ISS securities reference service."""

import pytest

from bond_intelligence.infrastructure.market_data.moex_iss_reference import (
    MoexIssReference,
    MoexIssReferenceError,
    MoexIssReferenceService,
    parse_moex_iss_reference,
)


def compact_payload() -> bytes:
    return (
        b'{"securities":{"columns":["SECID","SHORTNAME"],'
        b'"data":[["SYNTH1","Synthetic One"],["SYNTH2","Synthetic Two"]]}}'
    )


def test_reference_preserves_bytes_and_secids():
    payload = compact_payload()

    result = parse_moex_iss_reference(payload)

    assert isinstance(result, MoexIssReference)
    assert result.raw is payload
    assert result.row_count == 2
    assert result.secids == ("SYNTH1", "SYNTH2")
    assert result.securities.rows[0]["SHORTNAME"] == "Synthetic One"


def test_reference_service_uses_injected_fetch():
    calls = []

    def fetch():
        calls.append(True)
        return compact_payload()

    result = MoexIssReferenceService(fetch).fetch()

    assert calls == [True]
    assert result.secids == ("SYNTH1", "SYNTH2")


def test_reference_supports_extended_response():
    payload = b'[{"securities":[{"SECID":"SYNTH","SHORTNAME":"Synthetic"}]}]'

    result = parse_moex_iss_reference(payload, extended=True)

    assert result.secids == ("SYNTH",)


def test_reference_allows_empty_compact_table():
    payload = b'{"securities":{"columns":["SECID"],"data":[]}}'

    result = parse_moex_iss_reference(payload)

    assert result.row_count == 0
    assert result.secids == ()


def test_reference_rejects_malformed_or_oversized_response():
    with pytest.raises(MoexIssReferenceError, match="Invalid MOEX"):
        parse_moex_iss_reference(b'{"marketdata": {}}')
    with pytest.raises(MoexIssReferenceError, match="row limit"):
        parse_moex_iss_reference(compact_payload(), max_rows=1)


@pytest.mark.parametrize(
    "payload",
    [
        b'{"securities":{"columns":["SECID"],"data":[[null]]}}',
        b'{"securities":{"columns":["SECID"],"data":[[1]]}}',
        b'{"securities":{"columns":["SECID"],"data":[[""]]}}',
        b'{"securities":{"columns":["SECID"],"data":[[" SYNTH "]]}}',
    ],
)
def test_reference_rejects_invalid_secids(payload):
    with pytest.raises(MoexIssReferenceError, match="SECID"):
        parse_moex_iss_reference(payload)


def test_reference_rejects_nonbytes_fetch_result():
    service = MoexIssReferenceService(lambda: "not bytes")

    with pytest.raises(TypeError, match="payload must be original response bytes"):
        service.fetch()
