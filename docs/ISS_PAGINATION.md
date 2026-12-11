# Offline pagination — Sprint 03.1B.3A

The collector is an offline orchestration layer over the accepted ISS parser.
It contains no HTTP implementation and makes no network request on its own.
The injected transport must return the original UTF-8 bytes for a requested
zero-based offset. Unit tests supply only synthetic bytes.

The caller explicitly selects a block and a unique tuple of key columns.
For synthetic history a possible key is SECID, BOARDID, TRADEDATE.
Keys must be canonical nonblank strings, and all key fields must exist.
Reference keys must be selected according to the verified dataset semantics.
No implicit deduplication or primary-board selection occurs.

The canonical collector path uses compact ISS JSON (the default `.json` shape)
because it exposes a stable column list even on an empty terminal page. The
offline `parse_iss_extended_response` helper also accepts
`iss.json=extended` responses with object rows and maps them to the same
`IssTable` shape, but extended pages must contain at least one row so that
their inferred columns are unambiguous. Use compact JSON for paginated
collection and terminal-page handling.

Every page must have a valid cursor and matching requested INDEX. TOTAL,
PAGESIZE and column order must stay constant. The parser validates individual
page lengths; the collector rejects repeated keys within or across pages.
It stops at cursor.next_start == None and verifies the final unique row count.
A zero-row dataset still requires one valid terminal page. A changed page size
or column order is rejected conservatively, even if a provider permits it.

CollectionLimits defaults: 100 pages, 100,000 rows, 4 MiB per page, and 64 MiB
total raw bytes. All limits must be positive integers. These are configurable
local safety defaults, not exchange rate limits. The collector checks byte
limits after the transport returns. The separate
[HTTPS adapter](ISS_HTTP_TRANSPORT.md) also enforces a per-page limit during reading.
The total and minimum required page count are checked before further requests.

Only after all checks pass does collect_pages return immutable CollectedPages
with ordered original bytes, column and key names, row count and total bytes.
No parsed rows are retained in the result, so downstream processing can reparse
raw bytes exactly. Failure raises CollectionError with the cause where
applicable; no partial collection is returned. The caller is responsible for
transactional persistence and a separately recorded retrieval timestamp.
This in-memory operation does not roll back external transport side effects.

Stable cursor values and unique keys cannot prove a consistent provider
snapshot if records change during collection. Dataset snapshot guarantees,
actual schemas, source permissions, provider rate limits, storage and cloud
export remain separate tasks. Live collection is allowed only through a
manually confirmed provider adapter after the relevant rights and source
semantics are established; public tests remain offline.
