"""Standalone, script-free HTML projection of a validated planning report."""

from datetime import date
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from html import escape

_CATEGORIES = {
    "coupon": "Купоны",
    "amortization": "Амортизация",
    "redemption": "Погашение",
}
_SOURCES = {
    "synthetic": "СИНТЕТИЧЕСКИЙ ПРИМЕР",
    "local": "Локальный сценарий",
    "izi": "IZI Invest · Локальная выгрузка",
}
_STYLE = """
*{box-sizing:border-box}
body{margin:0;color:#122f40;background:#f3f5f6;font:16px/1.5 system-ui,sans-serif;
 font-variant-numeric:tabular-nums}
main{width:min(1120px,93%);margin:36px auto}
header,.tabs,.legend{display:flex;flex-wrap:wrap;align-items:center;gap:12px}
header{justify-content:space-between;font-size:.84rem;font-weight:700}
mark{background:#ffedc8;color:#714000;border-radius:4px;padding:4px 10px}
h1{font-size:clamp(1.7rem,5vw,2.7rem);line-height:1.15;letter-spacing:-.03em;
 margin:28px 0 8px}
p,small,th,.legend{color:#486074}
p{margin:0 0 18px}
input{position:absolute;opacity:0;width:1px;height:1px}
label,summary{cursor:pointer;font-weight:650}
label{background:white;border:1px solid #becdd6;border-radius:8px;
 padding:6px 20px;overflow-wrap:anywhere}
input:checked+label{background:#122f40;color:white;border-color:#122f40}
input:focus-visible+label,summary:focus-visible{outline:3px solid #3574c6;
 outline-offset:3px}
section{display:none;order:1;width:100%;min-width:0}
input:checked+label+section{display:block}
.cards,.month,.legend{display:grid;gap:12px}
.cards{grid-template-columns:repeat(4,minmax(0,1fr))}
.cards>div,article,details{background:#fff;border:1px solid #dae2e7;
 border-radius:12px;padding:clamp(12px,2vw,24px)}
.cards>div:first-child{background:#122f40;color:#fff}
.cards strong{display:block;overflow-wrap:anywhere;font-size:clamp(1rem,2vw,1.45rem)}
article,details{margin-top:16px}
h2,summary{font-size:1.15rem;margin:0 0 8px;overflow-wrap:anywhere}
footer{margin-top:20px}
details:not([open]) summary{margin:0}
.month,.legend{grid-template-columns:5em minmax(100px,2fr) repeat(4,minmax(0,1fr));
 text-align:right;align-items:center;font-size:.93rem}
.month{padding:10px 0;border-top:1px solid #e1e8ec}
.month>b,.legend>b{text-align:left}
.month>span{overflow-wrap:anywhere}
.legend{margin:18px 0 8px}
.legend span{border-bottom:3px solid var(--tone)}
.month small{position:absolute;width:1px;height:1px;overflow:hidden}
.coupon{--tone:#007b72}
.amortization{--tone:#c27717}
.redemption{--tone:#4a64b9}
.bar{background:#edf1f4;border-radius:3px;display:flex;overflow:hidden;height:14px}
.bar i{background:var(--tone)}
.scroll{overflow:auto}
table{width:100%;text-align:right;border-collapse:collapse;font-size:.93rem}
td,th{padding:10px 9px;border-bottom:1px solid #e1e8ec}
td{white-space:nowrap}
td:first-child,th:first-child{text-align:left}
@media(max-width:850px){
 .cards{grid-template-columns:repeat(2,minmax(0,1fr))}
 .legend{display:none}
 .month{grid-template-columns:repeat(3,minmax(0,1fr));gap:7px;text-align:left}
 .bar{grid-row:2;grid-column:1/-1}
 .month strong{grid-row:1;grid-column:2/-1;text-align:right}
 .month small{position:static;display:block;width:fit-content;height:auto;
 margin-bottom:3px;border-bottom:3px solid var(--tone)}
 .month strong:before{content:"Всего ";font-weight:400}
 table,tbody,tr{display:block}
 thead{position:absolute;width:1px;height:1px;overflow:hidden}
 tr{border-top:1px solid #becdd6;padding:10px 0}
 td{border:0;display:flex;justify-content:space-between;gap:12px;
 white-space:normal;overflow-wrap:anywhere;padding:2px 0}
 td:before{content:attr(data-title);text-align:left;color:#486074}
}
@media(max-width:420px){.cards,.month{font-size:.84rem}}
@media print{
 main{width:100%;margin:0}
 section{display:block;break-before:page}
 section:first-of-type{break-before:auto}
 label,input{display:none}
 .cards>div:first-child{color:#122f40;background:white}
 .month,tr{break-inside:avoid}
}
"""


def _number(value: str | int | Decimal) -> str:
    amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError("Non-finite dashboard value")
    return f"{amount:,.2f}".replace(",", "\u202f").replace(".", ",")


def _date(value: str) -> str:
    day = date.fromisoformat(value)
    return f"{day.day:02}.{day.month:02}.{day.year:04}"


def _calendar(months: list[dict]) -> str:
    """Scale all stacked bars within one currency to its largest gross inflow."""
    rows = [[Decimal(row[key]) for key in _CATEGORIES] for row in months]
    peak = max(map(sum, rows))
    labels = "".join(
        f'<span class="{key}">{name}</span>' for key, name in _CATEGORIES.items()
    )
    lines = [
        f'<div class="legend"><b>Месяц</b><b>Поступления</b>{labels}'
        "<strong>Всего</strong></div>"
    ]
    for month, values in zip(months, rows, strict=True):
        bars, amounts = [], []
        for (key, name), amount in zip(_CATEGORIES.items(), values, strict=True):
            width = 100 * amount / peak if peak else Decimal(0)
            bars.append(f'<i class="{key}" style="width:{width:.4f}%"></i>')
            amounts.append(
                f'<span class="{key}"><small>{name}</small>{_number(amount)}</span>'
            )
        lines.append(
            f'<div class="month"><b>{escape(month["month"])}</b>'
            f'<div class="bar" aria-hidden="true">{"".join(bars)}</div>'
            f"{''.join(amounts)}<strong>{_number(sum(values))}</strong></div>"
        )
    return "".join(lines)


def _table(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    head = "".join(f'<th scope="col">{title}</th>' for title in headers)
    body = []
    for row in rows:
        cells = "".join(
            f'<td data-title="{title}">{escape(value)}</td>'
            for title, value in zip(headers, row, strict=True)
        )
        body.append(f"<tr>{cells}</tr>")
    return (
        '<div class="scroll" tabindex="0"><table><thead>'
        f"<tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def _risk_panel(group: dict, shock: int) -> str:
    positions = _table(
        (
            "Выпуск",
            "Штук",
            "Погашение",
            "Доля, %",
            "Доходность, %",
            "Мод. дюрация, лет",
            "Выпуклость",
            "С НКД",
            "После шока",
        ),
        [
            (
                p["secid"],
                str(p["quantity"]),
                _date(p["maturity"]),
                _number(p["weight_pct"]),
                _number(p["yield_pct"]),
                _number(p["modified_duration"]),
                _number(p["convexity"]),
                _number(p["dirty_value"]),
                _number(p["shocked_value"]),
            )
            for p in group["positions"]
        ],
    )
    return f"""
<details open>
<summary>Процентный риск по выпускам</summary>
<p>При росте доходности каждого выпуска на <b>+{escape(str(shock))} б. п.</b>
расчётная стоимость составит <b>{_number(group["shocked_value"])}
{escape(group["currency"])}</b>.
Доли рассчитаны внутри валюты. Доходность указана к погашению.</p>
{positions}
</details>
"""


def _izi_panel(group: dict) -> str:
    def value(number: str | None) -> str:
        return "—" if number is None else number.replace(".", ",")

    positions = _table(
        (
            "Выпуск",
            "Погашение",
            "Цена карточки, %",
            "На дату запроса, %",
            "Доходность IZI, %",
            "Точек истории",
        ),
        [
            (
                p["secid"],
                _date(p["maturity"]),
                value(p["card_price_pct"]),
                value(p["price_at_date_pct"]),
                value(p["provider_ytm_pct"]),
                str(p["observation_count"]),
            )
            for p in group["positions"]
        ],
    )
    panel = f"""
<details open><summary>Данные IZI по выпускам</summary>
<p>Цена указана в процентах от номинала. Время последней сделки неизвестно.
Доходность к погашению взята из карточки. Полная цена без НКД не вычисляется.
Прочерк означает отсутствие данных.</p>{positions}</details>"""
    scores = []
    for pos in group["positions"]:
        if "backtest" not in pos:
            continue
        test = pos["backtest"]
        for key, label in (("validation", "Проверка"), ("test", "Тест")):
            period = test[key]
            scores.append(
                (
                    pos["secid"],
                    label,
                    _date(str(period["first_target_date"])),
                    _date(str(period["last_target_date"])),
                    str(period["pair_count"]),
                    f"{Decimal(period['naive_mae']):.4f}".replace(".", ","),
                    f"{Decimal(period['mean_change_mae']):.4f}".replace(".", ","),
                )
            )
    if scores:
        panel += """
<details open><summary>Ошибка прогноза следующей цены</summary>
<p>Средняя абсолютная ошибка в процентных пунктах номинала.
Чем она меньше, тем точнее прогноз. Интервалы между наблюдениями могут
различаться. Модель использует среднее изменение на обучающем периоде.</p>"""
        panel += (
            _table(
                ("Выпуск", "Период", "С", "По", "Пар", "Без изменения", "Модель"),
                scores,
            )
            + "</details>"
        )
    return panel


def _currency_panel(index: int, group: dict, report: dict) -> str:
    unit = escape(group["currency"])
    izi = report["kind"] == "izi"
    title = "Сценарий" if izi else "Портфель"
    first = (
        f"<div>Выпусков<strong>{len(group['positions'])}</strong></div>"
        if izi
        else f"<div>С НКД<strong>{_number(group['dirty_value'])}</strong></div>"
    )
    cards = first + "".join(
        f"<div>{name}<strong>{_number(group[key])}</strong></div>"
        for key, name in _CATEGORIES.items()
    )
    details = _izi_panel(group) if izi else _risk_panel(group, report["shock_bps"])
    years = ""
    if group.get("years"):
        totals = _table(
            ("Год", *_CATEGORIES.values(), "Всего"),
            [
                (
                    row["year"],
                    *(_number(row[k]) for k in _CATEGORIES),
                    _number(sum(Decimal(row[k]) for k in _CATEGORIES)),
                )
                for row in group["years"]
            ],
        )
        years = f"<details open><summary>По годам · {unit}</summary>{totals}</details>"
    payments = _table(
        ("Дата", "Выпуск", "Вид выплаты", "Сумма"),
        [
            (
                _date(p["date"]),
                p["secid"],
                _CATEGORIES[p["category"]],
                _number(p["amount"]),
            )
            for p in group["payments"]
        ],
    )
    return f"""
<input type="radio" name="currency" id="c{index}" aria-controls="panel{index}"
 {"checked" if index == 0 else ""}>
<label for="c{index}">{unit}</label>
<section id="panel{index}">
<h2>{title} в {unit}</h2>
<div class="cards">{cards}</div>
{details if izi else ""}
{years}
<article>
<h2>Календарь выплат</h2>
<p>Показаны только месяцы с запланированными выплатами.
Амортизация и погашение возвращают капитал.</p>
{_calendar(group["months"])}
</article>
{"" if izi else details}
<details><summary>Все выплаты по датам · {unit}</summary>{payments}</details>
</section>
"""


def render_dashboard(report: dict) -> str:
    """Render a trusted report schema, escaping data and never fetching assets."""
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        panels = "".join(
            _currency_panel(i, group, report)
            for i, group in enumerate(report["currencies"])
        )
    if report["kind"] == "izi":
        caption = (
            "По одной бумаге каждого выпуска"
            f" · Выгрузка {_date(report['retrieved_at'][:10])}"
            f" · Дата запроса {_date(report['request_date'])}"
        )
    else:
        caption = f"Дата расчётов {_date(report['settlement'])}"
    label = _SOURCES["synthetic" if report.get("synthetic") else report["kind"]]
    return f"""<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none';
 form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>План выплат · Bond Intelligence Lab</title>
<style>{_STYLE}</style></head>
<body><main>
<header>Bond Intelligence Lab <mark>{label}</mark></header>
<h1>План выплат по облигациям</h1>
<p>{caption} · До налогов и комиссий</p>
<div class="tabs">{panels}</div>
<footer><p><small>Суммы округлены до двух знаков. Сценарий предполагает
исполнение всех выплат. Он не прогнозирует прибыль.</small></p></footer>
</main></body></html>"""
