"""Synthetic tests for the offline ISS extended JSON parser."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from bond_intelligence.infrastructure.market_data.iss_parser import (
    ColumnMismatchError,
    InvalidJsonError,
    InvalidTableError,
    IssCursor,
    MissingColumnsError,
    PaginationError,
    parse_iss_extended_response,
)


def _payload(
    rows,
    cursor=None,
    *,
    metadata=None,
    cursor_metadata=None,
    block="history",
):
    block_value = rows
    if metadata is not None:
        block_value = [{"metadata": metadata}, rows]
    document = [{block: block_value}]
    if cursor is not None:
        cursor_value = [
            {
                name: value
                for name, value in zip(
                    ("INDEX", "TOTAL", "PAGESIZE"), cursor, strict=True
                )
            }
        ]
        if cursor_metadata is not None:
            cursor_value = [{"metadata": cursor_metadata}, cursor_value]
        document.append({f"{block}.cursor": cursor_value})
    return json.dumps(document)


def test_extended_rows_and_cursor_preserve_values():
    raw = (
        '[{"history":[{"SECID":"0001",'
        '"CLOSE":100.1234567890123456789},{"SECID":"0002","CLOSE":null}]},'
        '{"history.cursor":[{"INDEX":0,"TOTAL":2,"PAGESIZE":2}]}]'
    )

    page = parse_iss_extended_response(
        raw.encode("utf-8"),
        required_columns=("SECID", "CLOSE"),
        require_cursor=True,
    )

    assert page.table.columns == ("SECID", "CLOSE")
    assert page.table.rows[0]["SECID"] == "0001"
    assert page.table.rows[0]["CLOSE"] == Decimal("100.1234567890123456789")
    assert page.table.rows[1]["CLOSE"] is None
    assert page.cursor == IssCursor(0, 2, 2)


def test_extended_metadata_wrappers_are_preserved():
    page = parse_iss_extended_response(
        _payload(
            [{"SECID": "0001", "CLOSE": 100}],
            cursor=[0, 1, 1],
            metadata={"CLOSE": {"type": "double"}},
            cursor_metadata={"INDEX": {"type": "int"}},
        ),
        require_cursor=True,
    )

    assert page.table.metadata == {"CLOSE": {"type": "double"}}
    assert page.cursor == IssCursor(0, 1, 1)


def test_extended_charset_info_is_ignored_and_mapper_shape_matches():
    raw = json.dumps(
        [
            {"charsetinfo": [{"name": "utf-8"}]},
            {"history": [{"SECID": "0001", "CLOSE": 99}]},
        ]
    )
    page = parse_iss_extended_response(raw, required_columns=("SECID",))
    assert page.table.rows == ({"SECID": "0001", "CLOSE": Decimal("99")},)
    assert page.cursor is None


def test_extended_cursor_is_optional():
    page = parse_iss_extended_response(_payload([{"SECID": "0001"}]))
    assert page.cursor is None


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        "{}",
        "[1]",
        '[{"history": {}}]',
        '[{"history": []}]',
        '[{"history": [["SECID"]]}]',
        '[{"history": [{"metadata": {}}]}]',
        '[{"history": [{"SECID": "0001"}, ["bad"]]}]',
        '[{"history": [{"SECID": "0001", "VALUE": {}}]}]',
    ],
)
def test_malformed_extended_tables_are_rejected(raw):
    with pytest.raises((InvalidJsonError, InvalidTableError)):
        parse_iss_extended_response(raw)


def test_extended_required_columns_are_checked():
    with pytest.raises(MissingColumnsError):
        parse_iss_extended_response(
            _payload([{"SECID": "0001"}]), required_columns=("TRADEDATE",)
        )


def test_extended_column_drift_is_rejected():
    with pytest.raises(ColumnMismatchError):
        parse_iss_extended_response(
            _payload(
                [
                    {"SECID": "0001", "CLOSE": 100},
                    {"SECID": "0002", "OPEN": 101},
                ]
            )
        )


def test_extended_duplicate_column_is_rejected():
    raw = '[{"history":[{"SECID":"0001","SECID":"0002"}]}]'
    with pytest.raises(InvalidJsonError):
        parse_iss_extended_response(raw)


@pytest.mark.parametrize(
    "raw",
    [
        '[{"history":[{"SECID":"0001"}]},{"history.cursor":{}}]',
        '[{"history":[{"SECID":"0001"}]},{"history.cursor":[{"INDEX":0,"TOTAL":3,"PAGESIZE":2}]}]',
        '[{"history":[{"SECID":"0001"}]},{"history.cursor":[{"INDEX":0,"TOTAL":1,"PAGESIZE":0}]}]',
        '[{"history":[{"SECID":"0001"}]},{"history.cursor":[{"INDEX":0,"TOTAL":1,"PAGESIZE":1},{"INDEX":0,"TOTAL":1,"PAGESIZE":1}]}]',
    ],
)
def test_extended_cursor_errors_are_rejected(raw):
    with pytest.raises(PaginationError):
        parse_iss_extended_response(raw, require_cursor=True)


def test_extended_duplicate_named_block_is_rejected():
    raw = '[{"history":[{"SECID":"0001"}]},{"history":[{"SECID":"0002"}]}]'
    with pytest.raises(InvalidTableError, match="Duplicate ISS extended block"):
        parse_iss_extended_response(raw)


@pytest.mark.parametrize(
    "options",
    [
        {"block": ""},
        {"block": 1},
        {"required_columns": "SECID"},
        {"required_columns": (None,)},
        {"require_cursor": 1},
    ],
)
def test_invalid_extended_parser_options(options):
    with pytest.raises((TypeError, ValueError)):
        parse_iss_extended_response(_payload([{"SECID": "0001"}]), **options)
