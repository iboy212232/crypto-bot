"""Stały kontrakt CSV dla paper trading (``dex_trades.csv``) i bezpieczna migracja.

Moduł nie zna live tradingu: ``dex_live_trades.csv`` ma własny, niezależny writer
w ``dex_bot.Engine._write_live`` i nie używa żadnej z poniższych list pól.

Uruchomienie migratora (domyślnie tylko podgląd)::

    python paper_trades.py --file dex_trades.csv --dry-run
    python paper_trades.py --file dex_trades.csv --apply

Zasada kompatybilności dla starego 8-kolumnowego nagłówka: pola obecne w starym
formacie są kopiowane pod tymi samymi nazwami, a pola dodane później dostają
pustą wartość. Żadne trade_id, pool, ceny ani wolumeny nie są syntetyzowane.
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

# Kanoniczna lista pól paper: kolejność i nazwy z miejsca tworzenia rekordu
# w dex_bot.Engine._close_position. Nie współdzielimy jej z writerem live.
PAPER_TRADE_FIELDS = (
    "trade_id", "ts", "arm", "name", "mint", "pool",
    "entry_ts", "entry_price", "exit_price", "qty", "usd",
    "pnl_usd", "pnl_pct", "reason", "hold_min",
)

# Obsługiwany historyczny nagłówek (przed dodaniem identyfikatora transakcji
# i danych wejścia/wyjścia).
LEGACY_PAPER_TRADE_FIELDS = (
    "ts", "arm", "name", "mint", "pnl_usd", "pnl_pct", "reason", "hold_min",
)

# Pola, które w aktualnym rekordzie paper mogą mieć wartość None (zostają
# zapisane jako pusty pole CSV). Pozostałe pola muszą mieć wartość.
OPTIONAL_PAPER_TRADE_FIELDS = frozenset({"pool", "entry_ts", "entry_price", "qty"})

# Jawna reguła kompatybilności: brakujące w starym formacie pola dostają "".
LEGACY_COMPATIBILITY_DEFAULTS = {
    name: "" for name in PAPER_TRADE_FIELDS if name not in LEGACY_PAPER_TRADE_FIELDS
}


class PaperTradeSchemaError(ValueError):
    """Niezgodność rekordu lub nagłówka z kontraktem paper CSV."""


def normalize_paper_row(row):
    """Waliduje rekord i zwraca go w kanonicznej kolejności pól.

    Brak wymaganego klucza, nieznany klucz albo None w polu obowiązkowym
    kończą się jawnym błędem. Nie modyfikujemy przekazanego słownika.
    """
    if not isinstance(row, Mapping):
        raise PaperTradeSchemaError(f"oczekiwano słownika, dostano {type(row).__name__}")
    missing = [name for name in PAPER_TRADE_FIELDS if name not in row]
    if missing:
        raise PaperTradeSchemaError(f"brak wymaganych pól paper: {', '.join(missing)}")
    unknown = [str(name) for name in row if name not in PAPER_TRADE_FIELDS]
    if unknown:
        raise PaperTradeSchemaError(f"nieznane pola paper (schemat nie może się zmienić): {', '.join(sorted(unknown))}")
    canonical = {}
    for name in PAPER_TRADE_FIELDS:
        value = row[name]
        if value is None:
            if name not in OPTIONAL_PAPER_TRADE_FIELDS:
                raise PaperTradeSchemaError(f"wymagane pole paper {name!r} ma wartość None")
            value = ""
        canonical[name] = value
    return canonical


def _read_header(path):
    """Zwraca nagłówek jako krotkę; None oznacza nowy/pusty plik."""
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
    """Dopisuje jeden zwalidowany rekord do pliku paper.

    Nowy plik dostaje kanoniczny nagłówek. Istniejący plik z innym nagłówkiem
    jest odrzucany z jawnym błędem zamiast cichego przesunięcia kolumn —
    migrację trzeba uruchomić osobno (nigdy automatycznie przy starcie).
    """
    canonical = normalize_paper_row(row)          # walidacja przed każdym I/O
    target = os.fspath(path)
    header = _read_header(target)
    new = header is None
    if not new and header != PAPER_TRADE_FIELDS:
        raise PaperTradeSchemaError(
            f"{target}: nieobsługiwany nagłówek paper {list(header)!r}; "
            f"oczekiwano {list(PAPER_TRADE_FIELDS)!r}. "
            "Uruchom migrator (najpierw --dry-run) przed zapisem."
        )
    with open(target, "a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(PAPER_TRADE_FIELDS))
        if new:
            writer.writeheader()
        writer.writerow(canonical)
    return target


@dataclass
class MigrationReport:
    """Raport migracji: zawsze raportuje wejście, migrację, pominięcia i błędy."""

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
    """Kopia oryginału z unikalnym znacznikiem; nigdy nie nadpisuje backupu."""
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
    raise PaperTradeSchemaError(f"nie udało się utworzyć unikalnego backupu dla {path}")


def _atomic_write(path, rows):
    """Zapis do pliku tymczasowego w tym samym katalogu + fsync + os.replace."""
    target = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        # mkstemp tworzy plik 0600 - zachowujemy uprawnienia oryginału.
        os.chmod(tmp, stat.S_IMODE(os.stat(target).st_mode))
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(PAPER_TRADE_FIELDS))
            writer.writeheader()
            writer.writerows(rows)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        tmp = None
        try:  # najlepszy wysiłek: utrwalenie wpisu do katalogu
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
    """Czy 15 wartości wiersza ma sens w kolejności PAPER_TRADE_FIELDS."""
    try:
        for name in ("ts", "exit_price", "usd", "pnl_usd", "pnl_pct", "hold_min"):
            float(row[name])
        for name in ("entry_ts", "entry_price", "qty"):  # opcjonalne
            if row[name]:
                float(row[name])
    except ValueError:
        return False
    return all(row[name] for name in ("trade_id", "arm", "name", "mint", "reason"))


def migrate_paper_trades(path, apply=False):
    """Migruje stary paper CSV do kanonicznego schematu.

    Domyślnie (``apply=False``) nic nie zapisuje i nie robi backupu. Przy
    ``apply=True`` robi backup, zapisuje tymczasowy plik i atomowo podmienia
    oryginał. Każdy błąd wiersza lub nieobsługiwany nagłówek przerywa migrację
    bez podmiany pliku.
    """
    target = os.fspath(path)
    report = MigrationReport(path=target)
    if not os.path.isfile(target):
        report.errors.append(f"plik nie istnieje: {target}")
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
            f"nieobsługiwany nagłówek: {list(report.source_header)!r}; "
            f"obsługiwane: {list(LEGACY_PAPER_TRADE_FIELDS)!r} "
            f"oraz docelowy {list(PAPER_TRADE_FIELDS)!r}"
        )
        return report

    migrated = []
    for lineno, raw in enumerate(raw_rows, start=2):
        if not raw:
            report.rows_skipped += 1
            continue
        if len(raw) == len(PAPER_TRADE_FIELDS):
            # Plik mieszany: starsza wersja bota dopisywała pełne 15-polowe
            # rekordy pod 8-polowym nagłówkiem. Mapujemy je tylko, gdy pola
            # liczbowe i powód wyjścia potwierdzają kanoniczną kolejność.
            row = dict(zip(PAPER_TRADE_FIELDS, raw))
            if not _looks_canonical(row):
                report.errors.append(
                    f"wiersz {lineno}: {len(raw)} kolumn, ale wartości nie pasują "
                    "do schematu paper — brak bezpiecznego mapowania"
                )
                continue
            migrated.append(row)
            continue
        if len(raw) != len(report.source_header):
            report.errors.append(
                f"wiersz {lineno}: oczekiwano {len(report.source_header)} kolumn, "
                f"dostano {len(raw)} — brak bezpiecznego mapowania"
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
        report.errors.append(f"zapis przerwany: {exc}")
        return report
    report.status = "migrated"
    report.changed = True
    report.output_path = target
    return report


# --- odczyt (czytniki bota i panelu) ----------------------------------------

_REQUIRED_NUMERIC = ("ts", "pnl_usd", "pnl_pct")
_OPTIONAL_NUMERIC = ("entry_ts", "entry_price", "exit_price", "qty", "usd", "hold_min")
_REQUIRED_TEXT = ("arm", "reason")


def _number(value):
    """Liczba skończona albo None (bool, puste i tekst nie są liczbami)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def validate_paper_record(row):
    """None dla poprawnego rekordu PAPER, w przeciwnym razie czytelny powód."""
    for name in _REQUIRED_TEXT:
        if not str(row.get(name) or "").strip():
            return f"puste wymagane pole {name!r}"
    for name in _REQUIRED_NUMERIC:
        if _number(row.get(name)) is None:
            return f"pole {name!r} nie jest liczbą: {row.get(name)!r}"
    if _number(row["ts"]) <= 0:
        return f"ts musi być dodatni, jest {row['ts']!r}"
    for name in _OPTIONAL_NUMERIC:
        raw = row.get(name)
        if raw not in (None, "") and _number(raw) is None:
            return f"pole {name!r} nie jest liczbą: {raw!r}"
    return None


@dataclass
class PaperLoadResult:
    """Wynik odczytu: poprawne rekordy w kolejności pliku i raport odrzuceń.

    ``rows`` to słowniki w kanonicznym schemacie (wartości jako tekst, jak w CSV).
    ``ordinals`` numeruje każdy niepusty wiersz danych (1..N), także odrzucony,
    więc stabilny identyfikator starych rekordów nie przesuwa się przez błędy.
    ``legacy_count`` i ``canonical_count`` liczą poprawne rekordy wg formatu.
    """

    rows: list = field(default_factory=list)
    ordinals: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    legacy_count: int = 0
    canonical_count: int = 0


def load_paper_trades(path):
    """Czyta dex_trades.csv tolerancyjnie: starszy, nowy i mieszany format.

    Format wiersza wynika z liczby kolumn (8 = historyczny, 15 = kanoniczny),
    a nie z nagłówka pliku, więc plik mieszany czyta się poprawnie. Każdy wiersz
    jest walidowany osobno: błędny wiersz trafia do ``errors`` z numerem linii,
    a poprawne wiersze wokół niego są zachowane. Brak pliku to pusty wynik.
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
                    f"nieobsługiwany nagłówek {list(header)!r}; plik pominięty")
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
                        f"wiersz {lineno}: {len(raw)} kolumn, oczekiwano "
                        f"{len(LEGACY_PAPER_TRADE_FIELDS)} lub {len(PAPER_TRADE_FIELDS)}")
                    continue
                problem = validate_paper_record(row)
                if problem:
                    result.errors.append(f"wiersz {lineno}: {problem}")
                    continue
                result.rows.append(row)
                result.ordinals.append(ordinal)
                if fmt == "legacy":
                    result.legacy_count += 1
                else:
                    result.canonical_count += 1
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        result.errors.append(f"nie można odczytać pliku: {exc}")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Bezpieczna migracja dex_trades.csv do stałego schematu paper."
    )
    parser.add_argument("--file", default="dex_trades.csv", help="ścieżka do dex_trades.csv")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="tylko podgląd (domyślnie)")
    mode.add_argument("--apply", action="store_true", help="jawnie wykonaj migrację z backupem")
    args = parser.parse_args(argv)

    report = migrate_paper_trades(args.file, apply=args.apply)
    print(report.summary())
    return 2 if report.status == "aborted" else 0


if __name__ == "__main__":
    sys.exit(main())
