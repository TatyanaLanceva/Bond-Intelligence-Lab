"""Print a verified offline report from local collector summaries."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from typing import Any

from bond_intelligence.application.bond_archive_report import analyze_archives
from bond_intelligence.infrastructure.market_data.moex_iss_audit import (
    ArchiveAnalysisError,
)


def _cell(value: Any) -> str:
    if value is None:
        return "н/д"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)[1:-1]
    return str(value)


def _source(section: dict[str, Any]) -> str:
    transport = {
        "default_https": "штатный HTTPS",
        "injected": "внешний транспорт",
        "unknown": "транспорт неизвестен",
    }
    origin = {
        "manifest": "URL в архиве",
        "summary": "URL только в сводке",
        "not_recorded": "URL не записан",
    }
    return f"{transport[section['transport']]}, {origin[section['endpoint_source']]}"


def _brief(report: dict[str, Any]) -> str:
    current, history = report["current"], report["history"]
    quote, bond = current["marketdata"], current["securities"]
    last = history["latest_session"] or {}
    return "\n".join(
        (
            f"{current['secid']} / {current['boardid']}",
            f"  Снимок получен {current['retrieved_at']}  [{_source(current)}]",
            f"  LAST {_cell(quote['LAST'])}   BID {_cell(quote['BID'])}   "
            f"OFFER {_cell(quote['OFFER'])}   YIELD {_cell(quote['YIELD'])}",
            f"  Номинал {_cell(bond['FACEVALUE'])} {_cell(bond['FACEUNIT'])}   "
            f"НКД {_cell(bond['ACCRUEDINT'])}",
            f"  Дата купона {_cell(bond['NEXTCOUPON'])}   "
            f"COUPONVALUE {_cell(bond['COUPONVALUE'])}   "
            f"Погашение {_cell(bond['MATDATE'])}",
            f"  История получена {history['retrieved_at']}  [{_source(history)}]",
            f"  Сессий {history['session_count']}   "
            f"{_cell(history['first_trade_date'])} - "
            f"{_cell(history['last_trade_date'])}",
            f"  Последняя сессия   CLOSE {_cell(last.get('close_price'))}   "
            f"VOLUME {_cell(last.get('volume'))}   "
            f"ACCINT {_cell(last.get('accrued_interest'))}",
            f"  Пропуски   CLOSE {history['missing_close_price']}   "
            f"VOLUME {history['missing_volume']}",
        )
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze local MOEX Bronze/Silver archives without network access."
    )
    parser.add_argument("--current-summary")
    parser.add_argument("--history-summary")
    parser.add_argument(
        "--pair",
        nargs=2,
        action="append",
        metavar=("CURRENT", "HISTORY"),
        help="repeat for a watchlist of local summary file pairs",
    )
    parser.add_argument("--bronze-root", default="data/bronze")
    parser.add_argument("--silver-root", default="data/silver")
    parser.add_argument("--format", choices=("json", "brief"), default="json")
    args = parser.parse_args(argv)
    if args.pair:
        if args.current_summary or args.history_summary:
            parser.error("use --pair separately from individual summary flags")
        pairs = args.pair
    elif args.current_summary and args.history_summary:
        pairs = [(args.current_summary, args.history_summary)]
    else:
        parser.error("provide both summary flags or at least one --pair")

    reports = {}
    for index, (current, history) in enumerate(pairs, start=1):
        try:
            report = analyze_archives(
                current_summary_path=current,
                history_summary_path=history,
                bronze_root=args.bronze_root,
                silver_root=args.silver_root,
            )
        except ArchiveAnalysisError as exc:
            parser.error(f"pair {index}: {exc}")
        except FileNotFoundError:
            parser.error(f"pair {index}: missing archive, check roots and snapshot IDs")
        except (ValueError, OSError) as exc:
            parser.error(
                f"pair {index}: invalid input or archive ({type(exc).__name__})"
            )
        key = report["current"]["secid"], report["current"]["boardid"]
        if key in reports:
            parser.error(f"pair {index}: duplicate security and board")
        reports[key] = report

    ordered = [reports[key] for key in sorted(reports)]
    if args.format == "brief":
        print("\n\n".join(map(_brief, ordered)))
        print(
            "\nн/д = нет данных. Время получения указано в UTC. "
            "Единицы и задержка источника требуют проверки."
        )
    else:
        print(json.dumps(ordered if args.pair else ordered[0], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
