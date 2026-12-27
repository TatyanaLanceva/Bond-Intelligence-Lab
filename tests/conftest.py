"""conftest.py - добавляет src в путь для тестов."""

import subprocess
import sys
from pathlib import Path

import pytest

# Добавляем src в путь, если запуск из директории tests
src_path = Path(__file__).parent.parent / "src"
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))


@pytest.fixture
def link_directory():
    """Exercise resolved paths even on Windows without symlink privileges."""

    def create(link, target):
        if sys.platform == "win32":
            subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True,
                check=True,
                timeout=15,
            )
        else:
            link.symlink_to(target, target_is_directory=True)
        assert link.resolve() == target.resolve()

    return create
