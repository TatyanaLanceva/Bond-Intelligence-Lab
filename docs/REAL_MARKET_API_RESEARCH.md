# Research: real market-data API options

**Research date:** 2026-12-10

## Scope and evidence

This note compares public documentation and source code of existing clients. No
market-data endpoint was called while preparing this document. Public tests and
CI remain synthetic; an explicitly confirmed local live probe is available for
MOEX ISS, subject to current source permissions, schema, retention and
redistribution terms.

The official references recorded in the source registry remain the authority:

- [MOEX ISS reference](https://iss.moex.com/iss/reference/);
- [MOEX developer manual](https://fs.moex.com/files/6523);
- [MOEX usage conditions](https://www.moex.com/a2193);
- [MOEX data policy](https://www.moex.com/ru/datapolicy).
- Candidate IZI paper-card profile: [source note](IZI_PAPER_SOURCE.md). The
  supplied URL shape is technical evidence only, not provider documentation or
  permission to collect data.

The software license of a client library is separate from the rights to use,
store or redistribute exchange data.

## Existing solutions

| Solution | What it provides | Important limitations for this project |
|---|---|---|
| [apimoex](https://github.com/WLM1ke/apimoex) | Synchronous generic ISS client, query helpers and cursor-based pagination. Repository metadata declares version 1.6.0, `requests` and Python >=3.15, Unlicense. | Our baseline is Python 3.11. The client parses directly into Python objects, does not preserve original response bytes and does not enforce our permission, body-size or retry contract. Its tests include live ISS requests. |
| [aiomoex](https://github.com/WLM1ke/aiomoex) | Async ISS client with the same generic query and pagination approach. Repository metadata declares version 2.2.0, `aiohttp` and Python >=3.13, Unlicense. | It is not compatible with Python 3.11 without changing the project baseline. It does not provide our source-attestation gate, raw-byte Bronze boundary or read-time byte limit. Its tests include live ISS requests. |
| [moexapi](https://github.com/kventinel/moexapi) | Broader domain-oriented implementation: ticker discovery, history, board merging, ticker changes, splits, bondization, coupons, amortization, offers and accrued interest. MIT, Python >=3.6. | Uses `requests`, `numpy` and `beautifulsoup4`, converts market values to `float`, and makes direct live requests. It is useful as a semantic reference, not as a drop-in dependency for our standard-library/Decimal boundary. Its README explicitly notes live API tests. |
| [moexalgo](https://github.com/moexalgo/moexalgo) | MOEX ALGOPACK client for candles, order book, real-time data and derived metrics. Apache-2.0, Python >=3.12, `httpx`/`orjson`, optional pandas. Supports APIKEY/token access and custom MOEX TLS roots. | This is an official commercial data product, not a free ISS substitute. Full access requires subscription/APIKEY. It follows redirects by default and exposes a `verify=False` downgrade option; neither is acceptable as our default transport policy. |
| [aiomoexalgo](https://github.com/complicat9d/aiomoexalgo) | Sync/async clients, WebSocket support, bearer-token routing, Pydantic response validation and typed ISS/ALGOPACK models. MIT, Python >=3.12. | Requires third-party dependencies and a token for protected data. Its documentation itself records MOEX quirks: HTML error pages can arrive with HTTP 200 and token validity cannot be established from status codes alone. It still does not replace our permission evidence, raw-byte capture or Bronze storage. |
| [Fiss](https://github.com/Kataane/Fiss) | .NET client with strict typed requests, cursor iteration and a Passport client that refreshes authentication. MIT. | It is a useful design reference for typed cursors and Passport renewal, but it is not a Python dependency and does not decide data licensing. |
| [Finam Trade API](https://github.com/FinamWeb/finam-trade-api) / [Tinkoff Invest](https://github.com/Tinkoff/invest-python) | Authenticated broker APIs with historical data and, in some cases, order and streaming capabilities. | They require account secrets and account-level market-data rights. They are execution-oriented integrations, not a neutral public market-data source, and must remain outside the public repository and synthetic test suite. |
| IZI Invest paper-card endpoint | Candidate single-card URL shape for an ISIN or ticker; the project has an offline URL builder and mapper only. | No official schema, field units, YTM availability, license, rate limit or automated-collection permission is confirmed. The website history route is not integrated. |

## Information worth reusing

### ISS request and pagination conventions

The clients consistently use:

- `iss.json=extended` and `iss.meta=off` for record-oriented responses;
- integer `start` offsets;
- the `history.cursor` block with `INDEX`, `TOTAL` and `PAGESIZE`;
- endpoint-specific query parameters such as `from`, `till`, `iss.only` and
  `<block>.columns`.

These conventions are already represented in our parser and collector. The
third-party clients do not replace our stricter checks for stable totals,
stable columns, duplicate logical keys, total byte limits and complete raw
payload preservation.

### Bond-specific semantics

`moexapi` is the most useful reference for the next bond-data contract. Its
source demonstrates the following facts that must be verified against the
current provider schema before production use:

- the bondization endpoint exposes coupon, amortization and offer schedules;
- historical bond rows use `ACCINT` (and, in some responses,
  `ACCRUEDINT`);
- accrued interest is cash per security in the selected settlement currency,
  not a percentage quote and not turnover;
- board merges need an explicit currency rule and must reject conflicting
  known accrued-interest values;
- ticker changeovers and splits are separate history transformations and must
  not be silently mixed into raw Bronze data;
- missing values are distinct from zero.

We can reuse these as synthetic contract fixtures and mapping requirements, but
not copy float-based calculations or unverified provider assumptions.

### Authentication, entitlement and TLS

The ALGOPACK-oriented clients show a useful distinction:

- without a token, clients use the public `iss.moex.com` endpoint and document
  delayed/limited access;
- with a token/APIKEY, clients route to `apim.moex.com` and protected methods
  require a subscription;
- a MOEX-specific trusted root may be needed for the authenticated endpoint;
- some MOEX failures are HTML pages returned with status 200, so status alone
  is not a valid response contract.

These observations support our existing design: explicit endpoint permission,
mandatory hostname-checked TLS, rejection of redirects and non-JSON payloads,
bounded body reads, and evidence stored outside credentials. The token itself
must be supplied through an ignored environment or secret manager and never be
committed, logged or placed in a chat transcript.

## Decision for Bond Intelligence Lab

1. Do not add `apimoex`, `aiomoex`, `moexapi`, `moexalgo` or broker SDKs as
   mandatory dependencies.
2. Keep the standard-library `IssHttpTransport` and `collect_pages` as the
   safety boundary. It is stricter than the generic wrappers and is already
   independently testable with synthetic responses.
3. Reuse third-party projects as documentation and semantic references:
   endpoint shapes, bondization fields, cursor edge cases, Passport renewal
   ideas and MOEX HTML-200 failure handling.
4. For a real source, keep a source profile that records the exact endpoint,
   evidence of permission, subscription/APIKEY scope, delay, allowed fields,
   retention and redistribution rules. Enable the transport only through the
   explicit local confirmation gate; never from CI or an untrusted input.
5. Prefer an official subscribed MOEX product for a future real-time/complete
   dataset. Use broker APIs only in a separately isolated, credentialed adapter;
   they are not a replacement for the analytical source contract.

This research does not itself approve a provider. The live gate records caller
confirmation; it does not validate a contract, license, quota or redistribution
right on the caller's behalf.


The follow-up [MOEX bond schema study](MOEX_BOND_SCHEMA_STUDY.md) records the
candidate ISS routes, bond field groups, synthetic contract and the checks that
must be completed before a provider-specific mapper is enabled.

The [GitHub MOEX project survey](GITHUB_MOEX_PROJECT_SURVEY.md) adds a review
of open-source ISS/bond clients, their licenses, pagination and board-handling
trade-offs, and the pieces that can be used only as semantic references. The
[deep code-reuse research](GITHUB_CODE_REUSE_RESEARCH.md) records the audited
files, license obligations, unsafe transport patterns and the offline work
that can proceed before source permission is confirmed.
