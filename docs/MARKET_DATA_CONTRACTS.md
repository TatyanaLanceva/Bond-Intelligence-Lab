# Market data contracts — Sprint 03.1A

These three immutable domain models accept **already-normalized** data.
They do not access the network, databases or files, infer data availability,
convert source units, or grant permission to collect data from a provider.
Provider mapping, raw-data retention, diagnostics and deduplication are later tasks.

## Shared conventions

- Financial values are finite `Decimal` instances. `int`, `str`, `float`, `bool`,
  NaN, sNaN and infinities are rejected. `None` is allowed only for optional fields.
- `None` is missing/unknown/not applicable; a reported zero is not missing.
- Calendar fields accept `date`, not `datetime`. Timestamps must be timezone-aware
  (both `tzinfo` and `utcoffset()` must be non-None). UTC is recommended.
- Wrong types raise `TypeError`; invalid values raise `ValueError`.
- Required identifiers must be nonempty strings, without an arbitrary length cap.
  The domain does not trim or normalize identifiers. Adapters normalize inputs.
- ISIN syntax is two uppercase ASCII letters, nine uppercase ASCII alphanumeric
  characters, and one decimal check digit. The Luhn check expands letters in their
  original positions (`A=10`, ..., `Z=35`), then operates on individual digits.
  Passing the checksum is not proof of actual registration of a security.
- Currency codes are nonempty strings or None; mapping to a source's conventions
  is external. Nominal and settlement currencies may be equal or different.
- All three models use frozen dataclasses with slots. Updating a record creates a
  new instance, e.g. via `dataclasses.replace`.

## BondInstrument

File: `src/bond_intelligence/domain/bond_instrument.py`.

| Field | Type | Meaning |
|---|---|---|
| `isin` | str or None | Structurally valid ISIN if known |
| `secid` | str | Source instrument identifier |
| `name` | str or None | Instrument name |
| `as_of_date` | date | Date of applicability of reference parameters |
| `nominal` | Decimal or None | Positive current nominal in nominal currency |
| `nominal_currency` | str or None | Currency of nominal |
| `coupon_rate` | Decimal or None | Annual rate as fraction, e.g. 0.05 for 5% |
| `issue_date` | date or None | Issue date |
| `maturity_date` | date or None | Maturity; strictly later than issue if both known |
| `is_active` | bool or None | Activity status, not a filter on historical records |
| `metadata` | SourceMetadata | Required provenance |

`logical_key`: `(source_id, secid, as_of_date)`. Dated nominal values can change
through amortization. This key is provisional until the storage layer is designed;
no storage or upsert implementation is included.

`is_valid_isin` means an ISIN was supplied and passed validation. `is_zero_coupon`
means the rate on the reference date is known to be zero. It does not establish a
bond's lifetime coupon structure; a missing rate returns False, not a conclusion
that coupons are paid. There is no market price in the instrument reference model.

## DailyMarketSession

File: `src/bond_intelligence/domain/daily_market_session.py`.

| Field | Type | Meaning |
|---|---|---|
| `secid` | str | Source instrument identifier |
| `boardid` | str | Trading board identifier; not trading status |
| `trade_date` | date | Trading date |
| `trading_status` | TradingStatus | TRADED, NO_TRADES or UNKNOWN |
| `price_unit` | PriceUnit | PERCENT_OF_NOMINAL, CURRENCY or UNKNOWN |
| `open_price` | Decimal or None | Opening price in price_unit |
| `high_price` | Decimal or None | Highest price in price_unit |
| `low_price` | Decimal or None | Lowest price in price_unit |
| `close_price` | Decimal or None | Closing price in price_unit |
| `weighted_avg_price` | Decimal or None | Source-defined weighted average in price_unit |
| `volume` | Decimal or None | Nonnegative trade volume in volume_unit |
| `volume_unit` | VolumeUnit or None | SECURITIES, LOTS, NOMINAL_AMOUNT, UNKNOWN, or missing |
| `turnover` | Decimal or None | Nonnegative turnover in settlement currency |
| `settlement_currency` | str or None | Currency of settlement |
| `num_trades` | int or None | Nonnegative count, bool forbidden |
| `nominal` | Decimal or None | Positive nominal applicable to trade_date |
| `accrued_interest` | Decimal or None | Monetary accrued interest supplied by source |
| `metadata` | SourceMetadata | Required provenance |

All enum values must be actual members of the corresponding `StrEnum` class.
Adapters explicitly construct these members from source codes; arbitrary strings
are not accepted as normalized model values. The inherited string representation
of a member is its enum value.

- Prices over 100% of nominal are permitted. Price and accrued interest are finite
  if present. No universal accrued-interest cap relative to nominal is imposed.
- `high_price >= low_price` if both are known. Additional comparisons involving
  open, close or weighted average depend on the source's method and are not assumed.
- `TRADED` cannot coexist with an explicitly reported zero trade count.
- `NO_TRADES` cannot coexist with positive trade count or positive trading volume.
- `UNKNOWN` does not mean no trades. Partial price/volume records are allowed.
- Zero volume, turnover and trade count are preserved, not converted to missing.
- `create_session_no_trades` requires metadata and keeps `num_trades=None` when
  no explicit trade count was supplied. It is only for confirmed absence of trades.
- `logical_key`: `(source_id, secid, boardid, trade_date)`. This is not a storage
  constraint yet. Future storage must manage corrected versions and duplicates.

The contract does not infer a price currency or convert lots, security quantities,
nominal amounts, settlement amounts or NКD currencies. Unknown units are retained;
provider-specific semantics, comparability and conversion rules must be verified
before calculating a report. A trading session is not an intraday quote.

## SourceMetadata

File: `src/bond_intelligence/domain/source_metadata.py`.

| Field | Type | Meaning |
|---|---|---|
| `source_id` | str | Nonempty source identifier |
| `dataset_id` | str | Nonempty dataset identifier |
| `retrieved_at` | datetime | Aware retrieval timestamp |
| `event_at` | datetime or None | Aware market event timestamp if known |
| `data_date` | date or None | Date to which source data refers |
| `schema_version` | str | Required explicit nonempty schema identifier |
| `provenance` | str or None | Origin description if known |
| `delay_seconds` | int or None | Nonnegative stated delay, not bool |

`schema_version` is a required keyword argument. No invented provider version or
empty default is inserted. Historical dates fetched today are valid. The model
neither assumes a source's delay nor computes freshness from download time alone.
No universal ordering constraint on event and retrieval timestamps is imposed here;
clock skew and source timestamp semantics are later diagnostic concerns.
`is_timezone_aware` and `delay_is_known` expose validated timestamp/delay state.
The last successful collection timestamp belongs to collector diagnostics, not a
record. No `quality_rank` or loading-failure state is included in this contract.

## Scope and compatibility

This is the Sprint 03.1A domain contract only. No provider, storage, market report,
trading-calendar, intraday engine, credit filter or automated investment decision is
implemented. The stricter enum, ISIN, schema-version and Decimal rules intentionally
reject some previously accepted invalid input. No financial-core API was changed.
