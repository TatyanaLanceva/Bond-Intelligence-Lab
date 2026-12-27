"""Exercise the local planning CLI with the repository's synthetic scenario."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bond_intelligence.interfaces import bond_plan

EXAMPLE = Path(__file__).parents[2] / "examples" / "synthetic_plan.json"
ARGS = [str(EXAMPLE), "--shock-bps", "100"]


def test_prints_only_json_for_distinct_currency_files(capsys, tmp_path):
    other = tmp_path / "second.json"
    other.write_bytes(
        EXAMPLE.read_bytes().replace(b"RUB", b"USD").replace(b"DEMO-", b"USD-")
    )
    assert bond_plan.main([str(other), *ARGS]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["kind"] == "synthetic"
    assert report["shock_bps"] == 100
    assert [g["currency"] for g in report["currencies"]] == ["RUB", "USD"]
    assert report["currencies"][0]["coupon"] == "1668"


def test_html_is_private_and_never_replaced(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    path = Path("reports/demo.html")
    args = [*ARGS, "--html", str(path)]
    assert bond_plan.main(args) == 0
    assert capsys.readouterr().out == ""
    html = path.read_text(encoding="utf-8")
    assert "СИНТЕТИЧЕСКИЙ ПРИМЕР" in html
    assert "DEMO-B" in html and "Календарь выплат" in html
    path.write_text("existing", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        bond_plan.main(args)
    assert exc.value.code == 2
    assert path.read_text(encoding="utf-8") == "existing"


@pytest.mark.parametrize(
    "target", ["x.html", "reports/../outside.html", "reports/a.py"]
)
def test_html_requires_a_safe_path(tmp_path, monkeypatch, target):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        bond_plan.main([*ARGS, "--html", target])
    assert not list(tmp_path.iterdir())


def test_symlink_cannot_redirect_output(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        Path("reports").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Cannot create symlinks in this environment")
    with pytest.raises(SystemExit):
        bond_plan.main([*ARGS, "--html", "reports/output.html"])
    assert not list(outside.iterdir())


def test_bad_inputs_do_not_leak_filenames_or_values(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    private = tmp_path / "PRIVATE.json"
    for payload in (None, b'{"PRIVATE": 123}'):
        if payload is not None:
            private.write_bytes(payload)
        with pytest.raises(SystemExit):
            bond_plan.main([str(private), *ARGS, "--html", "reports/demo.html"])
        captured = capsys.readouterr()
        assert "PRIVATE" not in captured.err
        assert "input 1" in captured.err
        assert captured.out == ""
        assert not Path("reports").exists()


@pytest.mark.parametrize("count,events", [(51, 1), (1, 2001)])
def test_limits_across_files(monkeypatch, capsys, count, events):
    batch = (SimpleNamespace(events=range(events)),) * count
    monkeypatch.setattr(bond_plan, "read_plan", lambda path: batch)
    with pytest.raises(SystemExit):
        bond_plan.main([str(EXAMPLE), *ARGS])
    assert "across all inputs" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args",
    [
        [str(EXAMPLE)] * 100 + ARGS,
        [str(EXAMPLE), *ARGS],
        [str(EXAMPLE), "--shock-bps", "0"],
        [str(EXAMPLE), "--shock-bps", "10001"],
    ],
)
def test_invalid_args_and_duplicate_positions(args):
    with pytest.raises(SystemExit) as exc:
        bond_plan.main(args)
    assert exc.value.code == 2
