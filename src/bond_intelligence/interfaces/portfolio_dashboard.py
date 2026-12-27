"""Private, self-contained view of matched IZI portfolio payments."""

from decimal import Decimal, localcontext
from html import escape

from bond_intelligence.domain.financial_math import _calculation_context

from .planning_dashboard import _CATEGORIES, _STYLE, _calendar, _date, _number, _table

_EXTRA_STYLE = """
p,li,header,.cards>div{overflow-wrap:anywhere}
article.review{background:#fff8e9;border-color:#e6c891}
.review h2{color:#714000}
ul{padding-left:1.25rem;margin:0}
li+li{margin-top:5px}
article p:last-child{margin-bottom:0}
details>details{border:none;border-top:1px solid #dae2e7;border-radius:0;
 padding:12px 0 0}
details>details summary{font-size:1rem}
"""


def _text(value: object) -> str:
    return escape(str(value))


def _coverage(report: dict) -> str:
    warnings = []
    conflicts = sum(
        len(p.get("inconsistent_face_dates", ())) for p in report["positions"]
    )
    if conflicts:
        warnings.append(
            f"Строк с расхождением остатка номинала в карточке — {conflicts}. "
            "В расчёте используются только явные суммы выплат."
        )
    unknown = report["undetermined_coupons"]
    if unknown:
        warnings.append(
            f"Купонов с нулевой или неизвестной суммой — {_text(unknown)}. "
            "Проверьте условия выпусков перед планированием дохода."
        )
    unmatched = report["unmatched_principal"]
    if Decimal(unmatched):
        warnings.append(
            f"В графике нет подтверждённого возврата {_number(unmatched)} "
            "из текущего номинала. Эта сумма не включена в поступления."
        )
    coupons = report["excluded_coupons"]
    principal = report["excluded_principal"]
    if Decimal(coupons) or Decimal(principal):
        warnings.append(
            "Только в карточках выпусков указаны дополнительные купоны "
            f"на {_number(coupons)} и возврат капитала на {_number(principal)}. "
            "Они исключены из итогов. Не прибавляйте этот капитал к расхождению "
            "по номиналу."
        )
    if report["different_dates"]:
        warnings.append(
            f"Даты расходятся у {_text(report['different_dates'])} событий. "
            "В календаре использованы даты из карточек. "
            f"В соседнем месяце — {_text(report.get('different_months', '—'))}."
        )
    notes = "".join(f"<li>{line}</li>" for line in warnings)
    return f"""
<article class="{"review" if warnings else ""}">
<h2>Сверка с карточками выпусков</h2>
<p>Событий в портфеле — {_text(report["event_count"])}. Учитываются только
однозначные совпадения с разницей дат до одного дня. График может измениться.</p>
{f"<ul>{notes}</ul>" if notes else ""}
</article>"""


def _scenario(data: dict | None) -> str:
    if data is None:
        return ""
    dated = "coupon_tax_pct" not in data
    fields = ("gross_coupon", "tax", "fee", "net_coupon", "goal", "gap", "capital")
    if dated:
        fields += ("reserve",)
    rows = [
        (row["month"], *(_number(row[k]) for k in fields)) for row in data["months"]
    ]
    rows.append(("Итого", *(_number(data["totals"][k]) for k in fields)))
    table = _table(
        (
            "Месяц",
            "Купоны",
            "Удержание",
            "Комиссия",
            "Остаток",
            "Цель",
            "Разница",
            "Капитал",
            *(("В резерв",) if dated else ()),
        ),
        rows,
    )
    if dated:
        terms = (
            "Удержания и комиссии отнесены к указанным датам. Пополнение "
            "резерва показано отдельно и не уменьшает сумму купонов повторно."
        )
    else:
        rate = _text(data["coupon_tax_pct"]).replace(".", ",")
        terms = (
            f"Условное удержание с купонов за месяц — {rate} %. "
            f"Ежемесячная комиссия — {_number(data['monthly_fee'])}."
        )
    period = f"{_text(data['start_month'])} — {_text(data['end_month'])}"
    return f"""
<details open>
<summary>Сценарий дохода · {period}</summary>
<p>{terms} Ежемесячная цель — {_number(data["monthly_goal"])}.
Особенности ИИС и фактические налоги не моделируются.</p>
<p>Остаток купонов за период после удержаний и комиссий —
<strong>{_number(data["totals"]["net_coupon"])}</strong>.
Разница с целью — <strong>{_number(data["totals"]["gap"])}</strong>.
Отрицательное значение показывает дефицит. Возврат капитала цель не покрывает.</p>
<details><summary>Сравнение с целью по месяцам</summary>{table}</details>
</details>"""


def _distribution(data: dict | None) -> str:
    if not data:
        return ""

    def share(value):
        return _number(value) if value is not None else "—"

    years = _table(
        ("Год", "Купоны", "В среднем за месяц", "Возврат номинала", "Доля, %"),
        [
            (
                y["year"],
                _number(y["coupon"]),
                _number(y["monthly_mean"]),
                _number(y["principal"]),
                share(y["share_pct"]),
            )
            for y in data["years"]
        ],
    )
    blocks = []
    for year in data["years"]:
        months = _table(
            ("Месяц", "Купоны", "Доля за год, %", "Отклонение от среднего"),
            [
                (
                    r["month"],
                    _number(r["coupon"]),
                    share(r["share_pct"]),
                    _number(r["vs_mean"]),
                )
                for r in year["months"]
            ],
        )
        blocks.append(
            f"<details><summary>Купоны · {_text(year['year'])}</summary>"
            f"{months}</details>"
        )
    return f"""
<details open><summary>Равномерность поступлений</summary>
<p>Ориентир на год — {_number(data["equal_year_pct"])} % возврата капитала
в выбранном периоде. На месяц — {_number(data["equal_month_pct"])} % купонов
соответствующего года. Нули означают отсутствие известных положительных сумм.</p>
{years}{"".join(blocks)}</details>"""


def _schedule(calendar: dict) -> str:
    if not calendar["months"]:
        return "<article><h2>Нет сопоставленных выплат</h2></article>"
    years = _table(
        ("Год", *_CATEGORIES.values(), "Всего"),
        [
            (
                row["year"],
                *(_number(row[k]) for k in _CATEGORIES),
                _number(sum(Decimal(row[k]) for k in _CATEGORIES)),
            )
            for row in calendar["years"]
        ],
    )
    payments = _table(
        ("Дата карточки", "Дата портфеля", "Выпуск", "Вид выплаты", "Сумма"),
        [
            (
                _date(row["date"]),
                _date(row["portfolio_date"]) if "portfolio_date" in row else "—",
                row["secid"],
                _CATEGORIES[row["category"]],
                _number(row["amount"]),
            )
            for row in calendar["payments"]
        ],
    )
    return f"""
<details open><summary>Поступления по годам</summary>
<p>Амортизация и погашение возвращают капитал.</p>
{years}</details>
<details><summary>Поступления по месяцам</summary>
<p>Показаны только месяцы с сопоставленными выплатами.</p>
{_calendar(calendar["months"])}</details>
<details><summary>Все выплаты по датам</summary>{payments}</details>"""


def _positions(rows: list[dict]) -> str:
    table = _table(
        (
            "Выпуск",
            "Штук",
            "Погашение",
            "С НКД",
            "НКД",
            "Номинал без графика",
            "Купоны без суммы",
            "События вне расчёта",
        ),
        [
            (
                row["secid"],
                str(row["quantity"]),
                _date(row["maturity"]),
                _number(row["dirty_value"]),
                _number(row["accrued"]),
                _number(row["unmatched_principal"]),
                str(row["undetermined_coupons"]),
                str(row["excluded_events"]),
            )
            for row in rows
        ],
    )
    title = "Позиции и расхождения по выпускам"
    return f"<details><summary>{title}</summary>{table}</details>"


def render_portfolio(report: dict) -> str:
    """Render a validated single-currency report without external assets."""
    with localcontext(_calculation_context(80)):
        calendar = report["calendar"]
        cards = "".join(
            f"<div>{name}<strong>{_number(calendar[key])}</strong></div>"
            for key, name in _CATEGORIES.items()
        )
        label = (
            "СИНТЕТИЧЕСКИЙ ПРИМЕР"
            if report["synthetic"]
            else "IZI Invest · Личные данные"
        )
        return f"""<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none';
 form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Календарь портфеля · Bond Intelligence Lab</title>
<style>{_STYLE}{_EXTRA_STYLE}</style></head>
<body><main>
<header>Bond Intelligence Lab <mark>{label}</mark></header>
<h1>Календарь облигаций портфеля</h1>
<p>На {_date(report["as_of"])} · Выпусков — {_text(report["position_count"])} ·
Бумаг — {_text(report["units"])} · Все суммы в {_text(report["currency"])}</p>
<div class="cards">
<div>Стоимость с НКД<strong>{_number(report["dirty_value"])}</strong></div>
{cards}</div>
<p>Накопленный купонный доход (НКД) — {_number(report["accrued"])}.
Текущий номинал — {_number(report["outstanding"])}.
Выплаты указаны за весь доступный срок до налогов и комиссий.</p>
{_coverage(report)}
{_distribution(report.get("distribution"))}
{_scenario(report["scenario"])}
{_schedule(calendar)}
{_positions(report["positions"])}
<footer><small>Суммы округлены до двух знаков. Выплаты не гарантированы.
Храните этот файл локально.</small></footer>
</main></body></html>"""
