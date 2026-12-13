"""Build or read a private, versioned inventory from local bond data exports."""

import argparse
import json
import sqlite3
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from bond_intelligence.application.bond_catalog import build_catalog
from bond_intelligence.infrastructure.market_data.catalog_storage import (
    load_catalog,
    save_catalog,
)
from bond_intelligence.infrastructure.market_data.iss_catalog import MAX_REFERENCE_BYTES
from bond_intelligence.infrastructure.market_data.izi_bundle import MAX_BYTES


def _inputs(paths: list[Path], per_file: int) -> tuple[bytes, ...]:
    if len(paths) > 100:
        raise ValueError("Too many inputs")
    remaining = 32 * 1024 * 1024
    result = []
    for path in paths:
        limit = min(per_file, remaining)
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Catalog input size exceeds its limit")
        result.append(data)
        remaining -= len(data)
    return tuple(result)


def _database(path: Path) -> Path:
    root = Path.cwd() / "data"
    path = path.absolute()
    if (
        root.resolve() != root
        or path.parent != root
        or path.resolve() != path
        or path.suffix.lower() not in {".sqlite", ".sqlite3", ".db"}
        or ":" in path.name
        or path.is_reserved()
    ):
        raise ValueError("Use a local database file directly under data/")
    return path


def _day(value: str) -> date:
    result = date.fromisoformat(value)
    if value != result.isoformat():
        raise ValueError("Expected YYYY-MM-DD")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="Validate local MOEX and IZI JSON")
    build.add_argument("--as-of", required=True, type=_day)
    build.add_argument("--reference", type=Path, nargs="+", required=True)
    build.add_argument("--extended", action="store_true", help="Extended ISS JSON")
    build.add_argument("--cards", type=Path, nargs="+", default=[])
    build.add_argument("--db", type=Path)
    show = commands.add_parser("show", help="Read a previously saved snapshot")
    show.add_argument("--snapshot-id", required=True)
    show.add_argument("--db", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "show":
            snapshot_id = args.snapshot_id
            report = load_catalog(_database(args.db), snapshot_id)
        else:
            report = build_catalog(
                _inputs(args.reference, MAX_REFERENCE_BYTES),
                as_of=args.as_of,
                card_files=_inputs(args.cards, MAX_BYTES),
                extended=args.extended,
            )
            snapshot_id = None
            if args.db is not None:
                db = _database(args.db)
                db.parent.mkdir(mode=0o700, exist_ok=True)
                snapshot_id = save_catalog(db, report)
    except OSError:
        parser.error("Cannot read a local input or store the catalog snapshot")
    except (ValueError, TypeError, RecursionError, RuntimeError, sqlite3.Error):
        parser.error(
            "Cannot build or read the catalog. Check the date, export schemas, "
            "input limits, repeated listings and local database path."
        )
    print(json.dumps({**report, "snapshot_id": snapshot_id}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
