"""Use synthetic market CSV bundles to test publication and retention."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

import pytest

from bond_intelligence.infrastructure.market_data.market_export_storage import (
    plan_market_cleanup,
    read_market_bundle,
    save_market_bundle,
)

_SESSION = date(2026, 8, 15)
_NOW = datetime(2026, 12, 13, tzinfo=UTC)


def _bundle(
    session_date: date = _SESSION,
    generated_at: datetime = _NOW,
    synthetic: bool = True,
) -> dict[str, bytes]:
    calendar = [session_date - timedelta(days=offset) for offset in range(4, -1, -1)]
    header = "secid,boardid,trade_date,close_price\n"
    rows = [f"DEMO,TQDEMO,{day.isoformat()},95.25\n" for day in calendar]
    result = {
        "latest.csv": (header + rows[-1]).encode(),
        "history.csv": (header + "".join(rows)).encode(),
    }
    manifest = {
        "format_version": "bond-market-export-v1",
        "status": "complete",
        "generated_at": generated_at.isoformat(),
        "synthetic": synthetic,
        "session_date": session_date.isoformat(),
        "session_dates": [day.isoformat() for day in calendar],
        "files": {
            name: {
                "sha256": sha256(data).hexdigest(),
                "bytes": len(data),
                "rows": (data.count(b"\n") - 1),
            }
            for name, data in result.items()
        },
    }
    return _with_manifest(result, manifest)


def _with_manifest(bundle: dict[str, bytes], manifest: dict) -> dict[str, bytes]:
    return bundle | {
        "manifest.json": json.dumps(manifest, sort_keys=True).encode("utf-8")
    }


def _update_file(
    bundle: dict[str, bytes], name: str, data: bytes, *, rows: int
) -> dict[str, bytes]:
    manifest = json.loads(bundle["manifest.json"])
    manifest["files"][name] = {
        "sha256": sha256(data).hexdigest(),
        "bytes": len(data),
        "rows": rows,
    }
    return _with_manifest(bundle | {name: data}, manifest)


def test_save_read_and_concurrent_retry(tmp_path: Path) -> None:
    bundle = _bundle()
    root = tmp_path / "exports"
    with ThreadPoolExecutor(max_workers=8) as executor:
        destinations = list(
            executor.map(lambda _: save_market_bundle(root, bundle), range(20))
        )
    digest = sha256(bundle["manifest.json"]).hexdigest()
    directory = root / f"market-{_SESSION}-{digest}"
    assert set(destinations) == {directory}
    assert read_market_bundle(directory) == bundle
    assert list(root.iterdir()) == [directory]


def test_retry_refuses_to_replace_damaged_destination(tmp_path: Path) -> None:
    bundle = _bundle()
    original = save_market_bundle(tmp_path, bundle)
    damaged = b"corrupt"
    (original / "history.csv").write_bytes(damaged)
    with pytest.raises(ValueError):
        read_market_bundle(original)
    with pytest.raises(ValueError):
        save_market_bundle(tmp_path, bundle)
    assert (original / "history.csv").read_bytes() == damaged
    assert list(tmp_path.iterdir()) == [original]


@pytest.mark.parametrize(
    "change",
    [
        {"synthetic": 1},
        {"format_version": "example-v2"},
        {"status": "partial"},
        {"generated_at": "2026-12-13T00:01:00"},
        {"generated_at": "2026-12-13T00:01:00+03:00"},
        {"session_date": "20260815"},
        {"session_date": "2026-08-14"},
        {"session_dates": ["2026-08-15"] * 5},
        {"files": {}},
    ],
)
def test_bad_manifest_is_rejected_before_publication(
    tmp_path: Path, change: dict
) -> None:
    bundle = _bundle()
    manifest = json.loads(bundle["manifest.json"])
    with pytest.raises(ValueError):
        save_market_bundle(tmp_path / "new", _with_manifest(bundle, manifest | change))
    assert not list(tmp_path.iterdir())


def test_reject_sizes_duplicate_fields_and_bad_csv(tmp_path: Path) -> None:
    bundle = _bundle()
    manifest = bundle["manifest.json"]
    for corrupted in (
        bundle | {"manifest.json": manifest + b" " * (64 * 1024)},
        bundle | {"manifest.json": b'{"a": 0, "a": 1}'},
        bundle | {"latest.csv": b" " * (4 * 1024 * 1024 + 1)},
        bundle | {"extra.txt": b"extra"},
        _update_file(bundle, "latest.csv", b"one,two\nextra\n", rows=1),
        _update_file(bundle, "latest.csv", b"one,two\n1,2\n", rows=1),
        _update_file(bundle, "history.csv", bundle["latest.csv"], rows=1),
        _update_file(bundle, "latest.csv", bundle["latest.csv"], rows=99),
        _update_file(
            bundle,
            "latest.csv",
            bundle["latest.csv"].replace(b"95.25", b"95.75"),
            rows=1,
        ),
        _update_file(
            bundle,
            "history.csv",
            bundle["history.csv"].replace(b"2026-08-11", b"2026-08-12"),
            rows=5,
        ),
    ):
        with pytest.raises(ValueError):
            save_market_bundle(tmp_path, corrupted)
    assert not list(tmp_path.iterdir())


def test_manifest_digest_and_member_names_are_checked(tmp_path: Path) -> None:
    bundle = _bundle()
    directory = save_market_bundle(tmp_path, bundle)
    extra = directory / "other.json"
    extra.write_bytes(b"{}")
    with pytest.raises(ValueError):
        read_market_bundle(directory)
    extra.unlink()
    changed = directory.parent / f"market-{_SESSION}-{'0' * 64}"
    directory.rename(changed)
    with pytest.raises(ValueError):
        read_market_bundle(changed)


def test_preview_preserves_latest_for_each_kind_and_does_not_delete(
    tmp_path: Path,
) -> None:
    old = _NOW - timedelta(days=60)
    old_revision = save_market_bundle(tmp_path, _bundle(_SESSION, old))
    newest_synthetic = save_market_bundle(
        tmp_path, _bundle(_SESSION, old + timedelta(days=1))
    )
    old_real = save_market_bundle(tmp_path, _bundle(_SESSION, old, False))
    newest_real = save_market_bundle(
        tmp_path, _bundle(_SESSION + timedelta(days=1), old, False)
    )
    cutoff = save_market_bundle(
        tmp_path, _bundle(_SESSION - timedelta(days=2), _NOW - timedelta(days=30))
    )
    invalid = save_market_bundle(tmp_path, _bundle(_SESSION + timedelta(days=9), old))
    (invalid / "manifest.json").write_bytes(b"{}")
    future = save_market_bundle(
        tmp_path, _bundle(_SESSION + timedelta(days=9), _NOW + timedelta(days=1))
    )
    foreign = tmp_path / "unrelated"
    foreign.mkdir()

    candidates = plan_market_cleanup(
        tmp_path, now=_NOW.astimezone(timezone(timedelta(hours=3)))
    )
    assert {row["package"] for row in candidates} == {old_revision.name, old_real.name}
    for row in candidates:
        assert row["session_date"] == _SESSION.isoformat()
        assert row["generated_at"] == old.isoformat()
    assert set(tmp_path.iterdir()) == {
        old_revision,
        newest_synthetic,
        old_real,
        newest_real,
        cutoff,
        invalid,
        future,
        foreign,
    }


def test_preview_missing_root_and_bad_parameters(tmp_path: Path) -> None:
    assert plan_market_cleanup(tmp_path / "missing", now=_NOW) == []
    with pytest.raises(ValueError):
        plan_market_cleanup(tmp_path, now=_NOW.replace(tzinfo=None))
    for value in (0, -1, False, 10**12):
        with pytest.raises(ValueError):
            plan_market_cleanup(tmp_path, now=_NOW, keep_days=value)


def test_symlinks_are_excluded(tmp_path: Path) -> None:
    root = tmp_path / "exports"
    bundle = _bundle(generated_at=_NOW - timedelta(days=40))
    directory = save_market_bundle(root, bundle)
    moved = directory.rename(tmp_path / "other-directory")
    try:
        directory.symlink_to(moved, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation is unavailable")
    with pytest.raises(ValueError):
        save_market_bundle(root, bundle)
    assert plan_market_cleanup(root, now=_NOW) == []
    directory.unlink()
    moved.rename(directory)
    history = directory / "history.csv"
    outside = history.rename(tmp_path / "outside.csv")
    history.symlink_to(outside)
    with pytest.raises(ValueError):
        read_market_bundle(directory)
    assert plan_market_cleanup(root, now=_NOW) == []
