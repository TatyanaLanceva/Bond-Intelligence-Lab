"""Synthetic tests for the Bronze/Silver collector example."""

import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from bond_intelligence.domain.daily_market_session import TradingStatus
from bond_intelligence.infrastructure.market_data.iss_bronze import load_snapshot
from bond_intelligence.infrastructure.market_data.iss_collector import CollectionLimits
from bond_intelligence.infrastructure.market_data.iss_quote_bronze import (
    load_quote_snapshot,
)
from bond_intelligence.infrastructure.market_data.iss_silver_storage import (
    load_silver_dataset,
)
from bond_intelligence.infrastructure.market_data.moex_iss_audit import (
    ArchiveAnalysisError,
    collection_provenance,
)
from bond_intelligence.infrastructure.market_data.moex_iss_transport import (
    MoexIssSourceProfile,
)
from examples.bond_data_collector import (
    BondCollectionRequest,
    BondCurrentQuoteRequest,
    BondDataCollector,
    main,
)


def history_page() -> bytes:
    return (
        b'{"history":{"columns":["SECID","BOARDID","TRADEDATE",'
        b'"CLOSE","VOLUME","VALUE","NUMTRADES"],"data":['
        b'["SYNTH","TQOB","2026-12-01",0,0,0,0]]},'
        b'"history.cursor":{"columns":["INDEX","TOTAL","PAGESIZE"],'
        b'"data":[[0,1,1]]}}'
    )


def request() -> BondCollectionRequest:
    return BondCollectionRequest(
        secid="SYNTH",
        boardid="TQOB",
        from_date=date(2026, 12, 1),
        till_date=date(2026, 12, 1),
    )


def current_quote_payload() -> bytes:
    return (
        b'{"securities":{"columns":["SECID","BOARDID"],'
        b'"data":[["SYNTH","TQOB"]]},'
        b'"marketdata":{"columns":["SECID","BOARDID","LAST"],'
        b'"data":[["SYNTH","TQOB",101.25]]}}'
    )


def collector(tmp_path, *, fetch_factory=None, pause=lambda _: None, limits=None):
    if fetch_factory is None:

        def fetch_factory(endpoint, permission, policy):
            assert permission.endpoint == endpoint
            assert policy.max_page_bytes > 0
            return lambda start: history_page()

    return BondDataCollector(
        permission_evidence="local-approved-ticket",
        bronze_root=tmp_path / "bronze",
        silver_root=tmp_path / "silver",
        limits=limits,
        transport_factory=fetch_factory,
        clock=lambda: datetime(2026, 12, 10, tzinfo=timezone.utc),
        pause=pause,
        trade_count_semantics_confirmed=True,
    )


def test_collector_publishes_verified_bronze_and_silver(tmp_path):
    result = collector(tmp_path).collect_bond(request())

    assert result.row_count == 1
    assert result.error is None
    assert result.endpoint.endswith(
        "/history/engines/stock/markets/bonds/boards/TQOB/securities/SYNTH.json"
        "?iss.meta=off&from=2026-12-01&till=2026-12-01"
    )
    bronze = load_snapshot(tmp_path / "bronze", result.bronze_snapshot_id)
    silver = load_silver_dataset(tmp_path / "silver", result.silver_snapshot_id)
    assert bronze.pages.payloads == (history_page(),)
    assert bronze.metadata == silver.metadata
    assert result.endpoint in bronze.metadata.provenance
    assert "injected" in bronze.metadata.provenance
    assert "local-approved-ticket" not in bronze.metadata.provenance
    assert silver.sessions[0].close_price == Decimal(0)
    assert silver.sessions[0].volume == Decimal(0)
    assert silver.sessions[0].trading_status is TradingStatus.NO_TRADES


def test_collector_publishes_current_quote_bronze_only(tmp_path):
    def fetch_factory(endpoint, permission, policy):
        assert endpoint.endswith("securities/SYNTH.json?iss.meta=off")
        assert permission.endpoint == endpoint
        assert policy.max_page_bytes > 0

        class CurrentTransport:
            def fetch_current(self):
                return current_quote_payload()

        return CurrentTransport()

    result = collector(tmp_path, fetch_factory=fetch_factory).collect_current_quote(
        BondCurrentQuoteRequest(secid="SYNTH", boardid="TQOB")
    )

    assert result.marketdata_rows == 1
    assert result.securities_rows == 1
    assert result.marketdata_yields_rows is None
    assert result.endpoint.endswith(
        "/engines/stock/markets/bonds/boards/TQOB/securities/SYNTH.json?iss.meta=off"
    )
    assert result.response_bytes == len(current_quote_payload())
    snapshot = load_quote_snapshot(tmp_path / "bronze", result.bronze_snapshot_id)
    assert snapshot.payload == current_quote_payload()
    assert snapshot.metadata.dataset_id == "current:SYNTH:TQOB"
    assert result.endpoint in snapshot.metadata.provenance
    assert "injected" in snapshot.metadata.provenance
    assert "local-approved-ticket" not in snapshot.metadata.provenance


def test_default_transport_path_records_distinct_provenance_offline(
    tmp_path, monkeypatch
):
    def offline_transport(endpoint, *, permission, policy):
        assert permission.endpoint == endpoint
        return lambda start: history_page()

    monkeypatch.setattr(
        "examples.bond_data_collector.MoexIssTransport", offline_transport
    )
    instance = BondDataCollector(
        permission_evidence="local-approved-ticket",
        bronze_root=tmp_path / "bronze",
        silver_root=tmp_path / "silver",
    )
    result = instance.collect_bond(request())
    bronze = load_snapshot(tmp_path / "bronze", result.bronze_snapshot_id)
    provenance = bronze.metadata.provenance
    assert provenance == collection_provenance(
        result.endpoint, injected=False, mapping=instance.mapping_context
    )
    assert "default_https" in provenance
    assert result.endpoint in provenance
    assert "local-approved-ticket" not in provenance


def test_falsy_factory_never_falls_back_to_https(tmp_path, monkeypatch):
    class OfflineFactory:
        def __bool__(self):
            return False

        def __call__(self, endpoint, permission, policy):
            return lambda start: history_page()

    def forbid_https(*args, **kwargs):
        pytest.fail("Unexpected HTTPS transport")

    monkeypatch.setattr("examples.bond_data_collector.MoexIssTransport", forbid_https)
    result = collector(tmp_path, fetch_factory=OfflineFactory()).collect_bond(request())
    bronze = load_snapshot(tmp_path / "bronze", result.bronze_snapshot_id)
    assert "injected" in bronze.metadata.provenance


@pytest.mark.parametrize(
    ("field", "other"),
    [(b"SYNTH", b"OTHER"), (b"TQOB", b"OTHER"), (b"2026-12-01", b"2026-12-02")],
)
def test_wrong_history_scope_cannot_reach_silver(tmp_path, field, other):
    def fetch_factory(endpoint, permission, policy):
        return lambda start: history_page().replace(field, other)

    with pytest.raises(ArchiveAnalysisError):
        collector(tmp_path, fetch_factory=fetch_factory).collect_bond(request())

    assert not list((tmp_path / "silver").glob("*.zip"))


def test_wrong_quote_cannot_reach_bronze(tmp_path):
    class WrongQuote:
        def fetch_current(self):
            return current_quote_payload().replace(b"SYNTH", b"OTHER")

    instance = collector(tmp_path, fetch_factory=lambda *args: WrongQuote())
    with pytest.raises(ArchiveAnalysisError):
        instance.collect_current_quote(BondCurrentQuoteRequest("SYNTH", "TQOB"))
    assert not list((tmp_path / "bronze").glob("*.zip"))


def test_current_quote_requires_transport_capability(tmp_path):
    with pytest.raises(TypeError, match="current-quote transport"):
        collector(tmp_path).collect_current_quote(
            BondCurrentQuoteRequest(secid="SYNTH", boardid="TQOB")
        )


def test_current_quote_respects_response_byte_limit(tmp_path):
    def fetch_factory(endpoint, permission, policy):
        class CurrentTransport:
            def fetch_current(self):
                return current_quote_payload()

        return CurrentTransport()

    limits = CollectionLimits(
        max_pages=1,
        max_rows=10,
        max_page_bytes=10,
        max_total_bytes=10,
    )
    with pytest.raises(ValueError, match="byte limit"):
        collector(
            tmp_path, fetch_factory=fetch_factory, limits=limits
        ).collect_current_quote(BondCurrentQuoteRequest(secid="SYNTH", boardid="TQOB"))


def test_portfolio_summary_contains_only_non_sensitive_result_metadata(tmp_path):
    events = []
    summary = tmp_path / "portfolio_summary.json"
    requests = [
        request(),
        BondCollectionRequest(
            secid="SYNTH2",
            boardid="TQOB",
            from_date=date(2026, 12, 1),
            till_date=date(2026, 12, 1),
        ),
    ]

    def fetch_factory(endpoint, permission, policy):
        assert "evidence" not in endpoint
        secid = endpoint.split("/")[-1].split(".")[0].encode()
        events.append(secid)
        return lambda start: history_page().replace(b"SYNTH", secid)

    results = collector(
        tmp_path, fetch_factory=fetch_factory, pause=events.append
    ).collect_portfolio(
        requests,
        summary_path=summary,
    )

    assert len(results) == 2
    assert events == [b"SYNTH", 1.0, b"SYNTH2"]
    payload = json.loads(summary.read_text(encoding="utf-8"))
    assert len(payload["results"]) == 2
    assert payload["results"][0]["endpoint"].endswith(
        "/history/engines/stock/markets/bonds/boards/TQOB/securities/SYNTH.json"
        "?iss.meta=off&from=2026-12-01&till=2026-12-01"
    )
    assert "local-approved-ticket" not in summary.read_text(encoding="utf-8")


def test_portfolio_can_continue_after_endpoint_validation_failure(tmp_path):
    invalid = replace(request(), secid="INVALID/SEGMENT")
    failed, success = collector(tmp_path).collect_portfolio(
        [invalid, request()], continue_on_error=True
    )

    assert failed.error == "ValueError"
    assert failed.as_json()["endpoint"] is None
    assert failed.bronze_snapshot_id is None
    assert failed.silver_snapshot_id is None
    assert success.error is None
    assert success.row_count == 1


def test_collector_requires_permission_evidence_and_bond_profile(tmp_path):
    with pytest.raises(ValueError, match="permission_evidence"):
        BondDataCollector(permission_evidence="", bronze_root=tmp_path)
    with pytest.raises(ValueError, match="market='bonds'"):
        BondDataCollector(
            permission_evidence="ticket",
            profile=MoexIssSourceProfile(market="shares"),
        )


def test_cli_requires_explicit_live_confirmation(monkeypatch):
    monkeypatch.delenv("MOEX_ISS_LIVE_CONFIRM", raising=False)
    with pytest.raises(SystemExit) as error:
        main(
            [
                "--security",
                "SYNTH",
                "--from-date",
                "2026-12-01",
                "--till-date",
                "2026-12-01",
            ]
        )
    assert error.value.code == 2
