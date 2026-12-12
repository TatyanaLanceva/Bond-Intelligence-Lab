# Офлайн-проверка сохранённых котировок

`examples/analyze_bond_archives.py` извлекает значения из уже сохранённых
локальных архивов. Сетевые соединения он не открывает.

Команда принимает summary-файлы, созданные `bond_data_collector.py`, затем:

- проверяет Bronze snapshot и разбирает таблицы `securities`, `marketdata` и
  `marketdata_yields`;
- выводит значения `SECID`, `BOARDID`, `LAST`, `BID`, `OFFER`, `YIELD` и
  `YIELDATPREVWAPRICE` отдельно по каждой таблице;
- проверяет количество Silver-сессий и выводит фактические первую и последнюю
  даты, а также количество ненулевых `close_price` и `volume`.

Пример для Windows `cmd.exe` (пути к архивам остаются локальными):

```bat
set "PYTHONPATH=src"
.venv\Scripts\python.exe examples\analyze_bond_archives.py --current-summary data\bronze\current_SU26207RMFS9.json --history-summary data\bronze\history_SU26207RMFS9_2024_2026.json
```

В результате печатается один JSON-объект. Числа ISS выводятся строками,
чтобы не терять точность `Decimal`; отсутствующие поля имеют значение `null`.
Скрипт не принимает URL, не вызывает transport и не изменяет архивы.
