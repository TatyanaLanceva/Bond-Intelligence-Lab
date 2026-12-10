# Локальный сборщик Bronze/Silver

`examples/bond_data_collector.py` — тонкий orchestration-слой для истории
облигации. Он не реализует собственный формат хранения и не заменяет
`MoexIssTransport`, `collect_pages`, Bronze или Silver-контракты.

Поток одной коллекции:

1. строится HTTPS history endpoint с проверенным `SECID`/`BOARDID`;
2. создаётся `SourcePermission` для точного endpoint;
3. `MoexIssTransport` и `collect_pages` сохраняют исходные страницы и курсоры;
4. `save_snapshot` публикует проверенный Bronze archive;
5. `map_bronze_snapshot` строит Silver `DailyMarketSession` с явно заданными
   единицами и семантикой `NUMTRADES`;
6. `save_silver_dataset` атомарно публикует Silver archive.

## Ручной запуск

Команда требует двух защит от случайного live-запуска и несекретного evidence:

```bash
PYTHONPATH=src \
MOEX_ISS_LIVE_CONFIRM=I_UNDERSTAND_MOEX_LIVE_REQUESTS \
MOEX_ISS_PERMISSION_EVIDENCE='<non-secret approved terms/ticket reference>' \
python examples/bond_data_collector.py \
  --confirm-live \
  --security SU26030RMFS0 \
  --board TQOB \
  --from-date 2026-09-12 \
  --till-date 2026-12-11 \
  --summary-path data/bronze/portfolio_summary_2026-12-11.json
```

`data/`, `reports/` и локальные summaries исключены из Git. Portfolio summary
может содержать чувствительные сведения и должен оставаться на локальной
машине. Credentials, cookies и API keys в аргументы, evidence, логи и файлы
проекта не передаются.

Параметр `--summary-path` содержит только идентификаторы snapshot, даты,
количество строк и тип ошибки; исходные ответы в него не копируются. Сырые
страницы находятся внутри локального Bronze archive, а нормализованные строки —
в локальном Silver archive.

## Ограничения

- Сборщик сохраняет историю, но не собирает reference `BondInstrument`: для
  него ещё нужен отдельный проверенный mapper/storage-контракт.
- Наличие evidence не подтверждает за пользователя лицензию, квоты, retention
  или redistribution rights провайдера.
- Публичные тесты используют только синтетический in-memory transport и не
  обращаются к MOEX.
