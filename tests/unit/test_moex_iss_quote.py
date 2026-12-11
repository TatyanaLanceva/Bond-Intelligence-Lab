"""Synthetic current-quote parsing tests; no network or live data."""

import pytest

from bond_intelligence.infrastructure.market_data.moex_iss_quote import (
    MoexIssCurrentQuoteService,
    MoexIssQuoteError,
    parse_moex_iss_current_quote,
)


def compact_payload() -> bytes:
    return (
        b'{"securities":{"columns":["SECID","BOARDID","FACEVALUE"],'
        b'"data":[["SYNTH","TQBR",1000]]},'
        b'"marketdata":{"columns":["SECID","BOARDID","LAST"],'
        b'"data":[["SYNTH","TQBR",101.25]]},'
        b'"marketdata_yields":{"columns":["SECID","BOARDID","YIELD"],'
        b'"data":[["SYNTH","TQBR",7.5]]}}'
    )


def test_current_quote_preserves_raw_bytes_and_optional_tables():
    payload = compact_payload()

    result = parse_moex_iss_current_quote(payload)

    assert result.raw is payload
    assert result.marketdata_rows == 1
    assert result.marketdata.rows[0]["LAST"] == 101.25
    assert result.securities is not None
    assert result.marketdata_yields is not None


def test_current_quote_service_uses_injected_fetch():
    calls = []
    payload = compact_payload()

    def fetch():
        calls.append(True)
        return payload

    result = MoexIssCurrentQuoteService(fetch).fetch()

    assert calls == [True]
    assert result.raw == payload


def test_current_quote_allows_missing_optional_blocks():
    payload = b'{"marketdata":{"columns":["SECID","BOARDID"],"data":[]}}'

    result = parse_moex_iss_current_quote(payload)

    assert result.marketdata_rows == 0
    assert result.securities is None
    assert result.marketdata_yields is None


def test_current_quote_supports_extended_response():
    payload = (
        b'[{"marketdata":[{"SECID":"SYNTH","BOARDID":"TQBR",'
        b'"LAST":101.25}]},{"securities":[{"SECID":"SYNTH",'
        b'"BOARDID":"TQBR","FACEVALUE":1000}]}]'
    )

    result = parse_moex_iss_current_quote(payload, extended=True)

    assert result.marketdata.rows[0]["LAST"] == 101.25
    assert result.securities is not None


def test_current_quote_rejects_malformed_or_oversized_response():
    with pytest.raises(MoexIssQuoteError, match="Invalid current"):
        parse_moex_iss_current_quote(b'{"securities": {}}')

    oversized = (
        b'{"marketdata":{"columns":["SECID","BOARDID"],"data":['
        b'["SYNTH1","TQBR"],["SYNTH2","TQBR"]]}}'
    )
    with pytest.raises(MoexIssQuoteError, match="row limit"):
        parse_moex_iss_current_quote(oversized, max_rows=1)

    with pytest.raises(ValueError, match="max_rows"):
        parse_moex_iss_current_quote(compact_payload(), max_rows=0)


def test_current_quote_rejects_nonbytes_fetch_result():
    service = MoexIssCurrentQuoteService(lambda: "not bytes")

    with pytest.raises(TypeError, match="payload must be original response bytes"):
        service.fetch()
