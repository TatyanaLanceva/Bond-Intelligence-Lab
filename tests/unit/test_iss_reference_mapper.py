"""Synthetic reference mapping tests without live data or network."""

from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import MIN_ETINY, Decimal, InvalidOperation, localcontext

import pytest

from bond_intelligence.domain.bond_instrument import BondInstrument
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_parser import parse_iss_response
from bond_intelligence.infrastructure.market_data.iss_reference_mapper import (
    ReferenceMappingContext,
    map_bond_instrument,
    map_bond_instruments,
)


@pytest.fixture
def context():
    return ReferenceMappingContext(
        metadata=SourceMetadata(
            source_id="synthetic",
            dataset_id="reference",
            retrieved_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
            schema_version="synthetic-v1",
            provenance="unit test",
        ),
        as_of_date=date(2026, 1, 2),
    )


def test_minimal(context):
    result = map_bond_instrument({"SECID": "0001"}, context=context)
    assert isinstance(result, BondInstrument)
    assert result.secid == "0001"
    assert result.isin is result.name is result.nominal is None
    assert result.coupon_rate is result.is_active is result.nominal_currency is None
    assert result.issue_date is result.maturity_date is None
    assert result.as_of_date == context.as_of_date
    assert result.metadata == replace(context.metadata, data_date=context.as_of_date)
    assert context.metadata.data_date is None


def test_full_and_exact_conversion(context):
    context = replace(
        context,
        coupon_percent_confirmed=True,
        nominal_currency_confirmed=True,
        activity_confirmed=True,
    )
    raw = (
        '{"securities":{"columns":["SECID","SHORTNAME","FACEVALUE","FACEUNIT",'
        '"COUPONPERCENT","ISSUEDATE","MATDATE","IS_ACTIVE"],"data":'
        '[["0001","Test",1000,"RUB",12.123456789012345678901,"2020-01-01",'
        '"2025-12-31",false],["0002","Second",500,"RUB",0,null,null,true]]}}'
    )
    with localcontext() as ctx:
        ctx.prec = 4
        result = map_bond_instruments(
            parse_iss_response(raw, block="securities").table, context=context
        )
        assert ctx.prec == 4
    first, second = result
    assert first.name == "Test" and first.nominal == Decimal(1000)
    assert first.nominal_currency == "RUB"
    assert first.coupon_rate == Decimal("0.12123456789012345678901")
    assert first.issue_date == date(2020, 1, 1)
    assert first.maturity_date == date(2025, 12, 31)
    assert first.is_active is False and second.is_active is True
    assert second.is_zero_coupon and second.nominal == Decimal(500)


@pytest.mark.parametrize("value", [None, 1, True, "", " ", " x "])
def test_bad_secid(context, value):
    with pytest.raises((TypeError, ValueError), match="SECID"):
        map_bond_instrument({"SECID": value}, context=context)


def test_missing_secid(context):
    with pytest.raises(ValueError, match="SECID"):
        map_bond_instrument({}, context=context)


@pytest.mark.parametrize("field", ["FACEVALUE", "COUPONPERCENT"])
@pytest.mark.parametrize("value", [True, 1.2, "1", Decimal("NaN"), Decimal("Inf")])
def test_bad_numbers(context, field, value):
    with pytest.raises((TypeError, ValueError), match=field):
        map_bond_instrument({"SECID": "T", field: value}, context=context)


@pytest.mark.parametrize("value", [0, -1])
def test_invalid_nominal(context, value):
    with pytest.raises(ValueError, match="nominal"):
        map_bond_instrument({"SECID": "T", "FACEVALUE": value}, context=context)


@pytest.mark.parametrize("field", ["ISSUEDATE", "MATDATE"])
@pytest.mark.parametrize(
    "value", [True, 20260101, "20260101", "0000-00-00", "2026-02-30"]
)
def test_bad_date(context, field, value):
    with pytest.raises((ValueError, TypeError), match=field):
        map_bond_instrument({"SECID": "T", field: value}, context=context)


@pytest.mark.parametrize(
    ("field", "value"),
    [("COUPONPERCENT", 0), ("FACEUNIT", "RUB"), ("IS_ACTIVE", False)],
)
def test_require_confirmed_semantics(context, field, value):
    with pytest.raises(ValueError, match=field):
        map_bond_instrument({"SECID": "T", field: value}, context=context)


@pytest.mark.parametrize("value", [0, 1, "true", "N"])
def test_invalid_activity(context, value):
    context = replace(context, activity_confirmed=True)
    with pytest.raises(TypeError, match="IS_ACTIVE"):
        map_bond_instrument({"SECID": "T", "IS_ACTIVE": value}, context=context)


def test_no_inferred_activity(context):
    result = map_bond_instrument(
        {"SECID": "T", "MATDATE": "2020-01-01"}, context=context
    )
    assert result.is_active is None


def test_domain_checks(context):
    with pytest.raises(ValueError, match="ISIN"):
        map_bond_instrument({"SECID": "T", "ISIN": "INVALID"}, context=context)
    with pytest.raises(ValueError, match="maturity_date"):
        map_bond_instrument(
            {"SECID": "T", "ISSUEDATE": "2025-01-01", "MATDATE": "2025-01-01"},
            context=context,
        )


def test_metadata_and_context(context):
    with pytest.raises(ValueError, match="data_date"):
        replace(context, metadata=replace(context.metadata, data_date=date(2025, 1, 1)))
    with pytest.raises(TypeError, match="as_of_date"):
        replace(context, as_of_date=context.metadata.retrieved_at)
    with pytest.raises(TypeError, match="activity_confirmed"):
        replace(context, activity_confirmed=1)


def test_empty_invalid_and_duplicate_pages(context):
    table = parse_iss_response(
        '{"securities":{"columns":["SECID"],"data":[]}}', block="securities"
    ).table
    assert map_bond_instruments(table, context=context) == ()
    with pytest.raises(ValueError, match="securities block"):
        map_bond_instruments(replace(table, name="history"), context=context)
    with pytest.raises(ValueError, match="SECID column"):
        map_bond_instruments(replace(table, columns=("ISIN",)), context=context)
    row = {"SECID": "T"}
    with pytest.raises(ValueError, match="row 1: Duplicate"):
        map_bond_instruments(replace(table, rows=(row, row)), context=context)
    with pytest.raises(TypeError, match="row 1: SECID"):
        map_bond_instruments(
            replace(table, rows=(row, {"SECID": 1})), context=context
        )


def test_dated_versions(context):
    row = {"SECID": "T", "FACEVALUE": 1000}
    first = map_bond_instrument(row, context=context)
    second = map_bond_instrument(
        dict(row, FACEVALUE=500), context=replace(context, as_of_date=date(2026, 1, 3))
    )
    assert first.logical_key != second.logical_key
    assert first.nominal == 1000 and second.nominal == 500


def test_valid_isin_and_checksum(context):
    row = {"SECID": "T", "ISIN": "ZZTEST000004"}
    assert map_bond_instrument(row, context=context).isin == row["ISIN"]
    with pytest.raises(ValueError, match="check digit"):
        map_bond_instrument(dict(row, ISIN="ZZTEST000005"), context=context)


@pytest.mark.parametrize("field", ["ISIN", "SHORTNAME", "FACEUNIT"])
def test_bad_optional_text(context, field):
    with pytest.raises(TypeError, match=field):
        map_bond_instrument({"SECID": "T", field: 12}, context=context)


@pytest.mark.parametrize("trap", [False, True])
def test_extreme_coupon_does_not_mutate_decimal_context(context, trap):
    context = replace(context, coupon_percent_confirmed=True)
    value = Decimal((0, (1,), MIN_ETINY))
    with localcontext() as ctx:
        ctx.traps[InvalidOperation] = trap
        ctx.clear_flags()
        with pytest.raises(ValueError, match="COUPONPERCENT"):
            map_bond_instrument(
                {"SECID": "T", "COUPONPERCENT": value}, context=context
            )
        assert not ctx.flags[InvalidOperation]


@pytest.mark.parametrize("value", [0, -1, Decimal("0.125")])
def test_confirmed_coupon_percent_exact(context, value):
    context = replace(context, coupon_percent_confirmed=True)
    expected = Decimal(value) / Decimal(100)
    result = map_bond_instrument(
        {"SECID": "T", "COUPONPERCENT": value}, context=context
    )
    assert result.coupon_rate == expected
