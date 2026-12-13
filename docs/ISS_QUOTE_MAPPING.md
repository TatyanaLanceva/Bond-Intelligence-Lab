# Board-aware ISS quote mapping — Sprint 03.1B.4 offline slice

This slice adds a provider-neutral, offline mapper for a synthetic ISS response
containing `securities`, `marketdata` and optional `marketdata_yields` blocks.
It does not call a provider, grant network permission or claim that candidate
MOEX columns have been verified.

## Entry points

- `IssSourceProfile` describes a candidate endpoint, schema and expected blocks.
  The profile is documentation/configuration only; it cannot enable the HTTP
  transport.
- `parse_iss_quote_response()` parses compact or extended ISS JSON through the
  existing strict parser and returns validated `IssQuoteTables`.
- `map_iss_quote_tables()` produces immutable `BondQuoteSnapshot` records from
  the already-parsed blocks.

## Alignment contract

`marketdata` is authoritative for `(SECID, BOARDID)`. A corresponding
`securities` or `marketdata_yields` row is selected by the exact pair when
`BOARDID` is present. A related block may omit `BOARDID` only when it has one
unambiguous row for the `SECID`; multiple candidates fail explicitly rather
than selecting the first board.

Duplicate market keys fail before a partial result is returned. A market row
without a matching reference row remains mappable with missing optional fields;
the mapper does not fabricate nominal, price or yield values.

## Candidate field rules

- selected price priority is `LAST`, `MARKETPRICE`, `PREVPRICE`, then
  `PREVWAPRICE` (the last two use `QuotePriceSource.PREVPRICE`);
- bid/offer use `BID` and `OFFER`/`ASK` when present;
- yield candidates are `YIELD`, `YIELDCLOSE`, `YIELDATWAPRICE` and
  `EFFECTIVEYIELD`;
- duration uses `DURATION`;
- volume uses `VOLTODAY`/`VOLUME`, turnover uses `VALTODAY`/`VALUE`;
- accrued interest uses `ACCINT`/`ACCRUEDINT`;
- nominal is read from `securities.FACEVALUE`;
- `NUMTRADES`, zero values and missing values are retained distinctly.

Yield, duration and accrued-interest values require explicit confirmation in
`QuoteMappingContext`. The mapper performs no percentage/fraction conversion,
currency conversion, rounding or zero-to-missing fallback. All JSON numbers are
decoded as finite `Decimal` values by the existing parser.

## Scope and limitations

The model is a quote snapshot, not a `DailyMarketSession`, order instruction or
investment recommendation. Cross-page collection remains the responsibility
of `collect_pages`; the quote adapter currently maps one already-parsed
board-wide response. Snapshot persistence and cross-snapshot correction policy
remain future work. Synthetic tests cover board alignment, price priority,
ambiguous rows, duplicates, optional yields, semantic confirmations and the
explicit no-price state.
