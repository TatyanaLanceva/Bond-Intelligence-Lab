"""Exercise the Silver-to-export workflow with the public synthetic generator."""

import csv
import json
import runpy
from datetime import datetime
from pathlib import Path

import pytest

from bond_intelligence.interfaces.market_export import main

DEMO = Path(__file__).parents[2] / "examples" / "generate_synthetic_market_export.py"


@pytest.fixture
def demo(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    runpy.run_path(str(DEMO), run_name="__main__")
    return json.loads(capsys.readouterr().out)


def _build(demo, root="reports/second"):
    args = [
        "build",
        "--silver-root",
        demo["silver_root"],
        "--sessions",
        *demo["session_dates"],
        "--generated-at",
        "2026-12-11T20:00:00Z",
        "--synthetic",
        "--output-root",
        root,
    ]
    for listing in demo["watch"]:
        args.extend(("--watch", *listing))
    return args


def test_rebuild_uses_the_same_contents_and_preserves_no_trades(demo, capsys):
    primary = Path(demo["package"])
    args = _build(demo)
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    new = Path(report["package"])
    assert new.name == primary.name
    assert {member.name for member in new.iterdir()} == {
        "latest.csv",
        "history.csv",
        "manifest.json",
    }
    for member in new.iterdir():
        assert member.read_bytes() == (primary / member.name).read_bytes()
    with (new / "latest.csv").open(newline="", encoding="utf-8") as file:
        traded, no_trades = csv.DictReader(file)
    assert report["latest_missing_close"] == 1
    assert report["latest_status_counts"] == {"TRADED": 1, "NO_TRADES": 1}
    assert traded["close_price"] == "98.61" and traded["delay_seconds"] == ""
    assert no_trades["close_price"] == "" and no_trades["volume"] == "0"


@pytest.mark.parametrize(
    "change",
    ["unknown_pair", "missing_session", "duplicate_id", "marker", "future", "naive"],
)
def test_incomplete_or_wrong_inputs_never_publish(demo, capsys, change):
    args = _build(demo)
    if change == "unknown_pair":
        args[-2] = "OTHER"
    elif change == "missing_session":
        args[args.index("--sessions") + 1] = "2026-12-06"
    elif change == "duplicate_id":
        args[-1] = demo["watch"][0][-1]
    elif change == "marker":
        args.remove("--synthetic")
    elif change == "future":
        args[args.index("--generated-at") + 1] = "2026-12-10T20:00:00Z"
    else:
        args[args.index("--generated-at") + 1] = "2026-12-11T20:00:00"
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2
    assert not Path("reports/second").exists()
    assert Path(demo["package"]).is_dir()
    assert not capsys.readouterr().out


def test_verify_requires_expected_session_if_passed_and_detects_damage(demo, capsys):
    args = ["verify", demo["package"], "--expected-session"]
    assert main([*args, demo["session_dates"][-1]]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["generated_at"] == "2026-12-11T20:00:00+00:00"
    with pytest.raises(SystemExit):
        main([*args, "2026-12-12"])
    assert not capsys.readouterr().out
    path = Path(demo["package"]) / "latest.csv"
    file = path.read_bytes()
    path.write_bytes(file.replace(b"98.61", b"95.00", 1))
    with pytest.raises(SystemExit):
        main([*args, demo["session_dates"][-1]])
    assert not capsys.readouterr().out


def test_retention_cli_never_removes_files(demo, capsys):
    root = Path(demo["package"]).parent
    original = _build(demo, str(root))
    original[original.index("--generated-at") + 1] = "2026-12-11T20:00:00Z"
    updated = original.copy()
    updated[updated.index("--generated-at") + 1] = "2026-12-12T12:00:00Z"
    main(updated)
    new = Path(json.loads(capsys.readouterr().out)["package"])
    old = Path(demo["package"])
    now = datetime.fromisoformat("2027-02-01T10:00:00+00:00")
    assert main(["plan-cleanup", str(root), "--now", now.isoformat()]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["dry_run"] is True
    assert plan["keep_days"] == 30
    assert [row["package"] for row in plan["candidates"]] == [old.name]
    assert set(root.iterdir()) == {old, new}
