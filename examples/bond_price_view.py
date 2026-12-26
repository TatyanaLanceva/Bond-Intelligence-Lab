"""Self-contained, read-only view of the local bond price report."""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape

_STYLE = """
* { box-sizing:border-box }
body { background:#f2f5f8; color:#17324b; margin:0;
  font:15px/1.45 'Segoe UI',sans-serif; font-variant-numeric:tabular-nums }
main { max-width:1420px; margin:auto; padding:24px clamp(12px,3vw,48px) }
header,section { display:flex; flex-wrap:wrap; align-items:center; gap:8px 26px }
header { justify-content:space-between; color:#486077 }
h1 { margin:4px 0 15px; font-size:clamp(23px,3vw,32px); line-height:1.2 }
section { background:#123551; color:white; padding:12px 18px; border-radius:10px }
section b { font-size:21px; margin-right:6px; color:#89e6d3 }
p { color:#405970; margin:12px 0; font-size:14px }
.panel { overflow:auto; max-height:max(50vh,calc(100vh - 260px));
  border:1px solid #ccd7e0; border-radius:10px; background:white }
table { border-collapse:separate; border-spacing:0; width:100%; min-width:940px }
th,td { text-align:right; padding:8px 13px 3px; white-space:nowrap;
  vertical-align:top }
th:first-child,td:first-child { text-align:left }
thead th { background:#e3ebf2; position:sticky; top:0; z-index:2;
  padding:10px 13px; font-size:13px; border-bottom:1px solid #c8d4de }
tbody:hover,tbody:focus-within { background:#f0f8fa }
tbody th,thead th:first-child { position:sticky; left:0; background:#fff }
thead th:first-child { background:#e3ebf2; z-index:3 }
tbody th { z-index:1; border-right:1px solid #e3ebf2 }
small,summary { font-size:13px; color:#476076; font-weight:400 }
small { display:block }
.low { font-weight:700; color:#086554 }
.info { border-bottom:1px solid #dfe7ef; padding:0 13px 8px; white-space:normal }
summary { cursor:pointer; padding:2px 0 }
summary:hover { text-decoration:underline }
.notice { color:#93430e; font-weight:600 }
dl { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr));
  gap:12px; margin:8px 0; background:#edf3f7; border-radius:6px; padding:14px }
dt { color:#476076; font-size:13px }
dd { margin:0; overflow-wrap:anywhere }
.sessions { min-width:0; max-width:790px; margin:10px 0 15px }
.sessions caption { font-weight:600; text-align:left; padding:6px 0 }
.sessions td,.sessions th { padding:5px 9px; font-size:14px; position:static }
.sessions tr:nth-child(even) { background:#edf3f7 }
@media print {
  main { padding:0 }
  .panel { overflow:visible; max-height:none }
  table { min-width:0 }
  th,td,thead th,.info,small,summary { font-size:9pt; padding:3px }
  tbody { break-inside:avoid }
}
"""

_SNAPSHOT = {
    "MATCH": "Дата торгов совпадает",
    "DIFFERENT_DATE": "Снимок за другую дату",
    "UNDATED": "Дата торгов неизвестна",
    "NO_QUOTE": "Нет котировки",
    "INVALID_DATE": "Ошибка даты торгов",
    "FUTURE": "Дата в будущем",
}
_PREVIOUS = {
    "MATCH": "Дата совпала с историей",
    "MISSING": "Нет записи за PREVDATE",
    "CONFLICT": "Даты расходятся",
    "UNCONFIRMED": "Дата не подтверждена",
}
_SOURCE = {"history": "История", "marketdata": "В ходе торгов"}
_TRANSPORT = {
    "default_https": "Штатный HTTPS",
    "injected": "Внешний транспорт",
}


def _cell(value: object) -> str:
    return "н/д" if value is None else escape(str(value))


def _utc(value: str | None) -> str:
    if not value:
        return "н/д"
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        return "н/д"
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _history(sessions: list[dict]) -> str:
    if not sessions:
        return ""
    fields = ("trade_date", "low", "high", "close", "volume", "num_trades")
    rows = []
    for session in sessions:
        cells = "".join(f"<td>{_cell(session[key])}</td>" for key in fields)
        rows.append(f"<tr>{cells}</tr>")
    return f"""<table class="sessions">
<caption>Последние записи истории по дату отчёта включительно</caption>
<thead><tr><th>Торговая дата</th><th>LOW</th><th>HIGH</th>
<th>CLOSE</th><th>Объём</th><th>Сделок</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>"""


def _row(row: dict) -> str:
    def field(name: str) -> str:
        if name.endswith("_at"):
            return _utc(row.get(name))
        if name.endswith("_transport"):
            return _TRANSPORT.get(row.get(name), "Неизвестен")
        return _cell(row.get(name))

    snapshot = row["snapshot_status"]
    previous = row["previous_status"]
    status = _SNAPSHOT.get(snapshot, "Дата торгов не проверена")
    tone = "" if snapshot == "MATCH" else "notice"
    quotes = "".join(
        f'<td>{field(key)}<small class="notice">Только снимок</small></td>'
        if tone and row.get(key) is not None
        else f"<td>{field(key)}</td>"
        for key in ("last", "offer", "yield_pct")
    )
    source = _SOURCE.get(row.get("day_source"), "")
    prev_date = field("previous_date") if row.get("previous_date") else ""

    def day_cell(bound: str) -> str:
        day_key, snapshot_key = f"day_{bound}", f"snapshot_{bound}"
        caption = f"<small>{source}</small>" if bound == "low" else ""
        if row.get(day_key) is None and row.get(snapshot_key) is not None:
            caption = f'<small class="notice">В снимке {field(snapshot_key)}</small>'
        return field(day_key) + caption

    archive = ""
    if (
        previous in ("UNCONFIRMED", "MISSING")
        and row.get("previous_low") is None
        and row.get("earlier_date")
        and row.get("earlier_low") is not None
    ):
        archive = (
            f'<small class="notice">Архив за {field("earlier_date")} '
            f"· {field('earlier_low')}</small>"
        )
    warnings = row.get("warnings") or []
    notices = "".join(f"<li>{_cell(item)}</li>" for item in warnings)
    warning_list = f'<ul class="notice">{notices}</ul>' if notices else ""
    count = f" · Предупреждений {len(warnings)}" if warnings else ""
    details = (
        ("Снимок получен, UTC", "retrieved_at"),
        ("Возраст снимка, с", "snapshot_age_seconds"),
        ("История получена, UTC", "history_retrieved_at"),
        ("Единицы цены в истории", "price_unit"),
        ("Источник снимка", "quote_transport"),
        ("Источник истории", "history_transport"),
        ("Режим торгов, TRADINGSESSION", "trading_session"),
        ("Метка времени, TIME", "trade_time"),
        ("Время обновления, UPDATETIME", "update_time"),
        ("Время системы, SYSTIME", "system_time"),
        ("Минимум снимка, LOW", "snapshot_low"),
        ("Максимум снимка, HIGH", "snapshot_high"),
        ("Заявка на покупку, BID", "bid"),
        ("НКД, ACCRUEDINT", "accrued_interest"),
        ("Объём, VOLTODAY", "volume"),
        ("Максимум за PREVDATE", "previous_high"),
        ("Последняя запись до даты отчёта", "earlier_date"),
        ("Минимум этой записи", "earlier_low"),
        ("Максимум этой записи", "earlier_high"),
    )
    values = "".join(
        f"<div><dt>{label}</dt><dd>{field(key)}</dd></div>" for label, key in details
    )
    return f"""<tbody><tr>
<th scope="row">{field("secid")} <small>{field("boardid")}</small></th>
<td class="low">{day_cell("low")}</td><td>{day_cell("high")}</td>
<td>{field("previous_low")}<small>{prev_date}</small>{archive}</td>{quotes}
</tr><tr><td class="info" colspan="7"><details>
<summary><span class="{tone}">{status}</span> · TRADEDATE {field("trade_date")}
 · PREVDATE — {_PREVIOUS.get(previous, "Дата не проверена")}{count}
 · Подробности</summary>{warning_list}
{_history(row.get("recent_sessions", []))}<dl>{values}</dl>
</details></td></tr></tbody>"""


def render_html(report: dict) -> str:
    """Render a static report with no scripts, external resources or file access."""
    day = _cell(report["report_date"])
    rows = report["rows"]
    lows = sum(row.get("day_low") is not None for row in rows)
    previous = sum(row.get("previous_low") is not None for row in rows)
    body = "".join(map(_row, rows))
    if not body:
        body = '<tbody><tr><td colspan="7">Нет строк для отчёта.</td></tr></tbody>'
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none';
 form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Цены облигаций · {day}</title><style>{_STYLE}</style></head>
<body><main>
<header><strong>Bond Intelligence Lab</strong>
<span>Отчёт создан · {_utc(report["generated_at"])} UTC</span></header>
<h1>Цены облигаций за {day}</h1>
<section><span>Всего строк <b>{len(rows)}</b></span>
<span><b>{lows}</b> с минимумом за дату отчёта</span>
<span><b>{previous}</b> с минимумом за PREVDATE</span></section>
<p>Поиск по коду выпуска — Ctrl+F. Раскройте строку для проверки времени и НКД.
Задержка источника неизвестна. Снимок не гарантирует сделку по указанной цене.</p>
<div class="panel" tabindex="0" role="region" aria-label="Цены по выпускам">
<table><thead><tr>
<th>Выпуск<small>Доска</small></th>
<th>Минимум<small>LOW · {day}</small></th>
<th>Максимум<small>HIGH · {day}</small></th>
<th>Минимум по PREVDATE<small>LOW · история</small></th>
<th>Сделка<small>LAST · снимок</small></th>
<th>Продажа<small>OFFER · снимок</small></th>
<th>Доходность<small>YIELD · снимок</small></th>
</tr></thead>{body}</table></div>
<p>Значения в ходе торгов могут меняться до конца сессии.
Возраст снимка показывает время с момента его получения.
Цены и объёмы приведены в единицах источника. «н/д» означает отсутствие данных.</p>
<p>PREVDATE сверяется с историей. Последняя доступная запись до даты отчёта
может быть старше предыдущей торговой сессии.</p>
</main></body></html>"""
