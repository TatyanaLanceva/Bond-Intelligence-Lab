# Market data sources — Sprint 03.1B.1

## Status and scope

MOEX ISS (Informational and Statistical Server) is a candidate provider. The
project includes an offline parser and a provider-gated HTTPS adapter. Live
collection is an explicitly confirmed local operation; public tests and CI use
synthetic responses only. Passing tests does not establish current endpoint
compatibility or permission to use a dataset.

## Source registry (initial audit, 2026-12-07)

| Item | Status / evidence |
|---|---|
| Provider | Moscow Exchange, MOEX ISS |
| Documentation | https://iss.moex.com/documentation |
| Developer manual | Version 1.4 (2016), https://www.moex.com/files/4be999zbzp80bx2bgmwayrtyx0 ; pp. 4, 6–7, 10 describe named blocks and offset pagination. Historical documentation is not evidence of current access rights. |
| Usage conditions | https://www.moex.com/a2193 ; publicly accessible information is for familiarization; other usage requires an agreement. |
| Data policy | https://www.moex.com/ru/datapolicy ; review the applicable current agreement and tariffs before enabling any dataset. |
| Candidate dataset | Daily bond market history |
| Candidate route | `/iss/history/engines/stock/markets/bonds/securities.json` |
| Free automated collection / local storage / analysis | NOT CONFIRMED; disabled |
| Cloud transfer / derived-data export / redistribution | NOT CONFIRMED; disabled separately |
| Actual access, delay, schema, rate limits, session codes | NOT VERIFIED for the candidate route |
| Reference clients | [apimoex](https://github.com/WLM1ke/apimoex), [aiomoex](https://github.com/WLM1ke/aiomoex), [moexapi](https://github.com/kventinel/moexapi), [moexalgo](https://github.com/moexalgo/moexalgo), [aiomoexalgo](https://github.com/complicat9d/aiomoexalgo); software licensing is separate from data usage rights. No dependency adopted. See [real API research](REAL_MARKET_API_RESEARCH.md). |

A future collector must record the actual agreement, allowed purposes, allowed
fields, retention, redistribution/cloud permissions and source-specific limits.
No paid subscription, authentication bypass, TLS downgrade or scraping workaround
is authorized by this document. Public fixtures must be synthetic. The candidate
route above is a reference; a manual live request additionally requires a
matching `SourcePermission` and explicit local confirmation.

## IZI Invest paper-card candidate (technical note, 2026-12-10)

| Item | Status / evidence |
|---|---|
| Provider | IZI Invest, candidate paper-card endpoint |
| Candidate route | `https://izi-invest.ru/api?f=json&command=paper&uid=<ISIN-or-ticker>` |
| Evidence | A project participant supplied the URL shape in a technical message; this is not official provider documentation or a grant of data rights. |
| Candidate fields | Current price, accrued interest and nominal were mentioned as possible card fields; yield-to-maturity is **not confirmed**. |
| Automated collection / local storage / analysis | NOT CONFIRMED; disabled |
| History route | A website history link was mentioned, but its schema, terms and stability are unverified; no history adapter exists. |
| Current implementation | Offline URL builder and synthetic JSON mapper only; no network call or real response is stored. See [IZI source note](IZI_PAPER_SOURCE.md). |

The IZI candidate must not be treated as an approved source until the current
provider terms, schema, units, rate limits, retention and intended use are
confirmed. A future adapter must keep credentials and any personal data outside
the repository and must not bypass TLS, permissions or anti-automation controls.

## Compact JSON format

Named top-level blocks contain columns, data and optionally metadata. Example
below is completely synthetic; field names illustrate structure only.

```json
{
  "history": {
    "columns": ["SECID", "CLOSE", "NUMTRADES"],
    "data": [["TEST001", 101.25, 4], ["000002", null, 0]]
  },
  "history.cursor": {
    "columns": ["INDEX", "TOTAL", "PAGESIZE"],
    "data": [[0, 5, 2]]
  }
}
```

The separate `history.cursor` block describes zero-based `INDEX`, available
`TOTAL`, and `PAGESIZE`. The manual describes advancing `start` by page size.
The example has next offset 2. The last page may contain fewer records. Do not
use a date as `start`, a fabricated cursor token or a heuristic `has_next`.
`date` is a candidate daily filter; specific route parameters, including limit,
range filters, and trading-session selection, need current verification.

## Parser contract

`parse_iss_response(payload, *, block="history", required_columns=(), require_cursor=False)`
accepts original JSON text or UTF-8 bytes, not a dict already decoded through
binary float. `IssPage` contains an `IssTable` and optional `IssCursor`. The table
retains column order, scalar values and optional metadata. Record dictionaries
and metadata are mutable containers; frozen wrapper classes are not a deep
immutability guarantee. No global Decimal context is changed. JSON fractional
and exponent numbers become exact finite Decimal; integer tokens remain int;
strings (including leading zeros), booleans and null remain their original types.
The parser does not assume that a string represents a price or a quantity.

Duplicate JSON keys/column names, malformed rows, absent required fields,
non-standard numeric constants, invalid UTF-8 and non-scalar cells fail explicitly.
A present empty table is valid. The cursor is optional unless required by the
caller. A present cursor must have one row and nonnegative integer fields,
excluding bool; the page length must equal min(PAGESIZE, TOTAL - INDEX).
Zero page size is accepted only for a terminal empty page. INDEX > TOTAL is
rejected. These are conservative local integrity checks for full compact pages,
not claims about every possible ISS response. Filtered/partial pages and extended
JSON are unsupported. Missing optional cursor means unknown pagination, never
confirmed EOF. Request-offset matching, changing totals and duplicate pages are
enforced by the collector where applicable. HTTP payload limits and retry policy
are enforced by the provider adapter; provider snapshot consistency and source
rights remain separate concerns.

## Domain mapping — deferred to Sprint 03.1B.2

Candidate source field names for investigation (not a verified schema): SECID,
BOARDID, TRADEDATE, OPEN, HIGH, LOW, CLOSE, WAPRICE, VOLUME, VALUE, NUMTRADES,
FACEVALUE, ACCINT. Verify current definitions, units, currency, session and
missing-value semantics before mapping. Do not fabricate source columns or
infer units from price magnitude. Do not treat a missing trade count as zero;
price presence alone is not proof of trading. Invalid numeric strings, negative
counts and contradictory statuses must be handled explicitly at the typed mapping
stage. Raw text is preserved here, not accepted as a validated financial value.
Use existing domain enums and SourceMetadata, not duplicates. The mapping must
instantiate actual domain dataclasses, with aware retrieval timestamp and explicit
schema version. Unknown values must not be confused with zero. No source-specific
financial mapping, including BondInstrument, has been implemented in this sprint.

## Tests and acceptance

Offline tests exercise actual JSON decoding, exact Decimal, leading zeros,
null/zero, reordered columns, missing/malformed/empty blocks, duplicate keys,
row widths and valid/invalid cursor arithmetic. Public CI makes no network
requests and adds no third-party dependencies. A separate local live probe is
documented in [MOEX ISS adapter](MOEX_ISS_ADAPTER.md).
