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

Пример ниже описывает форму разрешённого подключения. Он не должен запускаться
до проверки действующих условий использования MOEX и добавления несекретной
ссылки на такое подтверждение. Тесты проекта используют только синтетический
хост-ответ и не обращаются к MOEX.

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
quote_url = profile.current_endpoint("SBER")
```

Текущий `MoexIssTransport` ориентирован на callable-контракт пагинации
`fetch(start) -> bytes`; отдельный non-paginated current-quote service должен
быть добавлен после проверки ответа и схемы этого endpoint. Не следует считать
наличие URL доказательством доступности, лицензии или актуальности полей.

## Включение live-режима

Live-сбор в репозитории по умолчанию не включён. Перед первым реальным
запросом нужно отдельно зафиксировать:

1. выбранный endpoint, рынок, доску и поля;
2. разрешение на автоматизированный сбор и локальное хранение;
3. частотные лимиты, задержку и срок хранения;
4. путь к несекретному доказательству в `SourcePermission`;
5. безопасное место для любых credential (если они вообще нужны).

API-ключи, cookies, портфель и брокерские документы нельзя помещать в код,
fixtures, GitHub Issues или PR. Реальные тикеры вроде `SBER` и `GAZP` можно
проверять только после выполнения этих условий; публичные CI-тесты остаются
синтетическими.
