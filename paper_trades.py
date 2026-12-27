"""A fixed CSV contract for paper trading (``dex_trades.csv``) and a safe migration.

The module knows no live trading: ``dex_live_trades.csv`` has its own, independent writer
w ``dex_bot.Engine._write_live`` and uses none of the field lists below.

Running the migrator (preview only by default)::

    python paper_trades.py --file dex_trades.csv --dry-run
    python paper_trades.py --file dex_trades.csv --apply

The compatibility rule for the old 8-column header: fields present in the old
format are copied under the same names, and fields added later get
an empty value. No trade_id, pool, prices and volumes are not synthesised.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import shutil
import stat
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# The canonical list of paper fields: order and names from where the record is created
# w dex_bot.Engine._close_position. We do not share it with the live writer.
PAPER_TRADE_FIELDS = (
    "trade_id", "ts", "arm", "name", "mint", "pool",
    "entry_ts", "entry_price", "exit_price", "qty", "usd",
    "pnl_usd", "pnl_pct", "reason", "hold_min",
)

# A supported historical header (before the trade identifier was added
# and entry/exit data).
LEGACY_PAPER_TRADE_FIELDS = (
    "ts", "arm", "name", "mint", "pnl_usd", "pnl_pct", "reason", "hold_min",
)

# Fields that may be None in the current paper record (stay
# saved as an empty CSV field). The other fields must have a value.
OPTIONAL_PAPER_TRADE_FIELDS = frozenset({"pool", "entry_ts", "entry_price", "qty"})

# An explicit compatibility rule: fields missing in the old format get "".
LEGACY_COMPATIBILITY_DEFAULTS = {
    name: "" for name in PAPER_TRADE_FIELDS if name not in LEGACY_PAPER_TRADE_FIELDS
}


class PaperTradeSchemaError(ValueError):
    """A mismatch of the record or header with the paper CSV contract."""


def normalize_paper_row(row):
    """Validates a record and returns it in the canonical field order.

    A missing required key, an unknown key or None in a mandatory field
    end with an explicit error. We do not modify the passed dictionary.
    """
    if not isinstance(row, Mapping):
        raise PaperTradeSchemaError(f"expected a dictionary, got {type(row).__name__}")
    missing = [name for name in PAPER_TRADE_FIELDS if name not in row]
    if missing:
        raise PaperTradeSchemaError(f"missing required paper fields: {', '.join(missing)}")
    unknown = [str(name) for name in row if name not in PAPER_TRADE_FIELDS]
    if unknown:
        raise PaperTradeSchemaError(f"unknown paper fields (the schema must not change): {', '.join(sorted(unknown))}")
    canonical = {}
    for name in PAPER_TRADE_FIELDS:
        value = row[name]
        if value is None:
            if name not in OPTIONAL_PAPER_TRADE_FIELDS:
                raise PaperTradeSchemaError(f"required paper field {name!r} has the value None")
            value = ""
        canonical[name] = value
    return canonical


def _read_header(path):
    """Returns the header as a tuple; None means a new/empty file."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            first = next(csv.reader(fh), None)
    except FileNotFoundError:
        return None
    if not first:
        return None
    first[0] = first[0].lstrip("\ufeff")
    return tuple(first)


def append_paper_trade(path, row):
    """Appends one validated record to the paper file.

    A new file gets the canonical header. An existing file with a different header
    is rejected with an explicit error instead of a silent column shift —
    the migration must be run separately (never automatically at startup).
    """
    canonical = normalize_paper_row(row)          # validation before every I/O
    target = os.fspath(path)
    header = _read_header(target)
    new = header is None
    if not new and header != PAPER_TRADE_FIELDS:
        raise PaperTradeSchemaError(
            f"{target}: unsupported paper header {list(header)!r}; "
            f"expected {list(PAPER_TRADE_FIELDS)!r}. "
            "Run the migrator (first --dry-run) before writing."
        )
    with open(target, "a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(PAPER_TRADE_FIELDS))
        if new:
            writer.writeheader()
        writer.writerow(canonical)
    return target


@dataclass
class MigrationReport:
    """Migration report: always reports the input, the migration, skips and errors."""

    path: str
    source_header: tuple | None = None
    target_header: tuple = PAPER_TRADE_FIELDS
    status: str = "aborted"          # dry-run | migrated | already-current | aborted
    rows_in: int = 0
    rows_migrated: int = 0
    rows_unchanged: int = 0
    rows_skipped: int = 0
    errors: list[str] = field(default_factory=list)
    backup_path: str | None = None
    output_path: str | None = None
    changed: bool = False

    def summary(self):
        lines = [
            f"status: {self.status}",
            f"file: {self.path}",
            f"header: {list(self.source_header) if self.source_header else None}",
            f"rows in: {self.rows_in}",
            f"rows migrated: {self.rows_migrated}",
            f"rows unchanged: {self.rows_unchanged}",
            f"rows skipped: {self.rows_skipped}",
            f"errors: {len(self.errors)}",
        ]
        lines.extend(f"  - {err}" for err in self.errors)
        if self.backup_path:
            lines.append(f"backup: {self.backup_path}")
        if self.output_path:
            lines.append(f"output: {self.output_path}")
        return "\n".join(lines)


def _make_backup(path):
    """A copy of the original with a unique marker; never overwrites the backup."""
    source_stat = os.stat(path)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    base = f"{path}.bak.{stamp}"
    for attempt in range(1000):
        candidate = base if attempt == 0 else f"{base}.{attempt}"
        try:
            fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                         stat.S_IMODE(source_stat.st_mode))
        except FileExistsError:
            continue
        try:
            with open(path, "rb") as src, os.fdopen(fd, "wb") as dst:
                shutil.copyfileobj(src, dst)
            shutil.copystat(path, candidate)
        except Exception:
            try:
                os.unlink(candidate)
            except OSError:
                pass
            raise
        return candidate
    raise PaperTradeSchemaError(f"could not create a unique backup for {path}")


def _atomic_write(path, rows):
    """Write to a temporary file in the same directory + fsync + os.replace."""
    target = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        # mkstemp creates a 0600 file - we keep the permissions of the original.
        os.chmod(tmp, stat.S_IMODE(os.stat(target).st_mode))
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(PAPER_TRADE_FIELDS))
            writer.writeheader()
            writer.writerows(rows)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        tmp = None
        try:  # best effort: persisting the entry to the directory
            dir_fd = os.open(str(target.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _looks_canonical(row):
    """Whether the 15 row values make sense in the PAPER order_TRADE_FIELDS."""
    try:
        for name in ("ts", "exit_price", "usd", "pnl_usd", "pnl_pct", "hold_min"):
            float(row[name])
        for name in ("entry_ts", "entry_price", "qty"):  # optional
            if row[name]:
                float(row[name])
    except ValueError:
        return False
    return all(row[name] for name in ("trade_id", "arm", "name", "mint", "reason"))


def migrate_paper_trades(path, apply=False):
    """Migrates the old paper CSV to the canonical schema.

    By default (``apply=False``) writes nothing and makes no backup. With
    ``apply=True`` makes a backup, writes a temporary file and atomically replaces
    the original. Every row error or an unsupported header aborts the migration
    without replacing the file.
    """
    target = os.fspath(path)
    report = MigrationReport(path=target)
    if not os.path.isfile(target):
        report.errors.append(f"the file does not exist: {target}")
        return report

    with open(target, newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        raw_rows = list(reader)
    if header:
        header[0] = header[0].lstrip("\ufeff")
    report.source_header = tuple(header) if header else None
    report.rows_in = len(raw_rows)

    if report.source_header == PAPER_TRADE_FIELDS:
        report.status = "already-current"
        report.rows_unchanged = report.rows_in
        report.output_path = target
        return report

    if report.source_header != LEGACY_PAPER_TRADE_FIELDS:
        report.errors.append(
            f"unsupported header: {list(report.source_header)!r}; "
            f"supported: {list(LEGACY_PAPER_TRADE_FIELDS)!r} "
            f"and the target {list(PAPER_TRADE_FIELDS)!r}"
        )
        return report

    migrated = []
    for lineno, raw in enumerate(raw_rows, start=2):
        if not raw:
            report.rows_skipped += 1
            continue
        if len(raw) == len(PAPER_TRADE_FIELDS):
            # A mixed file: an older bot version appended full 15-field
            # records under the 8-field header. We map them only when the fields
            # numeric fields and the exit reason confirm the canonical order.
            row = dict(zip(PAPER_TRADE_FIELDS, raw))
            if not _looks_canonical(row):
                report.errors.append(
                    f"row {lineno}: {len(raw)} columns, but the values do not match "
                    "to the paper schema — there is no safe mapping"
                )
                continue
            migrated.append(row)
            continue
        if len(raw) != len(report.source_header):
            report.errors.append(
                f"row {lineno}: expected {len(report.source_header)} columns, "
                f"got {len(raw)} — there is no safe mapping"
            )
            continue
        source = dict(zip(report.source_header, raw))
        row = dict(LEGACY_COMPATIBILITY_DEFAULTS)
        row.update({name: source[name] for name in LEGACY_PAPER_TRADE_FIELDS})
        migrated.append(normalize_paper_row(row))

    if report.errors:
        return report

    report.rows_migrated = len(migrated)
    if not apply:
        report.status = "dry-run"
        report.changed = True
        return report

    try:
        report.backup_path = _make_backup(target)
        _atomic_write(target, migrated)
    except Exception as exc:
        report.status = "aborted"
        report.errors.append(f"write interrupted: {exc}")
        return report
    report.status = "migrated"
    report.changed = True
    report.output_path = target
    return report


# --- read (the bot and dashboard readers) ----------------------------------------

_REQUIRED_NUMERIC = ("ts", "pnl_usd", "pnl_pct")
_OPTIONAL_NUMERIC = ("entry_ts", "entry_price", "exit_price", "qty", "usd", "hold_min")
_REQUIRED_TEXT = ("arm", "reason")


def _number(value):
    """A finite number or None (bool, empty and text are not numbers)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def validate_paper_record(row):
    """None for a valid PAPER record, otherwise a readable reason."""
    for name in _REQUIRED_TEXT:
        if not str(row.get(name) or "").strip():
            return f"empty required field {name!r}"
    for name in _REQUIRED_NUMERIC:
        if _number(row.get(name)) is None:
            return f"pole {name!r} is not a number: {row.get(name)!r}"
    if _number(row["ts"]) <= 0:
        return f"ts must be positive, is {row['ts']!r}"
    for name in _OPTIONAL_NUMERIC:
        raw = row.get(name)
        if raw not in (None, "") and _number(raw) is None:
            return f"pole {name!r} is not a number: {raw!r}"
    return None


@dataclass
class PaperLoadResult:
    """Read result: valid records in file order and a rejection report.

    ``rows`` are dictionaries in the canonical schema (values as text, like in the CSV).
    ``ordinals`` numbers every non-empty data row (1..N), also a rejected one,
    so the stable identifier of the old records does not shift because of errors.
    ``legacy_count`` i ``canonical_count`` count valid records by format.
    """

    rows: list = field(default_factory=list)
    ordinals: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    legacy_count: int = 0
    canonical_count: int = 0


def load_paper_trades(path):
    """Reads dex_trades.csv tolerantly: old, new and mixed format.

    The row format follows from the number of columns (8 = historical, 15 = canonical),
    and not from the file header, so a mixed file reads correctly. Every row
    is validated separately: a bad row goes to ``errors`` with the line number,
    and the valid rows around it are kept. A missing file is an empty result.
    """
    result = PaperLoadResult()
    target = os.fspath(path)
    if not os.path.isfile(target):
        return result
    try:
        with open(target, newline="", encoding="utf-8-sig") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if not header:
                return result
            header = tuple(name.strip() for name in header)
            if header not in (PAPER_TRADE_FIELDS, LEGACY_PAPER_TRADE_FIELDS):
                result.errors.append(
                    f"unsupported header {list(header)!r}; file skipped")
                return result
            ordinal = 0
            for lineno, raw in enumerate(reader, start=2):
                if not raw or not any(cell.strip() for cell in raw):
                    continue
                ordinal += 1
                if len(raw) == len(PAPER_TRADE_FIELDS):
                    row = dict(zip(PAPER_TRADE_FIELDS, raw))
                    fmt = "canonical"
                elif len(raw) == len(LEGACY_PAPER_TRADE_FIELDS):
                    row = dict(LEGACY_COMPATIBILITY_DEFAULTS)
                    row.update(zip(LEGACY_PAPER_TRADE_FIELDS, raw))
                    fmt = "legacy"
                else:
                    result.errors.append(
                        f"row {lineno}: {len(raw)} columns, expected "
                        f"{len(LEGACY_PAPER_TRADE_FIELDS)} or {len(PAPER_TRADE_FIELDS)}")
                    continue
                problem = validate_paper_record(row)
                if problem:
                    result.errors.append(f"row {lineno}: {problem}")
                    continue
                result.rows.append(row)
                result.ordinals.append(ordinal)
                if fmt == "legacy":
                    result.legacy_count += 1
                else:
                    result.canonical_count += 1
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        result.errors.append(f"cannot read the file: {exc}")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="A safe migration of dex_trades.csv to a fixed paper schema."
    )
    parser.add_argument("--file", default="dex_trades.csv", help="path to dex_trades.csv")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="preview only (default)")
    mode.add_argument("--apply", action="store_true", help="explicitly run the migration with a backup")
    args = parser.parse_args(argv)

    report = migrate_paper_trades(args.file, apply=args.apply)
    print(report.summary())
    return 2 if report.status == "aborted" else 0


if __name__ == "__main__":
    sys.exit(main())
