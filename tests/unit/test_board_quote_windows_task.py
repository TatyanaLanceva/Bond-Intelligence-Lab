"""Windows task-definition preview without registering or running a task."""

import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Task Scheduler only")
def test_windows_scheduler_preview_constructs_disabled_task(tmp_path):
    repo = tmp_path / "pilot repo"
    python = repo / ".venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.touch()
    module = repo / "examples" / "board_quote_operations.py"
    module.parent.mkdir()
    module.touch()
    data = tmp_path / "private data"
    data.mkdir()
    calendar = data / "calendar.json"
    auth = data / "authorization.json"
    for path in (calendar, auth):
        path.write_text("{}")
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    script = scripts / "register_board_quote_task.ps1"
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(script),
            "-Repository",
            str(repo),
            "-DataRoot",
            str(data),
            "-Calendar",
            str(calendar),
            "-Authorization",
            str(auth),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    preview = json.loads(result.stdout)
    assert preview["Description"] == (
        "Local calendar-gated delayed quote collection without trading"
    )
    assert preview["RegistrationParameters"] == ["InputObject", "TaskName"]
    assert preview["Installed"] is False
    assert preview["Enabled"] is False
    assert preview["StartWhenAvailable"] is False
    assert preview["RepetitionInterval"] == "PT1M"
    assert preview["ExecutionTimeLimit"] == "PT2M"
    assert Path(preview["Execute"]) == python
    assert Path(preview["WorkingDirectory"]) == repo
    assert "--record-status" in preview["Arguments"]
    assert "--live" in preview["Arguments"]
