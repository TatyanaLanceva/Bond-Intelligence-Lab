# Глубокое исследование GitHub-кода для MOEX ISS

**Дата исследования:** 2026-12-10
**Ветка:** `feature/github-moex-project-survey`

Документ отвечает на два практических вопроса:

1. какие открытые проекты действительно помогают реализовать сбор данных
   облигаций;
2. что из их кода можно законно и технически безопасно перенести в Bond
   Intelligence Lab.

Исследование выполнено по публичному исходному коду, метаданным и тестам
GitHub. Реальные MOEX/ALGOPACK endpoint-ы не вызывались, рыночные ответы и
рыночные fixtures в репозиторий не переносились.

## Короткий ответ

Готового клиента, который можно без изменений поставить в проект, не найдено.
Код брать можно только при одновременном выполнении двух условий:

- репозиторий имеет явную совместимую лицензию (MIT, Apache-2.0, Unlicense и
  т. п.), а при копировании сохраняются лицензия, attribution/NOTICE и ссылка
  на зафиксированный commit;
- переносимый фрагмент не нарушает наши контракты: Python 3.11, стандартная
  библиотека, Decimal, raw bytes, TLS verification, запрет редиректов,
  ограничение тела ответа и `SourcePermission`.

На практике безопаснее портировать небольшие чистые алгоритмы по поведению и
написать свои тесты, чем подключать чужой HTTP-клиент. Лицензия библиотеки не
даёт права на использование, хранение или публикацию данных биржи.

## Критерии оценки

Каждый проект проверялся по следующим критериям:

| Критерий | Почему важен для нас |
|---|---|
| Явная лицензия и commit | Определяет, можно ли распространять производный код и как оформить attribution |
| Python 3.11 и зависимости | Обязательное требование текущего Sprint; новые обязательные библиотеки запрещены |
| Транспортная граница | Таймаут, bounded retry/backoff, TLS, редиректы, лимит чтения и source gate |
| Формат ISS | Compact/extended, `columns` + `data`, cursor и несколько блоков |
| Семантика облигаций | `BOARDID`, `ACCINT`, купоны, амортизация, оферты, доходность и единицы |
| Синтетические тесты | Возможность проверить поведение без обращения к рынку |

## Наиболее полезные проекты

### 1. `8bitniksis/moex_iss` — лучший современный reference для слоёв ISS

- [репозиторий](https://github.com/8bitniksis/moex_iss);
- [Apache-2.0](https://github.com/8bitniksis/moex_iss/blob/main/LICENSE);
- текущий `pyproject.toml` требует Python `>=3.13` и зависимости
  `requests`, `httpx`, `pandas`, `tenacity`.

Проверенные фрагменты:

- [`ISSClient.get_json`](https://github.com/8bitniksis/moex_iss/blob/main/src/moex_iss/clients/client.py)
  выделяет 5xx и сетевые ошибки для bounded retry, отдельно обрабатывает 429,
  применяет экспоненциальную паузу и rate limiter;
- [`ISSPaginator`](https://github.com/8bitniksis/moex_iss/blob/main/src/moex_iss/utils/pagination.py)
  передаёт целочисленный `start`, проверяет наличие блока и превращает
  `columns` + `data` в записи;
- [`parse_block`](https://github.com/8bitniksis/moex_iss/blob/main/src/moex_iss/utils/parser.py)
  выделяет проверку отсутствующего ISS-блока;
- [`BondService`](https://github.com/8bitniksis/moex_iss/blob/main/src/moex_iss/services/bonds/bonds.py)
  показывает состав нормализованного bond snapshot из `securities`,
  `marketdata` и `marketdata_yields`;
- [`BondCouponService`](https://github.com/8bitniksis/moex_iss/blob/main/src/moex_iss/services/bonds/coupons.py)
  отдельно рассматривает купоны, амортизации и объединённый cash-flow.

Что можно взять:

- список candidate-полей и идею отдельного сервиса для bondization;
- синтетические сценарии: missing block, 429/5xx, повтор страниц, пустой
  `data`, объединение coupon/amortization.

Что нельзя принимать как готовый transport:

- `requests.Response.json()` теряет исходные bytes;
- ограничение размера тела при чтении отсутствует;
- source permission отсутствует;
- `requests`-сессия не фиксирует запрет редиректов как часть контракта;
- код рассчитан на Python 3.13+ и внешние библиотеки.

**Решение:** не добавлять зависимость; портировать только поведение и тестовые
идеи. Если когда-либо будет скопирован существенный фрагмент, добавить
Apache-атрибуцию и зафиксировать исходный commit.

### 2. `kventinel/moexapi` — сильнейшая семантика bondization и `ACCINT`

- [репозиторий](https://github.com/kventinel/moexapi);
- MIT, Python `>=3.6`.

Проверенные места:

- [`bonds.py`](https://github.com/kventinel/moexapi/blob/master/moexapi/bonds.py)
  разбирает купоны, амортизации и оферты, дедуплицирует элементы между
  страницами и проверяет сумму амортизации относительно номинала;
- [`history.py`](https://github.com/kventinel/moexapi/blob/master/moexapi/history.py)
  различает `ACCINT` и `ACCRUEDINT`, не превращает нулевой НКД в missing,
  объединяет строки по board/currency и отклоняет конфликтующие известные
  значения;
- ticker/board selection показывает, почему одного `SECID` недостаточно для
  корректного ключа market data.

Это можно воспроизвести в наших synthetic fixtures и Decimal-маппере.
Оригинал использует `requests`, `numpy`, `beautifulsoup4`, обычные `float`,
глобальный кэш и фиксированные длительные повторы. Поэтому даже разрешённый
MIT-код не подходит как транспорт или как готовый доменный слой.

**Решение:** разрешённый источник для небольших чистых алгоритмов при
сохранении MIT; предпочтительно — независимая реализация по тем же
семантическим тестам без зависимости от библиотеки.

### 3. Raycast `moex-bonds` — board-aware выбор цены и частичные сбои

- [папка расширения](https://github.com/raycast/extensions/tree/1538c16a34e42d4998eb7dd44f5914638dede82d/extensions/moex-bonds);
- MIT (зафиксированный commit
  `1538c16a34e42d4998eb7dd44f5914638dede82d`);
- основной код: [`src/moex.ts`](https://github.com/raycast/extensions/blob/1538c16a34e42d4998eb7dd44f5914638dede82d/extensions/moex-bonds/src/moex.ts).

Полезные чистые правила:

- `toRows`: компактный ISS-блок превращается в записи без перестановки колонок;
- `selectMarketRow`/`alignBoards`: board берётся из строки `marketdata`, а
  security-строка подбирается по тому же board;
- `pickPrice`: приоритет `LAST`, затем `MARKETPRICE`, затем `PREVPRICE`;
- `positive`: нулевые yield/duration не выдаются за наблюдение;
- `Promise.allSettled`: частичный сбой отделён от полного сбоя;
- batch-размер ограничивает URL и число параллельных запросов.

TypeScript-код использует обычный `fetch`, следует редиректам браузера и
числам JavaScript. Его нельзя использовать вместо `IssHttpTransport`, но
правила можно переписать на Decimal и явно сохранить board-aware provenance.

**Решение:** можно портировать небольшие функции с MIT-attribution или
реализовать эквивалент самостоятельно. В первую очередь нужны тесты на две
boards одного `SECID`, missing/zero yield и partial failure.

### 4. `WLM1ke/apimoex` и `WLM1ke/aiomoex` — форма ISS cursor

- [`apimoex`](https://github.com/WLM1ke/apimoex) — Unlicense, Python `>=3.15`;
- [`aiomoex`](https://github.com/WLM1ke/aiomoex) — Unlicense, Python `>=3.13`.

Оба клиента полезны как независимое подтверждение формы запроса: `iss.json`,
`iss.only`, `start` и `history.cursor` с `INDEX`, `TOTAL`, `PAGESIZE`. В
`apimoex` итератор проверяет соответствие `cursor.INDEX` ожидаемому `start` и
останавливается по `TOTAL`, а не по короткой странице.

Они не сохраняют raw bytes, не имеют source gate/body cap и ориентированы на
непосредственный `requests`/`aiohttp`-вызов. Кроме того, текущие требования
Python выше нашего baseline.

**Решение:** использовать только как reference для синтетических cursor-тестов;
Unlicense не делает чужой transport совместимым с нашими гарантиями.

### 5. `complicat9d/aiomoexalgo` — важное наблюдение про HTTP 200 + HTML

- [репозиторий](https://github.com/complicat9d/aiomoexalgo);
- MIT, Python `>=3.12`, `niquests`, `pydantic`, `stomp-py`.

Документация явно предупреждает: MOEX может вернуть HTML-страницу ошибки с
HTTP 200, в том числе при проблеме токена или редиректе. Следовательно,
проверка только status code недостаточна. Это не готовая зависимость для нас,
но это обязательный synthetic failure case для parser/transport boundary:
`200`, `text/html` и тело `<html>...` должны завершаться ошибкой, а не попадать
в Bronze как корректный ISS JSON.

**Решение:** не копировать клиент; добавить сценарий в тесты и явно описать
ограничение в source profile.

### 6. `hexqnt/moex-client` — архитектурный reference из Rust

- [репозиторий](https://github.com/hexqnt/moex-client);
- Apache-2.0, строго типизированный Rust-клиент.

Он разделяет строгие модели и raw request builder, имеет `RawIssResponse`,
`RetryPolicy`, `RateLimit`, отдельные blocking/async transports и расширяемые
endpoint-методы. В README также описано добавление доверенного CA без
отключения проверки TLS.

Это хороший reference архитектуры и vocabulary, но не Python-код и не новая
зависимость. Наши `IssHttpTransport`, parser и Bronze уже решают эту задачу в
Python 3.11; переносить Rust implementation не нужно.

## Проекты, которые нельзя копировать несмотря на полезную идею

| Проект | Наблюдение | Решение |
|---|---|---|
| [`cdracer/moex-importer`](https://github.com/cdracer/moex-importer) | MIT, но `_MoexRequest` использует `ssl._create_unverified_context()` | Не переносить транспорт; TLS bypass блокирует приёмку |
| [`moexalgo/moexalgo`](https://github.com/moexalgo/moexalgo) | В текущем клиенте `follow_redirects=True`, есть опция `verify=False`; Python `>=3.12`, ALGOPACK требует доступ | Только справка о коммерческом продукте и endpoint-ах |
| [`dtuminov/moex-backtest`](https://github.com/dtuminov/moex-backtest) | Полезны bounded retries и respx-тесты, но лицензия не заявлена; DataFrame/float слой | Идеи можно повторить, код не копировать |
| `AzzraelCode/moex-bonds` | Лицензия не заявлена; пустые значения превращаются в нули | Только отрицательный пример для теста missing semantics |
| `Ganter14/russian-bonds-agent` | Лицензия не заявлена; fixtures получаются из реального ISS | Не копировать код и данные; synthetic-only политика обязательна |
| `sithortodox/moex-bond-platform` | Лицензия не заявлена; эвристическая пагинация и dedup только по `SECID` | Только список endpoint-ов, не реализация |

Особенно опасны две распространённые практики: отключение TLS ради обхода
ошибки сертификата и «fallback к нулю» при отсутствии котировки. Обе прямо
противоречат принятым контрактам лаборатории.

## Что можно реализовать уже сейчас, не дожидаясь Валерия

Все следующие работы выполняются на синтетических данных и не требуют
разрешения на live source:

1. **Provider-neutral source profile.** Описать endpoint, ожидаемые блоки,
   допустимые колонки, единицы, delay/retention placeholders и evidence status.
   Профиль не включает секреты и по умолчанию не разрешает сеть.
2. **Board-aware ISS adapter.** Добавить offline-маппинг для пары
   `securities` + `marketdata`/`marketdata_yields`, связывая строки как минимум
   по `(SECID, BOARDID)`, сохраняя неизвестное как `None` и исходные bytes.
3. **Отдельную Quote/Snapshot модель.** Не смешивать моментальный snapshot с
   уже принятой `DailyMarketSession`; у snapshot должны быть source, retrieval
   time, `SECID`, `BOARDID`, settlement currency и явные units.
4. **Bondization adapter.** На synthetic `coupons`, `amortizations`, `offers`
   проверить дедупликацию страниц, даты `0000-00-00`, сумму амортизаций и
   различие «нет события»/«запрос не выполнен».
5. **Набор негативных интеграционных тестов.** Минимум: HTTP 200 + HTML,
   редирект, превышение body cap, 429 с допустимым Retry-After, 5xx с
   ограниченным backoff, конфликт `ACCINT`, две boards одного `SECID`, пустой
   `YIELD` и настоящий нулевой `NUMTRADES`.
6. **Трассируемый audit trail.** Для каждого перенесённого поведения записать
   URL проекта, commit, лицензию, решение «портируем/не портируем» и ссылку на
   synthetic test. Это можно проверять Ruff/pytest без внешнего доступа.

## Что пока нельзя объявлять реализованным

- разрешённый реальный источник котировок;
- подтверждённые текущие лимиты/задержку/retention MOEX ISS;
- актуальную схему и единицы всех bond-полей без разрешённого образца;
- автоматический live smoke test;
- realtime, order book, сделки и ALGOPACK;
- инвестиционный сигнал, рекомендацию или автоматическое исполнение сделки.

Ожидание ответа Валерия относится только к этим внешним правам и условиям.
Оно не блокирует transport, parser, synthetic adapter, модели и тесты.

## Лицензионная процедура при реальном копировании

Если ревью всё же выберет прямое заимствование, перед commit нужно:

1. зафиксировать точный repository URL, path, commit и лицензию;
2. сохранить исходное copyright/license notice;
3. для Apache-2.0 добавить readable attribution/NOTICE и отметить изменённые
   файлы;
4. для MIT сохранить текст лицензии и attribution;
5. не переносить fixtures, кэши, CSV/JSON и рыночные ответы без отдельного
   разрешения;
6. проверить, что переносимый код не добавляет обязательную зависимость и не
   ослабляет текущие TLS/body/redirect/source guarantees.

## Итоговое решение для Sprint 03.1B.3B

Наш собственный `IssHttpTransport` остаётся единственной границей сети.
`collect_pages`, strict ISS parser и Bronze/Silver contracts не заменяются
чужими клиентами. Из GitHub берём проверяемые семантические идеи:

- cursor и проверку позиции — `apimoex`/`moex_iss`;
- `ACCINT`, bondization и board/currency merge — `moexapi`;
- board-aware selection и partial failure — Raycast MIT;
- HTML-200 как ошибка — `aiomoexalgo`;
- строгие raw/model/RetryPolicy границы — `hexqnt/moex-client`.

Это даёт реалистичный план: сначала закрыть offline adapter и synthetic tests,
затем дождаться письменного разрешения источника и только после этого
рассматривать изолированный live smoke test. Ни один найденный проект не
является основанием включать реальные рыночные запросы сейчас.
