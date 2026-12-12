# ISS Gold activity projection

`bond_intelligence.infrastructure.market_data.iss_gold` is the first small
Gold-layer projection for a complete `SilverDataset`. It groups normalized
daily sessions by `(SECID, BOARDID)` and returns deterministic activity
summaries in a stable key order.

Each `GoldActivitySummary` contains:

- the source provenance;
- the first and last observed trading dates;
- total session count;
- counts for `TRADED`, `NO_TRADES` and `UNKNOWN` statuses;
- non-null observation counts for close price, weighted average price, volume,
  turnover and number of trades.

Zero is an observation and is counted. `None` remains missing. The projection
does not fill values, infer trading from a price, sum turnover or volume across
possibly incompatible currencies and units, or assign a liquidity score.
Therefore the result is an analytical activity profile, not an investment
ranking or a proof of liquidity.

Before projection, the module checks that the Silver value is complete, that
row provenance matches the dataset provenance (apart from the per-row
`data_date`), that a row date agrees with its metadata when present, and that
the Silver logical key is unique. Any violation fails the whole projection;
no partial Gold result is returned.

The module is pure in-memory standard-library Python. It does not open the
network, read a database, modify Bronze/Silver storage or use real market
data. A future Gold implementation may add explicitly specified monetary
aggregations or DuckDB-backed queries, but those choices require separate
contracts for units, currencies, completeness and reproducibility.

## Example

```python
from bond_intelligence.infrastructure.market_data.iss_gold import (
    build_gold_activity,
)

gold = build_gold_activity(silver_dataset)
for summary in gold.summaries:
    print(summary.secid, summary.traded_session_count)
```

## Последнее наблюдение по выпуску и доске

Функция `build_gold_observations` из `iss_gold_observations` выполняет
проверки `build_gold_activity` и возвращает кортеж объектов `GoldObservation`
в порядке `(SECID, BOARDID)`. У каждого есть профиль `activity`, полная
последняя по дате сессия `latest` и два счётчика ненулевых значений
`nonzero_close_price` и `nonzero_volume`. Пустой набор даёт пустой кортеж.

Ноль входит в число наблюдений `activity`, но исключается из ненулевых.
Пропуск исключается из обоих счётчиков. Если последняя цена отсутствует,
проекция сохраняет пропуск. Подстановки цены за более раннюю дату нет.
Даты относятся к имеющимся строкам и не гарантируют полноту календаря.
Поля используются в [локальном отчёте](OFFLINE_ARCHIVE_ANALYSIS.md).
