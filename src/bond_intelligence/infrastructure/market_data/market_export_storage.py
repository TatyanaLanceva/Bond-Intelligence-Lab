"""Publish complete market export bundles and preview local retention."""

import csv
import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

_FORMAT = "bond-market-export-v1"
_MANIFEST = "manifest.json"
_CSV_FILES = ("latest.csv", "history.csv")
_FILE_LIMITS = {_MANIFEST: 64 * 1024, **dict.fromkeys(_CSV_FILES, 4 * 1024 * 1024)}
_BUNDLE_NAME = re.compile(r"market-[0-9]{4}-[0-9]{2}-[0-9]{2}-[a-f0-9]{64}")


@dataclass(frozen=True)
class _Package:
    name: str
    session_date: date
    generated_at: datetime
    synthetic: bool

    @property
    def order(self) -> tuple[date, datetime, str]:
        return self.session_date, self.generated_at, self.name


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate market manifest field")
        result[key] = value
    return result


def _invalid_constant(_: str) -> object:
    raise ValueError("Invalid numeric constant in market manifest")


def _day(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("Expected an ISO session date")
    day = date.fromisoformat(value)
    if value != day.isoformat():
        raise ValueError("Expected a YYYY-MM-DD session date")
    return day


def _generation_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Expected an ISO UTC generation time")
    generated = datetime.fromisoformat(value)
    if generated.utcoffset() != timedelta(0):
        raise ValueError("Expected UTC generation time")
    return generated.astimezone(UTC)


def _is_link(path: Path) -> bool:
    """Include Windows junctions, which Path.is_symlink misses in Python 3.11."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(
        attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _csv_extent(data: bytes) -> tuple[list[str], list[list[str]]]:
    try:
        reader = csv.reader(StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, [])
        if (
            not {"secid", "boardid", "trade_date"}.issubset(header)
            or any(not name for name in header)
            or len(set(header)) != len(header)
        ):
            raise ValueError("Invalid market CSV header")
        rows = []
        for row in reader:
            if len(row) != len(header):
                raise ValueError("Invalid market CSV row")
            rows.append(row)
        return header, rows
    except (UnicodeError, csv.Error) as exc:
        raise ValueError("Invalid market CSV") from exc


def _validate_grid(
    header: list[str],
    latest: list[list[str]],
    history: list[list[str]],
    dates: list[str],
) -> None:
    secid, board, day = map(header.index, ("secid", "boardid", "trade_date"))
    pairs = {(row[secid], row[board]) for row in latest}
    if len(pairs) != len(latest) or any(row[day] != dates[-1] for row in latest):
        raise ValueError("Invalid latest listing or session")
    keys = {(row[secid], row[board], row[day]) for row in history}
    if (
        len(keys) != len(history)
        or keys != {(s, b, d) for s, b in pairs for d in dates}
        or sorted(latest) != sorted(row for row in history if row[day] == dates[-1])
    ):
        raise ValueError("Market export session grid is inconsistent")


def _validate(payloads: dict[str, bytes]) -> _Package:
    if not isinstance(payloads, dict) or payloads.keys() != _FILE_LIMITS.keys():
        raise ValueError("Unexpected market export files")
    for name, limit in _FILE_LIMITS.items():
        data = payloads[name]
        if not isinstance(data, bytes) or not 1 <= len(data) <= limit:
            raise ValueError("Invalid market export file size")
    manifest_bytes = payloads[_MANIFEST]
    try:
        manifest = json.loads(
            manifest_bytes.decode("utf-8"),
            object_pairs_hook=_unique_fields,
            parse_constant=_invalid_constant,
        )
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid market manifest") from exc
    if (
        not isinstance(manifest, dict)
        or manifest.get("format_version") != _FORMAT
        or manifest.get("status") != "complete"
        or type(manifest.get("synthetic")) is not bool
    ):
        raise ValueError("Unrecognized or incomplete market manifest")
    generated_at = _generation_time(manifest.get("generated_at"))
    session_date = _day(manifest.get("session_date"))
    dates = manifest.get("session_dates")
    if not isinstance(dates, list) or len(dates) != 5:
        raise ValueError("Expected five session dates")
    days = [_day(day) for day in dates]
    if days != sorted(set(days)) or days[-1] != session_date:
        raise ValueError("Inconsistent market session dates")

    expected = manifest.get("files")
    if not isinstance(expected, dict) or set(expected) != set(_CSV_FILES):
        raise ValueError("Invalid market file manifest")
    headers: dict[str, list[str]] = {}
    rows_by_file: dict[str, list[list[str]]] = {}
    for name in _CSV_FILES:
        entry = expected[name]
        data = payloads[name]
        if (
            not isinstance(entry, dict)
            or type(entry.get("bytes")) is not int
            or entry["bytes"] != len(data)
            or type(entry.get("rows")) is not int
            or entry["rows"] <= 0
            or entry.get("sha256") != sha256(data).hexdigest()
        ):
            raise ValueError("Market file differs from its manifest")
        headers[name], rows_by_file[name] = _csv_extent(data)
        if len(rows_by_file[name]) != entry["rows"]:
            raise ValueError("Market CSV row count differs from its manifest")
    if headers["latest.csv"] != headers["history.csv"]:
        raise ValueError("Market CSV schemas disagree")
    _validate_grid(
        headers["latest.csv"],
        rows_by_file["latest.csv"],
        rows_by_file["history.csv"],
        dates,
    )

    return _Package(
        f"market-{session_date}-{sha256(manifest_bytes).hexdigest()}",
        session_date,
        generated_at,
        manifest["synthetic"],
    )


def _read_bundle(path: Path) -> tuple[dict[str, bytes], _Package]:
    if not _BUNDLE_NAME.fullmatch(path.name) or _is_link(path) or not path.is_dir():
        raise ValueError("Invalid market export directory")
    if {member.name for member in path.iterdir()} != _FILE_LIMITS.keys():
        raise ValueError("Unexpected market export members")
    payloads = {}
    for name, limit in _FILE_LIMITS.items():
        member = path / name
        if _is_link(member) or not member.is_file():
            raise ValueError("Expected a regular market export file")
        with member.open("rb") as stream:
            payloads[name] = stream.read(limit + 1)
    package = _validate(payloads)
    if package.name != path.name:
        raise ValueError("Market export directory digest does not match")
    return payloads, package


def read_market_bundle(path: Path) -> dict[str, bytes]:
    """Read only a complete bundle whose name and file hashes match."""
    payloads, _ = _read_bundle(Path(path))
    return payloads


def _check_destination(destination: Path, payloads: dict[str, bytes]) -> None:
    if read_market_bundle(destination) != payloads:
        raise ValueError("Existing market export differs from the requested bundle")


def save_market_bundle(root: Path, payloads: dict[str, bytes]) -> Path:
    """Stage a new bundle locally and publish it with one directory rename."""
    package = _validate(payloads)
    root = Path(root)
    if _is_link(root):
        raise ValueError("Expected a real market export root")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = root / package.name
    if _is_link(destination) or destination.exists():
        _check_destination(destination, payloads)
        return destination
    with TemporaryDirectory(dir=root, prefix=".market-") as directory:
        staged = Path(directory) / package.name
        staged.mkdir(mode=0o700)
        for name in (*_CSV_FILES, _MANIFEST):
            with (staged / name).open("xb") as stream:
                stream.write(payloads[name])
                stream.flush()
                os.fsync(stream.fileno())
        # A concurrent publisher can only have created a complete directory.
        if _is_link(destination) or destination.exists():
            _check_destination(destination, payloads)
        else:
            try:
                staged.rename(destination)
            except OSError:
                if not _is_link(destination) and not destination.exists():
                    raise
                _check_destination(destination, payloads)
    return destination


def plan_market_cleanup(
    root: Path, *, now: datetime, keep_days: int = 30
) -> list[dict[str, str]]:
    """Preview expired verified bundles, retaining the newest of each data kind."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("Expected a timezone-aware cleanup time")
    if type(keep_days) is not int or keep_days < 1:
        raise ValueError("Expected a positive retention period")
    now = now.astimezone(UTC)
    try:
        cutoff = now - timedelta(days=keep_days)
    except OverflowError as exc:
        raise ValueError("Retention period is outside the datetime range") from exc
    root = Path(root)
    if _is_link(root):
        raise ValueError("Expected a real market export root")
    if not root.exists():
        return []
    packages = []
    for path in root.iterdir():
        if not _BUNDLE_NAME.fullmatch(path.name):
            continue
        try:
            _, package = _read_bundle(path)
        except (ValueError, OSError):
            continue
        if package.generated_at <= now:
            packages.append(package)
    latest: dict[bool, _Package] = {}
    for package in sorted(packages, key=lambda member: member.order):
        latest[package.synthetic] = package
    return [
        {
            "package": package.name,
            "session_date": package.session_date.isoformat(),
            "generated_at": package.generated_at.isoformat(),
        }
        for package in sorted(packages, key=lambda member: member.order)
        if package.generated_at < cutoff and package != latest[package.synthetic]
    ]
