"""Offline wiring pilot for the coordinator and existing verified cycle.

No CLI or default live transport is provided. Production entry points remain
unchanged. Inject only an approved one-attempt collector during acceptance.
"""

from hashlib import sha256
from pathlib import Path

from bond_intelligence.infrastructure.market_data.collection_client import (
    CoordinatorError,
)
from examples.board_quote_audit import verify_board_report
from examples.board_quote_cycle import _slot, run_cycle
from examples.board_quote_pilot import _private_root
from examples.board_quote_storage_audit import load_verified_cycle
from examples.bond_data_collector import _read_report_bytes


def coordinated_cycle(root, evidence, *, client, collect, check_window, clock, pause):
    """Start once, reserve before each fetch, finish only a verified pair.

    Any unknown outcome latches the worker off for this invocation. A partial
    local journal or an absent acknowledgement requires operator reconciliation.
    """
    if not isinstance(evidence, str) or not evidence.strip():
        raise ValueError("permission evidence is required")
    root = _private_root(Path(root))
    started = clock()
    slot = _slot(started)
    if check_window(started) is not True:
        raise CoordinatorError("local collection window is closed")
    permit = client.start()
    if permit.slot != slot:
        raise CoordinatorError("coordinator and local cycle slots differ")
    blocked = False

    def guarded_collect(root, board, evidence, *, compress_report):
        nonlocal blocked
        if blocked:
            raise CoordinatorError("worker blocked after uncertain outcome")
        try:
            client.reserve(permit, board)
            before_fetch = clock()
            if _slot(before_fetch) != permit.slot:
                raise CoordinatorError("cycle slot changed after reserve")
            if check_window(before_fetch) is not True:
                raise CoordinatorError("local collection window closed after reserve")
            path, observed = collect(
                root, board, evidence, compress_report=compress_report
            )
            folder = root / "reports"
            if Path(path).parent.resolve() != folder.resolve():
                raise CoordinatorError("unexpected report location")
            raw = _read_report_bytes(folder, path.name)
            verified, snapshot = verify_board_report(root, raw, board)
            if (
                verified["status"] != "OBSERVED"
                or observed["status"] != verified["status"]
                or observed["snapshot_id"] != verified["snapshot_id"]
                or observed["response_bytes"] != len(snapshot.payload)
            ):
                raise CoordinatorError("board result requires reconciliation")
            client.complete(permit, board, "OBSERVED", sha256(raw).hexdigest())
            return path, observed
        except Exception as exc:
            blocked = True
            raise CoordinatorError("board outcome requires reconciliation") from exc

    path, journal = run_cycle(
        root,
        evidence,
        collect=guarded_collect,
        pause=pause,
        now=started,
        compress_reports=True,
    )
    if blocked or journal["status"] != "OBSERVED_PAIR":
        raise CoordinatorError("local cycle requires operator reconciliation")
    raw = _read_report_bytes(path.parent, path.name)
    verified = load_verified_cycle(root, path.name)
    if (
        verified.journal["slot_utc"] != permit.slot
        or _read_report_bytes(path.parent, path.name) != raw
    ):
        raise CoordinatorError("verified cycle changed or slot differs")
    client.finish(permit, sha256(raw).hexdigest())
    return path, journal
