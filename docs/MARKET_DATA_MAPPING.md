# Daily market mapping — Sprint 03.1B.2

Mapping of compact history rows into existing DailyMarketSession and
SourceMetadata models. Public fixtures remain synthetic. The field names below
are candidate names, not verification of an actual MOEX dataset. This mapper
does not open a network connection, persist data or grant source permission;
the provider-gated live adapter is a separate layer.

## Contract

MappingContext supplies SourceMetadata (including explicit retrieval timestamp
and schema version), price unit, volume unit and settlement currency. Units and
currency apply to the whole table; use a homogeneous table or map individual
rows with their own contexts. Defaults are UNKNOWN price unit and absent volume
unit/currency. The mapping does not interpret undocumented unit columns.

SECID and BOARDID must be nonblank strings without surrounding whitespace;
TRADEDATE must be a valid YYYY-MM-DD date. Leading zeros are preserved.
OPEN, HIGH, LOW, CLOSE, WAPRICE, VOLUME, VALUE, FACEVALUE and ACCINT are
optional JSON numbers. Decimal values are preserved, integers converted exactly;
float, bool, numeric strings and nonfinite values are rejected. Missing and
explicit null both become None in the domain; zero remains zero. Preserve the
raw input separately if the distinction between absent and null is required.
The mapper does not add rounding, unit conversion or new domain invariants.

NUMTRADES is a nonnegative JSON integer or null. By default trading status is
UNKNOWN even when a count exists. Only when the caller explicitly confirms
trade-count semantics does zero mean NO_TRADES and positive mean TRADED.
NO_TRADES with positive VOLUME or VALUE is rejected. Price alone is not evidence
of trades. The domain validates nominal, volume, turnover and high/low bounds.
No assumptions about zero-price conventions or accrued-interest currencies are
made. Confirm these semantics before use with real data.

The record date becomes metadata.data_date; a conflicting supplied data_date
fails. All other metadata is preserved. Context is immutable and is not changed.

## Entry points

map_daily_market_session(row, context=...) maps a single parsed row.
map_daily_market_sessions(table, context=...) accepts a history IssTable from
the existing parser and returns a tuple, including an empty tuple for an empty
valid page. Required columns are checked even when the page is empty. Duplicate
logical keys within the page are rejected. Errors identify the zero-based row
index and preserve TypeError/ValueError. A failing row aborts the entire result.
Cross-page duplicate detection, session selection, source permissions, and
persistent ingestion are deferred. BondInstrument mapping is also deferred.

Tests use synthetic rows and an end-to-end raw JSON example. No new dependencies
or changes to the accepted parser and domain models are required.
