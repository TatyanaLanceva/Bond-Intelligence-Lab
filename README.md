# Bond Intelligence Lab

A Python-based research and analytics platform for fixed-income investments, portfolio construction, and quantitative financial analysis.

## Project Objectives

- Fixed-income market research
- Bond valuation and yield calculations
- Credit risk and issuer analysis
- Portfolio construction and optimization
- Cash flow and coupon forecasting
- Interest rate sensitivity analysis
- Scenario analysis and stress testing
- Data-driven investment research

## Planned Analytical Modules

- Bond Screener
- Yield Curve Analysis
- Credit Spread Analysis
- Duration and Convexity
- Cash Flow Modeling
- Portfolio Optimization
- Portfolio Risk Management
- Liquidity Analysis
- Backtesting
- Machine Learning
- Monte Carlo Simulation

## Technology Stack

Planned technologies:

- Python 3.11
- Pandas / Polars
- NumPy / SciPy
- DuckDB
- Apache Parquet
- Scikit-learn
- Streamlit
- Plotly
- Pytest
- Git and GitHub

## Data Architecture

The planned data architecture consists of three layers:

- Bronze: raw source data
- Silver: validated and normalized data
- Gold: analytical datasets and financial metrics

Data collection and usage must comply with the applicable source terms and licensing requirements.

## Design Principles

- Modular architecture
- Reproducible research
- Transparent financial calculations
- Data quality and provenance
- Automated testing
- Configurable investment policies
- Separation of code and private data
- Prevention of look-ahead bias and data leakage
- Human oversight of investment decisions

## Privacy and Security

This public repository is intended for reusable source code, documentation, and
synthetic fixtures. Authorized live collection is an explicitly gated local
operation; live responses and private financial data are not committed here.

Personal investment policies, portfolio holdings, transaction records, credentials, and private financial datasets must remain outside the public repository.

## Development Roadmap

- [x] Local development environment
- [x] Python virtual environment
- [x] GitHub repository
- [x] Basic repository privacy safeguards
- [x] Project structure
- [x] Automated testing framework
- [ ] Data ingestion and validation
- [ ] Fixed-income calculation engine
- [ ] Portfolio analytics
- [ ] Risk management
- [ ] Interactive dashboard
- [ ] Quantitative research and backtesting
- [ ] Machine learning experiments

## Project Status

В [руководстве по планированию](docs/BOND_PLANNING.md) собраны команды
для семи направлений дорожной карты. Доступны локальная проверка выгрузки
IZI, календарь выплат, оценка фиксированных потоков, агрегация по валютам,
процентный риск, автономный HTML и сравнение двух прогнозов цены.
В руководстве указаны границы каждого этапа. Чекбоксы выше относятся к полным
модулям, включая задачи за пределами этого первого сценария.

[Календарь портфеля IZI](docs/IZI_PORTFOLIO.md) использует фактическое
количество бумаг и НКД. Он сверяет части выгрузки событий с итогами
портфеля и графиками выпусков, показывает расхождения и распределение
поступлений. Для просмотра выпусков вне портфеля достаточно карточек.

Sprint 01.3 Complete: Quality gate passed. 9 automated tests implemented. Ruff and Pytest configured. Editable install verified.

**Sprint 02.1 Complete:** Financial Mathematics module finalized. 210 automated tests passed. Ruff and Pytest configured. Editable install verified.

**Sprint 03.1B Complete:** ISS parsing, guarded HTTPS transport, offline
pagination, Bronze storage, Bronze-to-Silver mapping, Silver quality profiling
and atomic local Silver storage are implemented. The MOEX ISS adapter supports
an explicitly confirmed manual history and current-quote probe; public tests
and CI remain offline.

The local Bronze/Silver orchestration example is documented in
[BOND_DATA_COLLECTOR.md](docs/BOND_DATA_COLLECTOR.md).
The current-quote Bronze format is documented in
[ISS_QUOTE_BRONZE_STORAGE.md](docs/ISS_QUOTE_BRONZE_STORAGE.md).

Current-quote orchestration also supports an explicitly confirmed local Bronze
snapshot. The exact response bytes are stored in an immutable `response.bin`
archive; no unapproved intraday-to-Silver mapping is performed.

An explicitly confirmed, bounded reference probe can list candidate bond SECIDs
from the MOEX `securities` block. It does not infer activity or financial
semantics; see [MOEX_REFERENCE_DISCOVERY.md](docs/MOEX_REFERENCE_DISCOVERY.md).

The [offline bond report](docs/OFFLINE_ARCHIVE_ANALYSIS.md) checks current
quotes and replays Bronze history against Silver. Use `--format brief` for
a local summary or repeat `--pair` for multiple instruments. The report
distinguishes recorded transport settings from unknown legacy origins.

**Sprint 03.1C Initial Slice:** A deterministic Gold activity projection is
implemented for normalized Silver datasets. It reports observation and trading
status counts without filling missing values, mixing units or assigning an
investment score. The latest-session projection preserves missing values
on the last observed date for each security and board.

**Sprint 03.1B.4 Offline quote slice:** A board-aware synthetic ISS quote mapper
and immutable `BondQuoteSnapshot` are implemented. They align
`securities`/`marketdata`/`marketdata_yields` by `SECID` + `BOARDID`, preserve
unknowns and explicit zeroes, and never enable network access. Real source
permission, current provider schema and live collection remain unconfirmed.

**Sprint 03.1B.5 Offline bondization slice:** Synthetic `coupons`,
`amortizations` and `offers` can be mapped into immutable schedule events with
duplicate-page suppression, explicit `0000-00-00` offer-date handling and
optional amortization-total checks. No provider calls or real market fixtures
are included.

**IZI Invest.** В дополнение к профилю одиночной карточки поддерживается
локальная выгрузка `get_paper` с несколькими облигациями, наблюдениями цен и
будущими выплатами. Команда не подключается к счёту и не отправляет запросов.
Подробнее в [описании источника](docs/IZI_PAPER_SOURCE.md).

Implemented financial functions:
- CashFlow: Cash flow modeling with dated transactions
- DF: Discount factor calculation
- PV: Present value calculation
- FV: Future value calculation
- NPV: Net present value
- XNPV: Net present value with specific dates
- XIRR: Internal rate of return with specific dates

Calculation conventions:
- Actual/365 Fixed day count basis
- Decimal context independence: all calculations use Python's `Decimal` type for exact monetary arithmetic

Known limitations:
- Portfolio XIRR with repeated payments is not yet supported
- Full fixed-income calculation engine not yet implemented

## Disclaimer

This project is intended for educational and analytical purposes. It does not constitute investment advice or guarantee investment performance.

## Additional local research tools

[Локальный справочник](docs/BOND_MARKET_CATALOG.md) объединяет переданные
страницы MOEX и карточки IZI по выпускам. Он показывает наличие карточек,
сверяет ISIN и сохраняет версии отчёта в SQLite.

[Рыночная выгрузка](docs/MARKET_EXPORT.md) проверяет покрытие списка
наблюдения по пяти сессиям и готовит локальный пакет CSV с манифестом.
Пакет подходит для ручной передачи на закрытый Google Диск.
Команда очистки показывает предварительный список по сроку хранения.

The [bond price monitor](docs/BOND_PRICE_MONITOR.md) reads verified local
archives, displays dated LOW/HIGH and checks PREVDATE against history.
An explicitly confirmed single-bond refresh can collect 14 calendar days
and a quote. Board collection also retains the provider's session limits.
The report does not determine an executable order price.
