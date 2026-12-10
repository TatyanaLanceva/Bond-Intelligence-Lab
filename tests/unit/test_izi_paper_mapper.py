"""Synthetic offline tests for the IZI candidate paper-card mapper."""

from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain import PriceUnit, SourceMetadata
from bond_intelligence.infrastructure.market_data.izi_paper_mapper import (
    IziPaperError,
    IziPaperFieldMap,
    IziPaperJsonError,
    IziPaperMappingContext,
    IziPaperSourceProfile,
    map_izi_paper_response,
)


@pytest.fixture
def context():
    return IziPaperMappingContext(
        metadata=SourceMetadata(
            source_id="synthetic-izi",
            dataset_id="paper-card",
            retrieved_at=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
            schema_version="candidate-v1",
            provenance="synthetic fixture",
        ),
        identifier="SU00000SYNTH",
        price_unit=PriceUnit.CURRENCY,
        accrued_interest_semantics_confirmed=True,
        nominal_semantics_confirmed=True,
        quote_date_semantics_confirmed=True,
    )


def payload(*, with_yield=False):
    value = ',"yield_to_maturity":7.25' if with_yield else ""
    return (
        '{"name":"Synthetic bond","price":101.25,'
        '"accrued_interest":12.5,"nominal":1000,'
        '"currency":"RUB","quote_date":"2026-12-10"' + value + "}"
    ).encode()


def test_profile_builds_documented_endpoint_shape_without_network_access():
    profile = IziPaperSourceProfile()
    assert profile.build_url("SU26252RMFS5") == (
        "https://izi-invest.ru/api?f=json&command=paper&uid=SU26252RMFS5"
    )


@pytest.mark.parametrize(
    "base_url",
    [
        "http://izi-invest.ru/api",
        "https://izi-invest.ru/api?f=json",
        "https://user:password@izi-invest.ru/api",
        "https://izi-invest.ru/api#fragment",
        123,
    ],
)
def test_profile_requires_safe_https_origin(base_url):
    with pytest.raises((TypeError, ValueError)):
        IziPaperSourceProfile(base_url=base_url)


def test_profile_rejects_unusable_identifier():
    profile = IziPaperSourceProfile()
    with pytest.raises(ValueError):
        profile.build_url(" SU26252RMFS5")
    with pytest.raises(ValueError):
        profile.build_url("")
    with pytest.raises(TypeError):
        profile.build_url(123)


def test_maps_exact_decimals_zero_and_metadata_date(context):
    snapshot = map_izi_paper_response(payload(), context=context)

    assert snapshot.identifier == "SU00000SYNTH"
    assert snapshot.name == "Synthetic bond"
    assert snapshot.price == Decimal("101.25")
    assert snapshot.accrued_interest == Decimal("12.5")
    assert snapshot.nominal == Decimal("1000")
    assert snapshot.nominal_currency == "RUB"
    assert snapshot.quote_date == date(2026, 12, 10)
    assert snapshot.metadata.data_date == date(2026, 12, 10)
    assert snapshot.yield_to_maturity is None


def test_yield_to_maturity_requires_explicit_semantic_confirmation(context):
    with pytest.raises(IziPaperError, match="yield-to-maturity semantics"):
        map_izi_paper_response(payload(with_yield=True), context=context)

    mapped = map_izi_paper_response(
        payload(with_yield=True),
        context=replace(context, yield_to_maturity_semantics_confirmed=True),
    )
    assert mapped.yield_to_maturity == Decimal("7.25")


def test_unconfirmed_source_semantics_are_rejected(context):
    with pytest.raises(IziPaperError, match="accrued-interest semantics"):
        map_izi_paper_response(
            payload(),
            context=replace(context, accrued_interest_semantics_confirmed=False),
        )
    with pytest.raises(IziPaperError, match="nominal semantics"):
        map_izi_paper_response(
            payload(), context=replace(context, nominal_semantics_confirmed=False)
        )
    with pytest.raises(IziPaperError, match="quote-date semantics"):
        map_izi_paper_response(
            payload(), context=replace(context, quote_date_semantics_confirmed=False)
        )


def test_alias_conflicts_are_not_silently_resolved(context):
    with pytest.raises(IziPaperError, match="Conflicting candidate values for price"):
        map_izi_paper_response('{"price":100,"PRICE":101}', context=context)


def test_duplicate_keys_malformed_json_and_html_are_rejected(context):
    with pytest.raises(IziPaperJsonError, match="Duplicate JSON key"):
        map_izi_paper_response('{"price":100,"price":101}', context=context)
    with pytest.raises(IziPaperJsonError, match="Malformed JSON"):
        map_izi_paper_response(b"<html>gateway error</html>", context=context)
    with pytest.raises(IziPaperJsonError, match="Non-standard JSON"):
        map_izi_paper_response('{"price":NaN}', context=context)
    with pytest.raises(IziPaperJsonError, match="UTF-8"):
        map_izi_paper_response(b"\xff", context=context)
    huge_integer = '{"price":' + "9" * 5000 + "}"
    with pytest.raises(IziPaperJsonError, match="Invalid JSON integer"):
        map_izi_paper_response(huge_integer, context=context)


def test_unknown_object_is_rejected(context):
    with pytest.raises(IziPaperError, match="no recognized paper fields"):
        map_izi_paper_response('{"status":"ok"}', context=context)


def test_nested_paths_can_be_declared_explicitly(context):
    fields = IziPaperFieldMap(
        name_paths=(("paper", "name"),),
        price_paths=(("paper", "price"),),
        accrued_interest_paths=(("paper", "accrued_interest"),),
        nominal_paths=(("paper", "nominal"),),
        nominal_currency_paths=(("paper", "currency"),),
        yield_to_maturity_paths=(("paper", "ytm"),),
        quote_date_paths=(("paper", "quote_date"),),
    )
    mapped = map_izi_paper_response(
        '{"paper":{"name":"Nested","price":0,"quote_date":"2026-12-10"}}',
        context=replace(
            context,
            field_map=fields,
            accrued_interest_semantics_confirmed=False,
            nominal_semantics_confirmed=False,
        ),
    )
    assert mapped.name == "Nested"
    assert mapped.price == Decimal("0")


def test_metadata_date_conflict_is_rejected(context):
    conflicting = replace(
        context,
        metadata=replace(context.metadata, data_date=date(2026, 12, 9)),
    )
    with pytest.raises(IziPaperError, match="metadata.data_date"):
        map_izi_paper_response(payload(), context=conflicting)


def test_nominal_currency_is_not_accepted_without_nominal_semantics(context):
    with pytest.raises(IziPaperError, match="nominal-currency semantics"):
        map_izi_paper_response(
            '{"price":100,"currency":"RUB"}',
            context=replace(context, nominal_semantics_confirmed=False),
        )


@pytest.mark.parametrize(
    "payload_value",
    [
        '{"price":"101.25"}',
        '{"price":true}',
        '{"price":null,"nominal":0}',
    ],
)
def test_numeric_contract_does_not_coerce_strings_or_booleans(context, payload_value):
    if '"nominal":0' in payload_value:
        with pytest.raises(ValueError, match="nominal must be positive"):
            map_izi_paper_response(payload_value, context=context)
    else:
        with pytest.raises(TypeError, match="price must be a JSON number"):
            map_izi_paper_response(payload_value, context=context)
