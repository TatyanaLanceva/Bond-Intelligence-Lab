"""Synthetic pagination tests; no live endpoint or third-party transport."""

import json
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal

import pytest

from bond_intelligence.infrastructure.market_data.iss_collector import (
    CollectionError,
    CollectionLimits,
    collect_pages,
)
from bond_intelligence.infrastructure.market_data.iss_parser import (
    IssParseError,
    parse_iss_response,
)


def payload(index, total, size, rows, columns=("SECID", "CLOSE"), block="history"):
    return json.dumps(
        {
            block: {"columns": columns, "data": rows},
            f"{block}.cursor": {
                "columns": ["INDEX", "TOTAL", "PAGESIZE"],
                "data": [[index, total, size]],
            },
        }
    ).encode("utf-8")


def collect(pages, **kwargs):
    calls = []

    def fetch(start):
        calls.append(start)
        return pages[start]

    result = collect_pages(fetch, key_columns=("SECID",), **kwargs)
    return result, calls


def test_complete_pages_preserve_bytes():
    pages = {
        0: payload(0, 5, 2, [["0001", 0], ["0002", None]]),
        2: payload(2, 5, 2, [["0003", 99], ["0004", 101]]),
        4: payload(4, 5, 2, [["0005", 100]]).replace(
            b'100]]', b'100.1234567890123456789]]'
        ),
    }
    result, calls = collect(pages)
    assert calls == [0, 2, 4]
    assert result.payloads == tuple(pages.values())
    assert result.row_count == 5
    assert result.total_bytes == sum(map(len, pages.values()))
    assert result.columns == ("SECID", "CLOSE")
    assert result.key_columns == ("SECID",)
    last = parse_iss_response(result.payloads[-1]).table.rows[0]
    assert last["CLOSE"] == Decimal("100.1234567890123456789")
    with pytest.raises(FrozenInstanceError):
        result.row_count = 0


@pytest.mark.parametrize("size", [0, 10])
def test_empty(size):
    raw = payload(0, 0, size, [])
    result, calls = collect({0: raw})
    assert calls == [0]
    assert result.row_count == 0 and result.payloads == (raw,)


def test_exact_multiple_no_extra_fetch():
    pages = {
        0: payload(0, 2, 1, [["A", 1]]),
        1: payload(1, 2, 1, [["B", 1]]),
    }
    result, calls = collect(pages, limits=CollectionLimits(max_pages=2))
    assert result.row_count == 2 and calls == [0, 1]


def test_composite_keys_and_custom_block():
    raw = payload(
        0,
        2,
        2,
        [["A", "X"], ["A", "Y"]],
        columns=("SECID", "BOARDID"),
        block="securities",
    )
    result = collect_pages(
        lambda _: raw, key_columns=("SECID", "BOARDID"), block="securities"
    )
    assert result.block == "securities" and result.row_count == 2


@pytest.mark.parametrize(
    "keys", [(), ("SECID", "SECID"), ("",), (" A ",), (1,), ["SECID"]]
)
def test_bad_key_contract(keys):
    with pytest.raises(ValueError, match="key_columns"):
        collect_pages(lambda _: pytest.fail("fetch called"), key_columns=keys)


@pytest.mark.parametrize("field", list(CollectionLimits.__dataclass_fields__))
@pytest.mark.parametrize("value", [0, -1, True, 1.5, "1"])
def test_bad_limits(field, value):
    with pytest.raises(ValueError, match=field):
        replace(CollectionLimits(), **{field: value})


@pytest.mark.parametrize("key", [None, True, 1, "", " X "])
def test_bad_row_key(key):
    with pytest.raises(CollectionError, match="Invalid row key"):
        collect({0: payload(0, 1, 1, [[key, 0]])})


def test_duplicate_in_page():
    with pytest.raises(CollectionError, match="Duplicate"):
        collect({0: payload(0, 2, 2, [["A", 0], ["A", 1]])})


@pytest.mark.parametrize(
    ("second", "message"),
    [
        (payload(0, 2, 1, [["B", 0]]), "Unexpected cursor"),
        (payload(1, 3, 1, [["B", 0]]), "drift"),
        (payload(1, 2, 2, [["B", 0]]), "drift"),
        (payload(1, 2, 1, [[0, "B"]], ("CLOSE", "SECID")), "drift"),
        (payload(1, 2, 1, [["A", 99]]), "Duplicate"),
        (payload(1, 2, 1, []), "Invalid page"),
        (b"{}", "Invalid page"),
        (b'{"history":{"columns":["SECID"],"data":[["B"]]}}', "Invalid page"),
    ],
)
def test_incomplete_collection_fails(second, message):
    with pytest.raises(CollectionError, match=message):
        collect({0: payload(0, 2, 1, [["A", 0]]), 1: second})


def test_parser_cause_retained():
    with pytest.raises(CollectionError, match="offset 0") as error:
        collect({0: b"{"})
    assert isinstance(error.value.__cause__, IssParseError)


def test_transport_failure_retains_cause_and_stops():
    calls = []

    def fetch(start):
        calls.append(start)
        if start == 0:
            return payload(0, 3, 1, [["A", 0]])
        raise OSError("synthetic failure")

    with pytest.raises(CollectionError, match="offset 1") as error:
        collect_pages(fetch, key_columns=("SECID",))
    assert calls == [0, 1]
    assert isinstance(error.value.__cause__, OSError)


def test_non_bytes_rejected():
    with pytest.raises(CollectionError, match="raw bytes"):
        collect({0: "{}"})


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        (CollectionLimits(max_rows=1), "row limit"),
        (CollectionLimits(max_pages=1), "page count"),
        (CollectionLimits(max_page_bytes=1), "Page byte"),
    ],
)
def test_early_bounds(limits, message):
    calls = []

    def fetch(start):
        calls.append(start)
        return payload(0, 2, 1, [["A", 0]])

    with pytest.raises(CollectionError, match=message):
        collect_pages(fetch, key_columns=("SECID",), limits=limits)
    assert calls == [0]


def test_total_bytes_boundary():
    pages = {
        0: payload(0, 2, 1, [["A", 0]]),
        1: payload(1, 2, 1, [["B", 0]]),
    }
    total = sum(map(len, pages.values()))
    result, _ = collect(pages, limits=CollectionLimits(max_total_bytes=total))
    assert result.total_bytes == total
    with pytest.raises(CollectionError, match="Total byte limit"):
        collect(pages, limits=CollectionLimits(max_total_bytes=total - 1))


def test_missing_key_on_empty_page():
    raw = payload(0, 0, 0, [], ("CLOSE",))
    with pytest.raises(CollectionError, match="Invalid page"):
        collect({0: raw})
