# Адаптер MOEX ISS

## Что добавлено

`MoexIssSourceProfile` строит только HTTPS-URL для ISS, а
`MoexIssTransport` ограничивает транспорт хостом `iss.moex.com` и путём
`/iss/`. Транспорт возвращает исходные bytes и совместим с существующим
`collect_pages`.

Общие гарантии остаются в `IssHttpTransport`:

- проверка сертификата и имени хоста TLS;
- запрет редиректов;
- обязательный `SourcePermission` до открытия соединения;
- ограничение тела ответа во время чтения;
- таймауты, ограниченные повторы, backoff и `Retry-After`;
- сохранение исходного тела ответа.

Профиль не угадывает торговую доску и единицы цены. `TQBR` для акций,
`TQOB` для облигаций и другие значения должны быть проверены по текущей схеме
ISS до включения сбора.

## Как подготовить подключение

Пример ниже описывает форму разрешённого подключения. Его можно запускать
только после проверки действующих условий использования MOEX и добавления
несекретной ссылки на такое подтверждение. Тесты проекта и CI используют
только синтетический хост-ответ и не обращаются к MOEX.

```python
from bond_intelligence.infrastructure.market_data.iss_collector import (
    collect_pages,
)
from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    SourcePermission,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
    MoexIssTransport,
)

profile = MoexIssSourceProfile(
    engine="stock",
    market="shares",  # для облигаций: market="bonds"
    board="TQBR",  # выбрать после проверки схемы
)
endpoint = profile.history_endpoint(
    "SBER", from_date="2026-01-01", till_date="2026-01-31"
)
permission = SourcePermission(
    endpoint=endpoint,
    evidence="<non-secret approved terms/ticket reference>",
)
fetch = MoexIssTransport(
    endpoint,
    permission=permission,
    policy=HttpPolicy(max_attempts=3, max_page_bytes=4 * 1024 * 1024),
)

pages = collect_pages(
    fetch,
    key_columns=("SECID", "BOARDID", "TRADEDATE"),
)
```

`collect_pages` получает полную историю и сохраняет исходные страницы. После
этого вызывающий слой может передать каждую страницу в `parse_iss_response`, а
строки — в существующий `map_daily_market_sessions` с явно подтверждёнными
единицами и валютой. Цена не является торговым сигналом.

Для текущей карточки котировки профиль также строит URL:

```python
from bond_intelligence.infrastructure.market_data.moex_iss_quote import (
    MoexIssCurrentQuoteService,
)

quote_url = profile.current_endpoint("SBER")
current_fetch = MoexIssTransport(
    quote_url,
    permission=SourcePermission(
        endpoint=quote_url,
        evidence="<non-secret approved terms/ticket reference>",
    ),
)
quote = MoexIssCurrentQuoteService(current_fetch.fetch_current).fetch()
for row in quote.marketdata.rows:
    print(row.get("SECID"), row.get("BOARDID"), row.get("LAST"))
```

`MoexIssCurrentQuoteService` выполняет один non-paginated запрос, сохраняет
исходные bytes и проверяет компактный или extended блок `marketdata`. Блоки
`securities` и `marketdata_yields` сохраняются, если источник их вернул. Сервис
не назначает единицы цены, валюту, доходность или торговый сигнал; эти поля
можно передавать в отдельный mapper только после проверки текущей схемы.

Если конкретный SECID не подтверждён, ограниченный reference-пробник получает
только блок `securities` с явным лимитом:

```bash
PYTHONPATH=src \
MOEX_ISS_LIVE_CONFIRM=I_UNDERSTAND_MOEX_LIVE_REQUESTS \
MOEX_ISS_PERMISSION_EVIDENCE='<non-secret approved terms/ticket reference>' \
python -m bond_intelligence.interfaces.moex_iss_live \
  --confirm-live \
  --mode reference \
  --market bonds \
  --board TQOB \
  --reference-limit 100
```

Reference mode не делает выводов об активности и не заменяет проверку
источника. Подробный контракт описан в
[`MOEX_REFERENCE_DISCOVERY.md`](MOEX_REFERENCE_DISCOVERY.md).

## Включение live-режима

Live-сбор в репозитории по умолчанию не включён. Для ручной проверки можно
использовать:

```bash
PYTHONPATH=src \
MOEX_ISS_LIVE_CONFIRM=I_UNDERSTAND_MOEX_LIVE_REQUESTS \
MOEX_ISS_PERMISSION_EVIDENCE='<non-secret approved terms/ticket reference>' \
python -m bond_intelligence.interfaces.moex_iss_live \
  --confirm-live \
  --mode history \
  --security SBER \
  --market shares \
  --board TQBR \
  --from-date 2026-01-01 \
  --till-date 2026-01-31
```

Для одной текущей котировки используется тот же явный live-gate, но без дат:

```bash
PYTHONPATH=src \
MOEX_ISS_LIVE_CONFIRM=I_UNDERSTAND_MOEX_LIVE_REQUESTS \
MOEX_ISS_PERMISSION_EVIDENCE='<non-secret approved terms/ticket reference>' \
python -m bond_intelligence.interfaces.moex_iss_live \
  --confirm-live \
  --mode current \
  --security SBER \
  --market shares \
  --board TQBR
```

Команда выводит только endpoint и счётчики страниц/строк/bytes; значения
current quote доступны через Python-сервис. Для локального сохранения одного
ответа используйте `examples/bond_data_collector.py --mode current`: он
публикует raw-байты в Bronze через `iss_quote_bronze`, но не создаёт Silver.
Перед первым реальным запросом нужно отдельно
зафиксировать:

1. выбранный endpoint, рынок, доску и поля;
2. разрешение на автоматизированный сбор и локальное хранение;
3. частотные лимиты, задержку и срок хранения;
4. путь к несекретному доказательству в `SourcePermission`;
5. безопасное место для любых credential (если они вообще нужны).

API-ключи, cookies, портфель и брокерские документы нельзя помещать в код,
fixtures, GitHub Issues или PR. Реальные тикеры вроде `SBER` и `GAZP` можно
проверять вручную после выполнения этих условий; публичные CI-тесты остаются
синтетическими. Переменная `MOEX_ISS_LIVE_CONFIRM` является защитой от
случайного запуска, а не подтверждением прав провайдера.
