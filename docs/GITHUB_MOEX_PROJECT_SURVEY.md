# Обзор GitHub-проектов для MOEX ISS и облигаций

**Дата обзора:** 2026-12-10

Цель обзора — найти не готовую зависимость для проекта, а проверяемые
референсы: как другие приложения строят URL MOEX ISS, разбирают блоки
`securities`/`marketdata`/`history`, обходят страницы и используют поля
облигаций. Репозитории изучались через публичный GitHub-код и метаданные.
Запросы к MOEX и другим рыночным endpoint-ам не выполнялись.

Открытый исходный код и открытый endpoint не означают право копировать,
хранить или распространять биржевые данные. Лицензия каждой библиотеки
отдельна от условий MOEX.

## Короткий вывод

Ни один найденный проект не подходит как безопасная обязательная зависимость
для Bond Intelligence Lab. Наиболее полезная комбинация референсов:

- `moexapi` — семантика облигаций, купонов, амортизации, оферт и `ACCINT`;
- `apimoex` — универсальная форма ISS-запросов и cursor-пагинация;
- `Fiss` — строгие типы, cursor и Passport в .NET;
- `raycast/extensions` — аккуратное выравнивание boards и различение
  «нет сделки»/«запрос не выполнен»;
- `Ruvad39/go-moex-iss` и `Kopylovvv/risk-metrics` — словарь кандидатных
  полей и единиц, который нужно подтверждать официальной схемой;
- `dtuminov/moex-backtest` — явные ограничения глубины anonymous ISS и
  bounded retries.

Наш собственный `IssHttpTransport` остаётся границей безопасности: найденные
клиенты не заменяют проверку разрешения источника, TLS, запрет редиректов,
лимит тела ответа, сохранение исходных байтов и Decimal-нормализацию.

## Наиболее релевантные проекты

| Проект | Что реально делает | Польза для нас | Почему не подключаем напрямую |
|---|---|---|---|
| [`WLM1ke/apimoex`](https://github.com/WLM1ke/apimoex) | Универсальный ISS-клиент на Python; extended JSON, преобразование таблиц в список словарей, обход `history.cursor`, функции history/candles/securities | Форма запросов, параметры `iss.only`, `from/till`, `start`, модель cursor | Unlicense, но текущая версия требует Python `>=3.15`; `requests`, pandas-ориентированный результат, float-совместимый слой, raw bytes не сохраняются, permission/body-limit отсутствуют |
| [`kventinel/moexapi`](https://github.com/kventinel/moexapi) | MIT-библиотека для тикеров, history, candles и bondization; отдельные купоны, амортизация, оферты, board merge и обработка `ACCINT` | Лучший найденный Python-референс для доменной семантики облигаций и корпоративных действий | Обязательные `requests`, `numpy`, `beautifulsoup4`; значения приводятся к обычным числам; есть live-тесты и прямые сетевые вызовы; контракт проекта не сохраняется |
| [`moexalgo/moexalgo`](https://github.com/moexalgo/moexalgo) | Клиент коммерческого ALGOPACK: candles, orderbook, real-time, токен/APIKEY, async/sync | Примеры маршрутов и разделение public ISS / authenticated ALGOPACK | Apache-2.0 относится к коду, но данные требуют продукта/ключа; Python `>=3.12`, `httpx`, `orjson`; это не бесплатный источник и не Python 3.11-зависимость |
| [`Kataane/Fiss`](https://github.com/Kataane/Fiss) | MIT-библиотека C# со строгими ISS request/response-моделями, cursor iterator и MOEX Passport | Идея типизированных запросов, явного cursor и обновления авторизации | .NET-проект; Passport и платные права не переносятся в наш public transport |
| [`cdracer/moex-importer`](https://github.com/cdracer/moex-importer) | MIT Python-обёртка для quotes, history и candles с результатами в pandas или списках | Набор удобных пользовательских методов и названия секций ISS | `pandas`, прямые HTTP-запросы, нет source-permission, raw boundary и строгой проверки схемы; активность проекта невысокая |
| [`Ruvad39/go-moex-iss`](https://github.com/Ruvad39/go-moex-iss) | MIT Go-клиент с отдельными `BondInfo`, `BondData`, `BondHistory`; перечисляет десятки bond-полей | Хороший независимый словарь `SECID`, `BOARDID`, цен, доходностей, НКД, `FACEUNIT`, `CURRENCYID`, `DURATION` | Строго выглядящие структуры используют `float64`, `null`-семантика ограничена; часть marketdata помечена TODO; это не Python-код |
| [`dtuminov/moex-backtest`](https://github.com/dtuminov/moex-backtest) | Типизированный history-клиент с timeout, retries, задержкой и постраничным сбором | Явно документирует фиксированный page size и различную глубину anonymous доступа | `httpx`/pandas, склейка страниц в DataFrame, без исходных байтов и source gate; проект ориентирован на equities/backtest, а не на наш Bronze |

## Аудит репозиториев профиля `TatyanaLanceva`

В профиле найден один самостоятельный прототип с прямой загрузкой MOEX и один
более крупный анализатор портфеля. Проверка была статической по публичному коду;
реальные запросы к MOEX и Smart-Lab не выполнялись.

### [`bond`](https://github.com/TatyanaLanceva/bond)

Главный файл [`step1_update_dataset.py`](https://github.com/TatyanaLanceva/bond/blob/main/step1_update_dataset.py)
действительно содержит рабочий по замыслу конвейер обновления датасета:

- `GET /iss/securities/{SECID}/coupons.json` для дат купонов;
- `GET /iss/engines/stock/markets/bonds/boards/TQCB/securities/{SECID}.json`
  с блоками `marketdata` и `securities`;
- 24-часовой JSON-кэш по `SECID`, задержка 0,3 секунды и timeout 10 секунд;
- расчёт `CLEAN_PRICE_RUB`, НКД, `DIRTY_PRICE_RUB`, текущей доходности и YTM.

Это хороший источник доменных гипотез: какие поля нужны для расчёта и как
выглядит fallback для НКД. Для интеграции в лабораторию код пока не подходит:

- исключения и пустые ответы скрываются, retry нет, разрешение источника не
  проверяется, редиректы и размер тела не ограничены, исходные bytes не
  сохраняются;
- запрос выполняется отдельно для каждого выпуска, а история купонов не имеет
  отдельного кэша;
- в репозитории нет `requirements.txt`, тестов и заявленной лицензии, поэтому
  воспроизводимость и право повторного использования не подтверждены;
- в каталоге лежат реальные CSV/JSON-снимки. Они не копируются в наш проект и
  не рассматриваются как synthetic fixtures.

Итог: `bond` — полезный личный ETL-прототип, но не готовый безопасный transport.

### [`bond-portfolio-analyzer`](https://github.com/TatyanaLanceva/bond-portfolio-analyzer)

Здесь есть наиболее близкий к нашей задаче набор модулей:

- [`src/moex_bonds_update.py`](https://github.com/TatyanaLanceva/bond-portfolio-analyzer/blob/main/src/moex_bonds_update.py)
  запрашивает TQCB/TQOB одним board-wide ISS-вызовом, склеивает `securities` и
  `marketdata_yields` по `SECID`, фильтрует RUB/активные выпуски и считает
  грязную цену;
- [`src/moex_amort.py`](https://github.com/TatyanaLanceva/bond-portfolio-analyzer/blob/main/src/moex_amort.py)
  правильно различает `amortizing`, `not_amortizing` и `unknown`, а тесты
  проверяют, что сетевой сбой не превращается в «амортизации нет»;
- [`src/facevalue.py`](https://github.com/TatyanaLanceva/bond-portfolio-analyzer/blob/main/src/facevalue.py)
  явно запрещает fallback к номиналу 1000 и исключает неизвестный/не-RUB
  номинал;
- [`src/smartlab_ratings.py`](https://github.com/TatyanaLanceva/bond-portfolio-analyzer/blob/main/src/smartlab_ratings.py)
  показывает HTML-парсинг рейтинга с кэшем и паузой между запросами.

Публичные тесты в `tests/` используют mocks и не ходят в сеть — это полезный
синтетический шаблон для нашего интеграционного слоя. При этом live-path нельзя
считать проверенным: статический аудит выявил блокирующие несоответствия.

1. В `moex_bonds_update.py` импорт написан как `from urllib.util import Retry`;
   в Python 3.11 такого модуля/класса нет (для `requests` нужен
   `urllib3.util.retry.Retry`).
2. `fetch_moex_bonds_dataframe()` удаляет колонку `BOARD`, а затем
   `_apply_ratings()` обращается к `df["BOARD"]`; ветка `fetch_ratings=True`
   поэтому завершается `KeyError`.
3. `requirements.txt` содержит только `requests`, хотя код импортирует как
   минимум pandas, Streamlit и BeautifulSoup; чистая установка не воспроизводит
   приложение.
4. `facevalue.py` использует `logger.warning`, но logger в модуле не объявлен;
   ветки обработки ошибки номинала могут завершиться `NameError`, а fallback
   через bondization оставлен как `pass`.
5. Все HTTP-вызовы прямые: нет нашего source-permission gate, лимита чтения
   тела, сохранения raw bytes и явного запрета редиректов. `requests` по умолчанию
   проверяет TLS, но это не заменяет требование явно зафиксировать проверку в
   транспортном контракте.

Таким образом, из этого репозитория можно заимствовать только идеи и
синтетические тестовые сценарии: board-wide загрузку, объединение блоков ISS,
различение `unknown` и отсутствия события, а также запрет неявного номинала.
Код, live-кэши и рыночные CSV в Bond Intelligence Lab не переносятся.

### Остальные репозитории профиля

[`Netology`](https://github.com/TatyanaLanceva/Netology) содержит учебный
BeautifulSoup-парсер поиска Habr (`basics_of_web_scrapping.ipynb`), но без
таймаута и проверки статуса и без связи с котировками. Он не является
кандидатом для MOEX-адаптера. [`my_diploma_project`](https://github.com/TatyanaLanceva/my_diploma_project)
посвящён классификации транзакций, а [`Receipt-Intelligence-Lab`](https://github.com/TatyanaLanceva/Receipt-Intelligence-Lab)
— чекам; пригодного рыночного клиента там не найдено. Во всех проверенных
репозиториях лицензия явно не заявлена, поэтому повторное копирование кода
нужно согласовывать отдельно.

### Что из собственных проектов реально взять

| Идея | Статус для лаборатории |
|---|---|
| Board-wide `TQCB`/`TQOB` и склейка ISS-блоков | Взять как сценарий synthetic fixture и provider mapping |
| `ACCINT`/`ACCRUEDINT`, `WAPRICE`, `EFFECTIVEYIELD`, `FACEUNIT` | Взять как candidate-поля; единицы подтвердить source profile |
| `unknown` вместо молчаливого `False`/нуля | Уже соответствует принятому контракту и усиливает тесты |
| JSON-кэш и резервная копия CSV | Перенести только как policy-идею после согласования retention |
| Прямые `requests.get`, smart-lab HTML, реальные CSV/JSON | Не переносить |

## Проекты, ориентированные именно на облигации

### `empenoso/moex-bond-search-and-analysis`

Репозиторий с лицензией Apache-2.0 на Python `>=3.12`. Он показывает рабочий
прикладной сценарий частного инвестора:

- получает список облигаций из `boardgroups` и одновременно запрашивает
  `securities` и `marketdata`;
- использует `YIELD`, `DURATION`, цену и историю `VOLUME`/`NUMTRADES`;
- запрашивает графики купонов/погашений и фильтрует оферты;
- сохраняет результат в Excel и сопровождает процесс логированием.

Это хороший источник сценариев и названий полей. Однако код делает прямые
`requests.get`, задаёт собственные задержки и длительные повторы, не сохраняет
исходный ответ как Bronze и не различает в контракте «нет данных» и
«запрос не выполнен» так строго, как требуется нам. В репозитории также есть
таблицы Excel; их нельзя переносить в public fixtures.

Ссылка на основной API-модуль: [`src/.../moex.py`](https://github.com/empenoso/moex-bond-search-and-analysis/blob/main/src/moex_bond_search_and_analysis/moex.py).

### `AzzraelCode/moex-bonds`

Небольшой Python/SQLite/Pandas-скринер. Полезен тем, что явно показывает
`securities/{SECID}/description`, `history`, `marketdata`, `bondization` и
простое преобразование `columns` + `data` в строки.

Код учебно-экспериментальный и лицензия в репозитории не заявлена. Особенно
опасны для нашего проекта два приёма: отсутствие строгой проверки ответа и
замена пустой истории на `price=0`, `yield=0`, `volume=0`. Такой fallback
нельзя переносить: ноль — это наблюдение, а не неизвестность.

Ссылка: [`inc/Moex.py`](https://github.com/AzzraelCode/moex-bonds/blob/main/inc/Moex.py).

### `Ganter14/russian-bonds-agent`

Свежий Python-проект без заявленной лицензии. Скрипт
`fetch_iss_fixtures.py` показывает практичный список наборов для первичного
исследования: boards, `securities` и `marketdata` для `TQCB`/`TQOB`, две
страницы `history`, а также `bondization`-подобные направления.

Он записывает реальные ответы ISS в fixtures. Это полезный пример процесса
проверки схемы, но прямо противоречит нашей политике synthetic-only и потому не
может быть скопирован в репозиторий. Если появится право на локальный smoke
test, ответ должен оставаться вне Git и вне публичной документации.

Ссылка: [`scripts/fetch_iss_fixtures.py`](https://github.com/Ganter14/russian-bonds-agent/blob/master/scripts/fetch_iss_fixtures.py).

### `sithortodox/moex-bond-platform`

Сервисный клиент на Python с board groups, retry/backoff, `history`,
`marketdata` и простым преобразованием ISS-блоков. Он подтверждает, что для
массовой загрузки можно идти board-wide и передавать `date`/`start`, а не
делать по запросу на каждый выпуск.

Лицензия не заявлена. Пагинация допускает эвристический fallback по размеру
страницы, а объединение текущих данных дедуплицирует только по `SECID`; это
недостаточно для нашей board-aware модели.

Ссылка: [`backend/services/moex_client.py`](https://github.com/sithortodox/moex-bond-platform/blob/main/backend/services/moex_client.py).

### `l1mb0-hub/ofz-yield-curve`

Исследовательский notebook-проект по ОФЗ: history и график выплат используются
для расчёта доходности, Nelson–Siegel, duration, convexity и DV01. Он полезен
для будущего Gold-слоя и проверки финансовых соглашений.

Лицензия не заявлена, в репозитории присутствуют рыночные снимки/результаты;
ни код, ни данные не переносятся без отдельной проверки прав. Это не клиент и
не замена Bronze/Silver-контракту.

Ссылка: [`ofz-yield-curve`](https://github.com/l1mb0-hub/ofz-yield-curve).

## Реалистичный frontend-референс

Расширение [`raycast/extensions` → `moex-bonds`](https://github.com/raycast/extensions/tree/main/extensions/moex-bonds)
лицензировано MIT и содержит аккуратную прикладную логику:

- `toRows` преобразует compact ISS без изменения порядка полей;
- котировки батчатся кусками, чтобы не раздувать URL;
- `Promise.allSettled` различает частичный сбой и полный сбой;
- board выбирается по строке `marketdata`, а не по первой строке
  `securities`;
- ноль yield/duration трактуется как отсутствие значения, тогда как цена и
  объём остаются отдельными полями;
- при отсутствии текущей цены используется последняя history с явным
  источником.

Это полезно для будущей Quote-модели, но код TypeScript не решает наши задачи
TLS, raw bytes, Decimal и разрешения источника.

## Справочники полей и единиц

`Ruvad39/go-moex-iss` перечисляет candidate-поля в структурах `BondInfo`,
`BondData`, `BondHistory`: `PREVWAPPRICE`, `COUPONVALUE`, `ACCRUEDINT`,
`FACEVALUE`, `FACEUNIT`, `BID/OFFER`, `WAPRICE`, `VOLTODAY`, `VALTODAY`,
`YIELDCLOSE`, `YIELDTOOFFER` и другие.

Документ [`Kopylovvv/risk-metrics` — market-data-map](https://github.com/Kopylovvv/risk-metrics/blob/main/docs/market-data-map.md)
подробно обсуждает candidate-единицы: чистая цена в процентах номинала,
`ACCINT` в валюте номинала/расчётов, `VOLUME` в лотах, `VALUE` в валюте
расчётов, `DURATION` в днях, а также отдельные `history`, `yields` и
`bondization`.

Эти сведения принимаются только как гипотезы для source profile. В документе
нет лицензии на копирование реальных fixtures, и некоторые утверждения
основаны на live-снимках. Перед production-маппингом нужны официальный
описатель колонок и разрешённый образец ответа.

## Сравнение с нашим контрактом

| Риск в найденных клиентах | Как закрывает Bond Intelligence Lab |
|---|---|
| Прямой `requests.get` без разрешения источника | `SourcePermission` до открытия соединения |
| Redirect-following по умолчанию | Редиректы запрещены |
| `float`, `NaN` и неявное приведение чисел | JSON Decimal, конечные значения, строгий mapper |
| Пропуск страницы по `len(rows) < page_size` | Обязательный и проверяемый ISS cursor |
| Объединение только по `SECID` | Ключи сохраняют `SECID` + `BOARDID` + дату/время |
| Пустая история превращается в нули | `None` остаётся неизвестностью; ноль сохраняется как ноль |
| DataFrame заменяет сырой ответ | Bronze хранит исходные bytes |
| Неразграниченные retry и body | bounded timeout/retry/body limits в transport |
| Данные публикуются вместе с кодом | только synthetic fixtures, без market snapshots |

## Что можно взять в следующий implementation slice

1. Не добавлять обязательные зависимости и не копировать код клиентов.
2. Создать provider-neutral `SourceProfile` для трёх наборов:
   `securities`, `marketdata`, `history`.
3. В synthetic fixtures повторить board-wide history, две boards для одного
   `SECID`, отсутствующий bid/offer, нулевой `NUMTRADES`, `ACCINT` и cursor.
4. Сопоставить candidate-поля с текущими `BondInstrument` и
   `DailyMarketSession` только через явные unit/semantic flags.
5. Спроектировать отдельную Quote-модель; не помещать snapshot в дневную
   сессию.
6. После ответа MOEX проверить разрешение, задержку, retention, rate limit,
   schema и право на derived data. Только затем провести изолированный smoke
   test; реальные bytes не коммитить.

## Лицензии и итоговая рекомендация

Для прямого повторного использования кода приемлемо рассматривать только
проекты с явно заявленной совместимой лицензией, но даже MIT/Apache/Unlicense
не разрешают использование биржевых данных. Проекты без лицензии
(`AzzraelCode/moex-bonds`, `Ganter14/russian-bonds-agent`,
`sithortodox/moex-bond-platform`, `l1mb0-hub/ofz-yield-curve`) используем лишь
как ссылки на идеи и поля.

Итог: готового безопасного «скачать и подключить» решения не найдено. Самый
короткий путь — сохранить наш transport/parser, взять из `moexapi` семантику
bondization/ACCINT, из `apimoex` — форму ISS cursor, а board-aware поведение
реализовать по контракту и тестам нашего проекта.
