"""conftest.py - добавляет src в путь для тестов."""

import sys
from pathlib import Path

# Добавляем src в путь, если запуск из директории tests
src_path = Path(__file__).parent.parent / "src"
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))
