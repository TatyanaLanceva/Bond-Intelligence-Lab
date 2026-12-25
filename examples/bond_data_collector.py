"""Local Bronze/Silver orchestration example for MOEX ISS bond data.

This example deliberately contains no credentials, portfolio defaults or live
network call at import time.  The collector composes the existing transport,
pagination, Bronze and Silver contracts; it does not recreate their history
formats.  Current quotes are stored as separate exact Bronze responses because
they are not daily sessions.  Run it only after confirming the provider terms
for the selected endpoint.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from os import PathLike
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from typing import Any
from zlib import error as ZlibError

from bond_intelligence.domain.daily_market_session import PriceUnit, VolumeUnit
from bond_intelligence.domain.source_metadata import SourceMetadata
from bond_intelligence.infrastructure.market_data.iss_bronze import (
    load_snapshot,
    save_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_collector import (
    CollectionLimits,
    collect_pages,
)
from bond_intelligence.infrastructure.market_data.iss_http_transport import (
    HttpPolicy,
    SourcePermission,
)
from bond_intelligence.infrastructure.market_data.iss_mapper import MappingContext
from bond_intelligence.infrastructure.market_data.iss_parser import _decode_json
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    save_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_silver import (
    map_bronze_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    save_silver_dataset,
)
from bond_intelligence.infrastructure.market_data.moex_iss_audit import (
    collection_provenance,
    validate_history,
    validate_quote,
)
from bond_intelligence.infrastructure.market_data.moex_iss_quote import (
    MoexIssCurrentQuoteService,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
    MoexIssTransport,
)

_LIVE_CONFIRMATION = "I_UNDERSTAND_MOEX_LIVE_REQUESTS"
_EVIDENCE_ENV = "MOEX_ISS_PERMISSION_EVIDENCE"
_KEY_COLUMNS = ("SECID", "BOARDID", "TRADEDATE")
_TransportFactory = Callable[[str, SourcePermission, HttpPolicy], Any]


def _prepare_transport(
    endpoint: str,
    permission: SourcePermission,
    policy: HttpPolicy,
    factory: _TransportFactory | None,
    mapping: dict[str, object] | None = None,
) -> tuple[Any, str]:
    """Keep the transport selection and its archive label together."""
    provenance = collection_provenance(
        endpoint, injected=factory is not None, mapping=mapping
    )
    if factory is None:
        transport = MoexIssTransport(endpoint, permission=permission, policy=policy)
    else:
        transport = factory(endpoint, permission, policy)
    return transport, provenance


def _nonblank(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be a nonblank string without surrounding spaces")
    return value


def _positive_int(value: str) -> int:
    try:
        result = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a positive integer") from exc
    if result <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return result


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD") from exc


@dataclass(frozen=True, slots=True)
class BondCollectionRequest:
    """One validated history request; no portfolio data is embedded in code."""

    secid: str
    boardid: str
    from_date: date
    till_date: date

    def __post_init__(self) -> None:
        _nonblank(self.secid, "secid")
        _nonblank(self.boardid, "boardid")
        if type(self.from_date) is not date or type(self.till_date) is not date:
            raise TypeError("from_date and till_date must be date values")
        if self.from_date > self.till_date:
            raise ValueError("from_date must not be after till_date")


@dataclass(frozen=True, slots=True)
class BondCollectionResult:
    """Non-sensitive summary of one completed collection."""

    secid: str
    boardid: str
    endpoint: str | None
    from_date: date
    till_date: date
    row_count: int
    bronze_snapshot_id: str | None
    silver_snapshot_id: str | None
    error: str | None = None

    def as_json(self) -> dict[str, Any]:
        value = asdict(self)
        value["from_date"] = self.from_date.isoformat()
        value["till_date"] = self.till_date.isoformat()
        return value


@dataclass(frozen=True, slots=True)
class BondCurrentQuoteRequest:
    """One validated non-paginated current-quote request."""

    secid: str
    boardid: str

    def __post_init__(self) -> None:
        _nonblank(self.secid, "secid")
        _nonblank(self.boardid, "boardid")


@dataclass(frozen=True, slots=True)
class BondCurrentQuoteResult:
    """Non-sensitive summary of one stored current-quote response."""

    secid: str
    boardid: str
    endpoint: str
    marketdata_rows: int
    securities_rows: int | None
    marketdata_yields_rows: int | None
    response_bytes: int
    bronze_snapshot_id: str | None
    error: str | None = None

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


class BondDataCollector:
    """Compose the existing MOEX history transport and storage contracts.

    ``transport_factory`` is injectable for tests and local replay.  The
    default factory creates the provider-restricted HTTPS transport and the
    exact ``SourcePermission`` for each request.  No connection is opened
    unless the transport receives that matching permission.
    """

    def __init__(
        self,
        *,
        permission_evidence: str,
        bronze_root: str | PathLike[str] = "data/bronze",
        silver_root: str | PathLike[str] = "data/silver",
        profile: MoexIssSourceProfile | None = None,
        policy: HttpPolicy | None = None,
        limits: CollectionLimits | None = None,
        price_unit: PriceUnit = PriceUnit.UNKNOWN,
        volume_unit: VolumeUnit | None = None,
        settlement_currency: str | None = None,
        trade_count_semantics_confirmed: bool = False,
        transport_factory: _TransportFactory | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        pause: Callable[[float], None] = sleep,
        inter_request_delay: float = 1.0,
    ) -> None:
        self.permission_evidence = _nonblank(permission_evidence, "permission_evidence")
        self.bronze_root = Path(bronze_root)
        self.silver_root = Path(silver_root)
        self.profile = profile or MoexIssSourceProfile(market="bonds")
        if policy is None:
            policy = HttpPolicy()
        if limits is None:
            limits = CollectionLimits()
        if self.profile.market != "bonds":
            raise ValueError("BondDataCollector profile must use market='bonds'")
        if not isinstance(policy, HttpPolicy):
            raise TypeError("policy must be HttpPolicy")
        if not isinstance(limits, CollectionLimits):
            raise TypeError("limits must be CollectionLimits")
        if not isinstance(price_unit, PriceUnit):
            raise TypeError("price_unit must be PriceUnit")
        if volume_unit is not None and not isinstance(volume_unit, VolumeUnit):
            raise TypeError("volume_unit must be VolumeUnit or None")
        if settlement_currency is not None:
            _nonblank(settlement_currency, "settlement_currency")
        if type(trade_count_semantics_confirmed) is not bool:
            raise TypeError("trade_count_semantics_confirmed must be bool")
        if not callable(clock) or not callable(pause):
            raise TypeError("clock and pause must be callable")
        if (
            type(inter_request_delay) not in (int, float)
            or not math.isfinite(inter_request_delay)
            or inter_request_delay < 0
        ):
            raise ValueError("inter_request_delay must be a finite nonnegative number")

        self.policy = policy
        self.limits = limits
        self.mapping_context = {
            "price_unit": price_unit,
            "volume_unit": volume_unit,
            "settlement_currency": settlement_currency,
            "trade_count_semantics_confirmed": trade_count_semantics_confirmed,
        }
        self._clock = clock
        self._pause = pause
        self._inter_request_delay = float(inter_request_delay)
        if transport_factory is not None and not callable(transport_factory):
            raise TypeError("transport_factory must be callable")
        self._transport_factory = transport_factory

    def collect_bond(self, request: BondCollectionRequest) -> BondCollectionResult:
        """Collect, validate, and atomically publish one history dataset."""

        if not isinstance(request, BondCollectionRequest):
            raise TypeError("request must be BondCollectionRequest")
        endpoint = self.profile.history_endpoint(
            request.secid,
            board=request.boardid,
            from_date=request.from_date.isoformat(),
            till_date=request.till_date.isoformat(),
        )
        permission = SourcePermission(endpoint, self.permission_evidence)
        page_bytes = min(
            self.policy.max_page_bytes,
            self.limits.max_page_bytes,
            self.limits.max_total_bytes,
        )
        transport_policy = replace(self.policy, max_page_bytes=page_bytes)
        mapping = self.mapping_context.copy()
        fetch, provenance = _prepare_transport(
            endpoint, permission, transport_policy, self._transport_factory, mapping
        )
        pages = collect_pages(
            fetch,
            key_columns=_KEY_COLUMNS,
            limits=replace(self.limits, max_page_bytes=page_bytes),
        )

        retrieved_at = self._clock()
        metadata = SourceMetadata(
            source_id="moex_iss",
            dataset_id=(
                f"history:{request.secid}:{request.boardid}:"
                f"{request.from_date.isoformat()}:{request.till_date.isoformat()}"
            ),
            retrieved_at=retrieved_at,
            schema_version="iss-history-v1",
            provenance=provenance,
        )
        bronze_snapshot_id = save_snapshot(self.bronze_root, pages, metadata)
        snapshot = load_snapshot(self.bronze_root, bronze_snapshot_id)
        dataset = map_bronze_snapshot(
            snapshot,
            context=MappingContext(metadata=metadata, **mapping),
        )
        validate_history(
            dataset,
            secid=request.secid,
            boardid=request.boardid,
            from_date=request.from_date,
            till_date=request.till_date,
        )
        silver_snapshot_id = save_silver_dataset(self.silver_root, dataset)
        return BondCollectionResult(
            secid=request.secid,
            boardid=request.boardid,
            endpoint=endpoint,
            from_date=request.from_date,
            till_date=request.till_date,
            row_count=pages.row_count,
            bronze_snapshot_id=bronze_snapshot_id,
            silver_snapshot_id=silver_snapshot_id,
        )

    def collect_current_quote(
        self, request: BondCurrentQuoteRequest
    ) -> BondCurrentQuoteResult:
        """Fetch, validate and atomically store one current quote response.

        Current quotes are intentionally stored in Bronze only.  The project
        has no approved domain contract for intraday quote units and event
        time, so this method does not invent a Silver ``DailyMarketSession``.
        """

        if not isinstance(request, BondCurrentQuoteRequest):
            raise TypeError("request must be BondCurrentQuoteRequest")
        endpoint = self.profile.current_endpoint(
            request.secid,
            board=request.boardid,
        )
        permission = SourcePermission(endpoint, self.permission_evidence)
        page_bytes = min(
            self.policy.max_page_bytes,
            self.limits.max_page_bytes,
            self.limits.max_total_bytes,
        )
        transport_policy = replace(self.policy, max_page_bytes=page_bytes)
        transport, provenance = _prepare_transport(
            endpoint, permission, transport_policy, self._transport_factory
        )
        fetch_current = getattr(transport, "fetch_current", None)
        if not callable(fetch_current):
            raise TypeError("transport_factory must return a current-quote transport")
        quote = MoexIssCurrentQuoteService(
            fetch_current,
            max_rows=self.limits.max_rows,
        ).fetch()
        if len(quote.raw) > page_bytes:
            raise ValueError("Current quote response byte limit exceeded")
        validate_quote(quote, secid=request.secid, boardid=request.boardid)
        metadata = SourceMetadata(
            source_id="moex_iss",
            dataset_id=f"current:{request.secid}:{request.boardid}",
            retrieved_at=self._clock(),
            schema_version="iss-current-v1",
            provenance=provenance,
        )
        bronze_snapshot_id = save_quote_snapshot(
            self.bronze_root,
            quote.raw,
            metadata,
        )
        return BondCurrentQuoteResult(
            secid=request.secid,
            boardid=request.boardid,
            endpoint=endpoint,
            marketdata_rows=quote.marketdata_rows,
            securities_rows=(
                len(quote.securities.rows) if quote.securities is not None else None
            ),
            marketdata_yields_rows=(
                len(quote.marketdata_yields.rows)
                if quote.marketdata_yields is not None
                else None
            ),
            response_bytes=len(quote.raw),
            bronze_snapshot_id=bronze_snapshot_id,
        )

    def collect_portfolio(
        self,
        requests: Iterable[BondCollectionRequest],
        *,
        continue_on_error: bool = False,
        summary_path: str | PathLike[str] | None = None,
    ) -> tuple[BondCollectionResult, ...]:
        """Collect an explicit request list without embedding holdings."""

        if not isinstance(continue_on_error, bool):
            raise TypeError("continue_on_error must be bool")
        results: list[BondCollectionResult] = []
        for index, request in enumerate(requests):
            if not isinstance(request, BondCollectionRequest):
                raise TypeError("requests must contain BondCollectionRequest values")
            if index > 0 and self._inter_request_delay:
                self._pause(self._inter_request_delay)
            try:
                results.append(self.collect_bond(request))
            except Exception as exc:
                if not continue_on_error:
                    raise
                # Keep the optional local summary non-sensitive: the original
                # exception is intentionally not serialized or logged here.
                results.append(
                    BondCollectionResult(
                        secid=request.secid,
                        boardid=request.boardid,
                        endpoint=None,
                        from_date=request.from_date,
                        till_date=request.till_date,
                        row_count=0,
                        bronze_snapshot_id=None,
                        silver_snapshot_id=None,
                        error=type(exc).__name__,
                    )
                )
        if summary_path is not None:
            _write_json_atomic(
                Path(summary_path),
                {"results": [result.as_json() for result in results]},
            )
        return tuple(results)


_MAX_REPORT_BYTES = 64 * 1024 * 1024


def _json_object(raw: bytes, *, allow_bom: bool = False) -> dict[str, Any]:
    """Apply the same strict UTF-8, numeric and duplicate-key rules as ISS."""
    if allow_bom:
        # Windows PowerShell 5.1 writes a BOM for Set-Content -Encoding UTF8.
        raw = raw.removeprefix(b"\xef\xbb\xbf")
    data = _decode_json(raw)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _read_report_bytes(folder: Path, name: str) -> bytes:
    """Read a bounded local JSON or gzip JSON report without modification."""
    if not isinstance(name, str) or Path(name).name != name:
        raise ValueError("use a local report filename")
    path = folder / name
    if path.resolve().parent != folder.resolve():
        raise ValueError("report must stay inside its directory")
    if path.stat().st_size > _MAX_REPORT_BYTES:
        raise ValueError("report exceeds stored size limit")
    if name.endswith(".json.gz"):
        try:
            with gzip.open(path, "rb") as stream:
                raw = stream.read(_MAX_REPORT_BYTES + 1)
        except (EOFError, ZlibError) as exc:
            raise ValueError("invalid compressed report") from exc
    elif name.endswith(".json"):
        with path.open("rb") as stream:
            raw = stream.read(_MAX_REPORT_BYTES + 1)
    else:
        raise ValueError("unsupported report extension")
    if len(raw) > _MAX_REPORT_BYTES:
        raise ValueError("report exceeds decoded size limit")
    return raw


def _write_json_atomic(path: Path, value: object) -> None:
    """Write a local summary atomically; never use this for raw Bronze bytes."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        indent=2,
    ).encode("ascii")
    pending = NamedTemporaryFile(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    try:
        with pending:
            if path.name.endswith(".json.gz"):
                if len(payload) + 1 > _MAX_REPORT_BYTES:
                    raise ValueError("report exceeds decoded size limit")
                pending.write(gzip.compress(payload + b"\n", compresslevel=6, mtime=0))
            else:
                pending.write(payload)
                pending.write(b"\n")
            pending.flush()
            os.fsync(pending.fileno())
        os.replace(pending.name, path)
    finally:
        Path(pending.name).unlink(missing_ok=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Collect one MOEX ISS bond history or current quote into local storage."
        )
    )
    parser.add_argument("--security", required=True)
    parser.add_argument("--board", default="TQOB")
    parser.add_argument(
        "--mode",
        choices=("history", "current"),
        default="history",
        help="history writes Bronze and Silver; current writes a Bronze response",
    )
    parser.add_argument("--from-date", type=_date)
    parser.add_argument("--till-date", type=_date)
    parser.add_argument("--bronze-root", default="data/bronze")
    parser.add_argument("--silver-root", default="data/silver")
    parser.add_argument("--summary-path")
    parser.add_argument("--max-pages", type=_positive_int, default=100)
    parser.add_argument("--max-rows", type=_positive_int, default=100_000)
    parser.add_argument("--max-page-bytes", type=_positive_int, default=4 * 1024 * 1024)
    parser.add_argument(
        "--max-total-bytes", type=_positive_int, default=64 * 1024 * 1024
    )
    parser.add_argument("--max-attempts", type=_positive_int, default=3)
    parser.add_argument(
        "--permission-evidence",
        default=os.environ.get(_EVIDENCE_ENV),
        help=f"non-secret evidence reference (or ${_EVIDENCE_ENV})",
    )
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="also require MOEX_ISS_LIVE_CONFIRM environment confirmation",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one explicitly confirmed local collection."""

    parser = _parser()
    args = parser.parse_args(argv)
    if not args.confirm_live:
        parser.error("live collection requires --confirm-live")
    if os.environ.get("MOEX_ISS_LIVE_CONFIRM") != _LIVE_CONFIRMATION:
        parser.error(
            f"set MOEX_ISS_LIVE_CONFIRM={_LIVE_CONFIRMATION} for a live collection"
        )
    if (
        not isinstance(args.permission_evidence, str)
        or not args.permission_evidence.strip()
    ):
        parser.error(
            "provide non-secret permission evidence via --permission-evidence or "
            f"${_EVIDENCE_ENV}"
        )

    if args.mode == "history" and (args.from_date is None or args.till_date is None):
        parser.error("history mode requires --from-date and --till-date")
    if args.mode == "current" and (
        args.from_date is not None or args.till_date is not None
    ):
        parser.error("current mode does not accept --from-date or --till-date")

    collector = BondDataCollector(
        permission_evidence=args.permission_evidence,
        bronze_root=args.bronze_root,
        silver_root=args.silver_root,
        limits=CollectionLimits(
            max_pages=args.max_pages,
            max_rows=args.max_rows,
            max_page_bytes=args.max_page_bytes,
            max_total_bytes=args.max_total_bytes,
        ),
        policy=HttpPolicy(
            max_attempts=args.max_attempts,
            max_page_bytes=min(args.max_page_bytes, args.max_total_bytes),
        ),
    )
    if args.mode == "history":
        result = collector.collect_bond(
            BondCollectionRequest(
                secid=args.security,
                boardid=args.board,
                from_date=args.from_date,
                till_date=args.till_date,
            )
        )
    else:
        result = collector.collect_current_quote(
            BondCurrentQuoteRequest(
                secid=args.security,
                boardid=args.board,
            )
        )
    if args.summary_path:
        _write_json_atomic(Path(args.summary_path), {"results": [result.as_json()]})
    print(json.dumps(result.as_json(), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
