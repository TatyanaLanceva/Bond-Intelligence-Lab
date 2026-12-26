# Verified board-cycle intraday export

`examples.board_quote_intraday_export` creates one immutable local package per
already verified `OBSERVED_PAIR` board cycle. It performs no MOEX request and
does not upload to Google Drive.

The contract is independent of the daily Silver export contract
`bond-market-export-v1`. New packages use `iss-board-intraday-export-v2`;
the reader remains compatible with existing `iss-board-intraday-export-v1`
packages.

## Input boundary

The exporter starts with `load_verified_cycle`, which validates the journal,
stage, board reports and linked Bronze snapshots. It then reopens the verified
reports and exact linked raw snapshot payloads to retain source-field state.

Only one existing cycle journal is accepted. A package does not copy an
accumulated market history, a Bronze ZIP, raw `response.bin`, a database,
portfolio, authorization configuration or scheduler diagnostics.

## Package

```text
intraday-YYYYMMDDTHHMMZ-<sha256-of-manifest>/
  observations.csv.gz
  manifest.json
```

The v2 `observations.csv.gz` stream is deterministic (fixed gzip metadata and
compression level). The manifest records SHA-256 and byte counts for both its
compressed and uncompressed forms. The reader bounds the compressed and
uncompressed sizes before retaining the CSV in memory. It requires exact CSV
column order, complete rows, allowed board IDs, source snapshot/response hashes
and retrieval timestamps matching the manifest.

Each CSV row represents one `(BOARDID, SECID)` observation. It includes ISIN,
lot size, prices, market/yield durations, yields, accrued interest, nominal and
currency fields, settlement/maturity dates, available coupon and offer fields,
volume/trade-count fields, provider clocks, retrieval time, snapshot ID, raw
response SHA-256, staging diagnostics and quality flags. Missing provider
fields are never inferred.

For every source field the CSV has a `*_state` and `*_value` pair:

- `MISSING`: the provider block/key was absent;
- `NULL`: the key was present with JSON null;
- `VALUE`: the textual source value, including exact zero.

This avoids treating a CSV blank as equivalent to either null or zero.

The manifest records the two source snapshot IDs, raw payload SHA-256 values,
retrieval timestamps, file sizes/hashes, row count and full column order. It
retains `coverage=UNKNOWN`, `quote_freshness=UNKNOWN` and
`executable_price=false`.

## Local build and verification

Use a local output root outside the data root, its `bronze` folder and its
`reports` folder. The command rejects Git working trees, symbolic links and
Windows junctions for the output root.

```cmd
.venv\Scripts\python.exe -m examples.board_quote_intraday_export build --root D:\BondIntelData\pilot --journal cycle-20261225T0400Z.json --output-root D:\BondIntelExports\intraday
.venv\Scripts\python.exe -m examples.board_quote_intraday_export verify D:\BondIntelExports\intraday\intraday-20261225T0400Z-<manifest-sha256>
```

Publication is atomic on the local filesystem: `observations.csv.gz` is written
and fsync'ed first; `manifest.json` is written last; the completed directory is
then renamed into place. A per-cycle-slot local lock covers validation,
conflict detection and publication; verification uses the same slot lock. A
repeated identical export returns the existing package. Any different package
for the same cycle slot, or any damaged existing package, is rejected.

## Private cloud transfer

After local `verify`, a separate controlled transfer may copy the two files to
the approved private Google Drive market-data folder. Copy `manifest.json`
last. Its presence does not prove cloud synchronization: a consumer must verify
both files, their byte counts and SHA-256 values against the manifest.