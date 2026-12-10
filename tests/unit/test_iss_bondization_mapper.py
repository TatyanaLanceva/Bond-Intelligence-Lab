"""Synthetic bondization mapping tests; no provider access or market data."""

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.bond_schedule import BondScheduleEventType
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_bondization_mapper import (
    BondizationMappingContext,
    BondizationTables,
    map_bondization_tables,
    parse_iss_bondization_response,
)
from bond_intelligence.infrastructure.market_data.iss_parser import parse_iss_response


@pytest.fixture
def context():
    return BondizationMappingContext(
        metadata=SourceMetadata(
            source_id="synthetic",
            dataset_id="bondization",
            retrieved_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
            schema_version="synthetic-v1",
            provenance="unit test",
        ),
        amount_currency="RUB",
        amount_semantics_confirmed=True,
        percent_semantics_confirmed=True,
        initial_nominal=Decimal("1000"),
        expected_amortization_total=Decimal("1000"),
    )


def _payload():
    return (
        '{"coupons":{"columns":["SECID","COUPONDATE",'
        '"COUPONVALUE","COUPONPERCENT"],"data":['
        '["BOND1","2026-03-01",50,5],["BOND1","2026-06-01",0,0]]},'
        '"amortizations":{"columns":["SECID","AMORTDATE",'
        '"AMORTVALUE","AMORTPERCENT"],"data":['
        '["BOND1","2026-06-01",400,40],["BOND1","2027-01-01",600,60]]},'
        '"offers":{"columns":["SECID","OFFERDATE","OFFEREDVALUE"],'
        '"data":[["BOND1","0000-00-00",null]]}}'
    )


def test_schedule_maps_pages_and_deduplicates_repeated_page(context):
    tables = parse_iss_bondization_response(_payload())
    result = map_bondization_tables(
        BondizationTables(
            coupons=tables.coupons * 2,
            amortizations=tables.amortizations,
            offers=tables.offers * 2,
        ),
        context=context,
    )
    assert len(result) == 5
    assert [event.event_type for event in result] == [
        BondScheduleEventType.COUPON,
        BondScheduleEventType.AMORTIZATION,
        BondScheduleEventType.COUPON,
        BondScheduleEventType.AMORTIZATION,
        BondScheduleEventType.OFFER,
    ]
    assert result[0].amount == Decimal("50")
    assert result[1].amount == Decimal("400")
    assert result[2].amount == Decimal(0)
    assert result[-1].event_date is None
    assert result[-1].amount is None


def test_default_secid_supports_path_scoped_bondization(context):
    payload = (
        '{"coupons":{"columns":["COUPONDATE","COUPONVALUE"],'
        '"data":[["2026-03-01",50]]}}'
    )
    context = replace(context, default_secid="BOND1", expected_amortization_total=None)
    result = map_bondization_tables(
        parse_iss_bondization_response(payload), context=context
    )
    assert result[0].secid == "BOND1"


def test_missing_blocks_are_empty_and_not_an_error(context):
    tables = parse_iss_bondization_response(
        '{"coupons":{"columns":["SECID"],"data":[]}}'
    )
    assert tables.amortizations == () and tables.offers == ()
    assert (
        map_bondization_tables(
            tables, context=replace(context, expected_amortization_total=None)
        )
        == ()
    )


def test_unknown_offer_date_sentinel_is_allowed_only_for_offer(context):
    payload = (
        '{"coupons":{"columns":["SECID","COUPONDATE"],"data":[["BOND1","0000-00-00"]]}}'
    )
    with pytest.raises(ValueError, match="unknown date sentinel"):
        map_bondization_tables(parse_iss_bondization_response(payload), context=context)


def test_semantics_must_be_confirmed(context):
    tables = parse_iss_bondization_response(_payload())
    with pytest.raises(ValueError, match="amount semantics"):
        map_bondization_tables(
            tables, context=replace(context, amount_semantics_confirmed=False)
        )
    with pytest.raises(ValueError, match="percent semantics"):
        map_bondization_tables(
            tables, context=replace(context, percent_semantics_confirmed=False)
        )


def test_conflicting_duplicate_event_is_rejected(context):
    first = parse_iss_response(
        '{"coupons":{"columns":["SECID","COUPONDATE","COUPONVALUE"],'
        '"data":[["BOND1","2026-03-01",50]]}}',
        block="coupons",
    ).table
    second = parse_iss_response(
        '{"coupons":{"columns":["SECID","COUPONDATE","COUPONVALUE"],'
        '"data":[["BOND1","2026-03-01",60]]}}',
        block="coupons",
    ).table
    with pytest.raises(ValueError, match="Conflicting duplicate"):
        map_bondization_tables(
            BondizationTables(coupons=(first, second)), context=context
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("expected_amortization_total", Decimal("900"), "differs from expected"),
        ("initial_nominal", Decimal("999"), "exceeds initial_nominal"),
    ],
)
def test_amortization_consistency_is_checked(context, field, value, message):
    tables = parse_iss_bondization_response(_payload())
    with pytest.raises(ValueError, match=message):
        map_bondization_tables(tables, context=replace(context, **{field: value}))


def test_unknown_amortization_total_cannot_be_verified(context):
    tables = parse_iss_bondization_response(
        '{"amortizations":{"columns":["SECID","AMORTDATE"],'
        '"data":[["BOND1","2026-06-01"]]}}'
    )
    with pytest.raises(ValueError, match="without amounts"):
        map_bondization_tables(tables, context=context)
