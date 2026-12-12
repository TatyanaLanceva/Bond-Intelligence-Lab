# Локальный сборщик Bronze/Silver

`examples/bond_data_collector.py` — тонкий orchestration-слой для истории и
текущей котировки облигации. Он не реализует собственный формат хранения и не заменяет
`MoexIssTransport`, `collect_pages`, Bronze или Silver-контракты.

Поток одной коллекции:

1. строится HTTPS history endpoint с проверенным `SECID`/`BOARDID`;
2. создаётся `SourcePermission` для точного endpoint;
3. `MoexIssTransport` и `collect_pages` сохраняют исходные страницы и курсоры;
4. `save_snapshot` публикует проверенный Bronze archive;
5. `map_bronze_snapshot` строит Silver `DailyMarketSession` с явно заданными
   единицами и семантикой `NUMTRADES`;
6. `save_silver_dataset` атомарно публикует Silver archive.

Для режима `current` поток короче: endpoint строится с теми же проверками,
один ответ валидируется `MoexIssCurrentQuoteService`, а исходные байты
публикуются через `save_quote_snapshot`. Silver для current quote намеренно не
создаётся: текущий ответ не является дневной торговой сессией.

## Ручной запуск

Команда требует двух защит от случайного live-запуска и несекретного evidence:

```bash
PYTHONPATH=src \
MOEX_ISS_LIVE_CONFIRM=I_UNDERSTAND_MOEX_LIVE_REQUESTS \
MOEX_ISS_PERMISSION_EVIDENCE='<non-secret approved terms/ticket reference>' \
python examples/bond_data_collector.py \
  --confirm-live \
  --security SYNTH \
  --board TQOB \
  --from-date 2026-09-12 \
  --till-date 2026-12-11 \
  --summary-path data/bronze/history_SYNTH.json
```

Для одной текущей котировки (без дат) используется тот же явный live-gate:

```bash
PYTHONPATH=src \
MOEX_ISS_LIVE_CONFIRM=I_UNDERSTAND_MOEX_LIVE_REQUESTS \
MOEX_ISS_PERMISSION_EVIDENCE='<non-secret approved terms/ticket reference>' \
python examples/bond_data_collector.py \
  --confirm-live \
  --mode current \
  --security SYNTH \
  --board TQOB \
  --summary-path data/bronze/current_SYNTH.json
```

`SYNTH` обозначает синтетический пример. Выберите допустимый выпуск и доску
перед разрешённым запросом. Файлы сводок сохраняйте в исключённых из Git
каталогах `data/` или `reports/`. Произвольный путь к JSON вне этих каталогов
может попасть в Git. Избегайте повторного использования имени сводки, если
нужна история ссылок на снимки. В аргументах, evidence, логах и файлах
проекта нельзя размещать пароли, cookies и ключи API.

## Что сохраняется

Файл `--summary-path` содержит настроенный маршрут, идентификаторы снимков,
счётчики и сведения о запросе. Страницы истории находятся в архиве Bronze,
дневные сессии — в Silver. Котировка хранится в отдельном архиве Bronze
с `response.bin`. В списке запросов `collect_portfolio` выдерживает паузу
между выпусками. При `continue_on_error=True` для неудачного запроса
сохраняются тип ошибки и пустые ссылки на маршрут и снимки.

Новые манифесты используют существующее поле `SourceMetadata.provenance`.
Оно содержит каноническую JSON-строку версии 1 с маршрутом, способом
выбора транспорта и, для истории, параметрами преобразования в Silver.
Для пагинации зафиксирован базовый URL. Значение `start` добавляется при
запросе каждой страницы. Сборщик не записывает permission evidence,
заголовки или журнал сетевых попыток. Метаданные входят в контрольную
сумму манифеста. Они фиксируют выбранные параметры, подлинность источника
требует отдельного подтверждения.

До сохранения котировки сборщик сверяет идентификаторы выпуска и доски.
После сохранения исходной истории он проверяет ключи и диапазон дат всех
сессий до публикации Silver. Если эта проверка завершается ошибкой,
исходный Bronze остаётся доступен для диагностики.
См. [локальную проверку архивов и отчёт](OFFLINE_ARCHIVE_ANALYSIS.md).

## Ограничения

- Сборщик сохраняет историю и текущий ответ, но не собирает reference
  `BondInstrument`: для него ещё нужен отдельный проверенный mapper/storage-
  контракт.
- Current quote остаётся Bronze-only. Нельзя считать его дневной сессией и
  нельзя выводить из него единицы, валюту или торговый сигнал.
- Наличие evidence не подтверждает за пользователя лицензию, квоты, retention
  или redistribution rights провайдера.
- Публичные тесты используют только синтетический in-memory transport и не
  обращаются к MOEX.
