"""Offline ISS tests: synthetic compact JSON, no market records or network."""

from __future__ import annotations

import json
from decimal import Decimal, localcontext

import pytest

from bond_intelligence.infrastructure.market_data.iss_parser import (
    ColumnMismatchError,
    DuplicateColumnError,
    InvalidJsonError,
    InvalidTableError,
    IssCursor,
    MissingColumnsError,
    PaginationError,
    parse_iss_response,
)


def _payload(rows, cursor=None, *, columns=None, block="history"):
    doc = {block: {"columns": columns or ["SECID", "CLOSE"], "data": rows}}
    if cursor is not None:
        doc[f"{block}.cursor"] = {
            "columns": ["INDEX", "TOTAL", "PAGESIZE"],
            "data": [cursor],
        }
    return json.dumps(doc)


def test_named_block_and_exact_raw_numbers():
    raw = (
        '{"history":{"metadata":{"CLOSE":{"type":"double"}},'
        '"columns":["SECID","CLOSE","NUMTRADES","TEXT","MISSING","FLAG"],'
        '"data":[["000123",100.12345678901234567890123456789,0,"001.20",null,false]]}}'
    )
    with localcontext() as ctx:
        ctx.prec = 6
        page = parse_iss_response(raw, required_columns=("SECID", "CLOSE"))
    row = page.table.rows[0]
    assert row["SECID"] == "000123"
    assert row["CLOSE"] == Decimal("100.12345678901234567890123456789")
    assert isinstance(row["CLOSE"], Decimal)
    assert row["NUMTRADES"] == 0 and type(row["NUMTRADES"]) is int
    assert row["TEXT"] == "001.20"
    assert row["MISSING"] is None
    assert row["FLAG"] is False
    assert page.table.metadata == {"CLOSE": {"type": "double"}}
    assert page.cursor is None


def test_reordered_columns_and_unrelated_block():
    raw = (
        '{"unrelated":{"columns":["NAME"],"data":[["X"]]},'
        '"history":{"columns":["CLOSE","SECID"],"data":[[99.1,"TEST001"]]}}'
    )
    result = parse_iss_response(raw)
    assert result.table.columns == ("CLOSE", "SECID")
    assert result.table.rows == ({"SECID": "TEST001", "CLOSE": Decimal("99.1")},)


def test_utf8_bytes_and_alternate_block():
    raw = _payload([["ТЕСТ", None]], block="securities").encode("utf-8")
    result = parse_iss_response(raw, block="securities")
    assert result.table.rows[0]["SECID"] == "ТЕСТ"
    assert result.table.name == "securities"


def test_no_coercion_of_numeric_text_or_invalid_financial_text():
    raw = _payload([["0001", "bad"], ["0002", "NaN"], ["0003", "100.50"]])
    assert [r["CLOSE"] for r in parse_iss_response(raw).table.rows] == [
        "bad",
        "NaN",
        "100.50",
    ]


def test_null_distinct_from_zero_and_decimal_zero():
    raw = '{"history":{"columns":["A","B","C"],"data":[[null,0,0.00]]}}'
    row = parse_iss_response(raw).table.rows[0]
    assert row["A"] is None
    assert type(row["B"]) is int and row["B"] == 0
    assert type(row["C"]) is Decimal and row["C"].as_tuple().exponent == -2


@pytest.mark.parametrize("raw", [None, {}, [], 1, 1.2, bytearray(b"{}")])
def test_reject_predecoded_or_wrong_input(raw):
    with pytest.raises(TypeError):
        parse_iss_response(raw)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{broken",
        "[]",
        "null",
        "1",
        '"text"',
        b"\xff",
        '{"history":{},"history":{}}',
        '{"history":{"columns":["A"],"data":[],"data":[]}}',
        '{"history":{"columns":["A"],"data":[[NaN]]}}',
        '{"history":{"columns":["A"],"data":[[Infinity]]}}',
        '{"history":{"columns":["A"],"data":[[-Infinity]]}}',
    ],
)
def test_invalid_json(raw):
    with pytest.raises(InvalidJsonError):
        parse_iss_response(raw)


@pytest.mark.parametrize(
    "raw",
    [
        "{}",
        '{"columns":["A"],"data":[]}',
        '{"history":null}',
        '{"history":[]}',
        '{"history":{"data":[]}}',
        '{"history":{"columns":[],"data":[]}}',
        '{"history":{"columns":"A","data":[]}}',
        '{"history":{"columns":{"A":1},"data":[]}}',
        '{"history":{"columns":[1],"data":[]}}',
        '{"history":{"columns":[" "],"data":[]}}',
        '{"history":{"columns":["A"]}}',
        '{"history":{"columns":["A"],"data":null}}',
        '{"history":{"columns":["A"],"data":{}}}',
        '{"history":{"columns":["A"],"data":["A"]}}',
        '{"history":{"columns":["A"],"data":[[{}]]}}',
        '{"history":{"columns":["A"],"data":[[[]]]}}',
        '{"history":{"columns":["A"],"data":[],"metadata":null}}',
        '{"history":{"columns":["A"],"data":[],"metadata":[]}}',
    ],
)
def test_invalid_table(raw):
    with pytest.raises(InvalidTableError):
        parse_iss_response(raw)


def test_empty_table_valid_without_cursor():
    result = parse_iss_response(_payload([]), required_columns=("SECID",))
    assert result.table.rows == ()
    assert result.cursor is None


def test_missing_required_column_even_on_empty_table():
    with pytest.raises(MissingColumnsError):
        parse_iss_response(_payload([]), required_columns=("TRADEDATE",))


def test_duplicate_column_even_on_empty_table():
    with pytest.raises(DuplicateColumnError):
        parse_iss_response(_payload([], columns=["SECID", "SECID"]))


@pytest.mark.parametrize("rows", [[["TEST"]], [["TEST", 1, 2]], [[], []]])
def test_row_width(rows):
    with pytest.raises(ColumnMismatchError):
        parse_iss_response(_payload(rows))


@pytest.mark.parametrize(
    ("cursor", "count", "next_start"),
    [
        ([0, 5, 2], 2, 2),
        ([2, 5, 2], 2, 4),
        ([4, 5, 2], 1, None),
        ([0, 2, 2], 2, None),
        ([0, 0, 100], 0, None),
        ([0, 0, 0], 0, None),
        ([5, 5, 2], 0, None),
    ],
)
def test_valid_cursor(cursor, count, next_start):
    page = parse_iss_response(
        _payload([[f"TEST{i}", i] for i in range(count)], cursor),
        require_cursor=True,
    )
    assert page.cursor == IssCursor(*cursor)
    assert page.cursor.next_start == next_start


def test_cursor_column_reordering():
    raw = (
        '{"history":{"columns":["A"],"data":[[1]]},'
        '"history.cursor":{"columns":["TOTAL","PAGESIZE","INDEX"],'
        '"data":[[3,1,0]]}}'
    )
    assert parse_iss_response(raw).cursor == IssCursor(0, 3, 1)


@pytest.mark.parametrize(
    "cursor",
    [
        [-1, 1, 1],
        [0, -1, 1],
        [0, 1, -1],
        [2, 1, 1],
        [0, 1, 0],
        [False, 1, 1],
        [0, True, 1],
        [0, 1, True],
        [0.0, 1, 1],
        [0, "1", 1],
        [0, 1, None],
        [0, 5, 2],
        [0, 0, 1],
    ],
)
def test_invalid_or_inconsistent_cursor(cursor):
    with pytest.raises(PaginationError):
        parse_iss_response(_payload([["TEST", 1]], cursor))


@pytest.mark.parametrize(
    "cursor_block",
    [
        None,
        [],
        {},
        {"columns": ["INDEX", "TOTAL"], "data": [[0, 1]]},
        {"columns": ["INDEX", "TOTAL", "PAGESIZE"], "data": []},
        {"columns": ["INDEX", "TOTAL", "PAGESIZE"], "data": [[0, 0, 1]] * 2},
        {"columns": ["INDEX", "TOTAL", "PAGESIZE"], "data": [[0, 0]]},
    ],
)
def test_malformed_cursor_block(cursor_block):
    document = json.loads(_payload([]))
    document["history.cursor"] = cursor_block
    with pytest.raises(PaginationError):
        parse_iss_response(json.dumps(document))


def test_missing_cursor_is_not_end_of_data():
    raw = _payload([["TEST", 1]])
    assert parse_iss_response(raw).cursor is None
    with pytest.raises(PaginationError):
        parse_iss_response(raw, require_cursor=True)


def test_empty_nonterminal_page_rejected():
    with pytest.raises(PaginationError):
        parse_iss_response(_payload([], [0, 10, 2]))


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
def test_invalid_parser_options(options):
    with pytest.raises((TypeError, ValueError)):
        parse_iss_response(_payload([]), **options)
