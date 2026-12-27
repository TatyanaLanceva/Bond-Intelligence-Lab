"""Publish exact reference response bytes in the local Bronze directory."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .iss_catalog import read_catalog_page


def save_reference(data: bytes, *, board: str) -> Path:
    page = read_catalog_page(data)
    if not page.listings or any(row.boardid != board for row in page.listings):
        raise ValueError("Reference export must contain rows of the requested board")

    root = Path.cwd() / "data" / "bronze"
    if root.resolve() != root:
        raise ValueError("Expected a local data/bronze directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / f"reference-{page.digest}.json"
    pending = NamedTemporaryFile(dir=root, suffix=".tmp", delete=False)
    try:
        with pending:
            pending.write(data)
            pending.flush()
            os.fsync(pending.fileno())
        try:
            os.link(pending.name, target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file():
                raise ValueError("Invalid existing reference target") from None
            with target.open("rb") as stream:
                if stream.read(len(data) + 1) != data:
                    raise ValueError("Existing reference differs from input") from None
    finally:
        Path(pending.name).unlink(missing_ok=True)
    return target.relative_to(Path.cwd())
