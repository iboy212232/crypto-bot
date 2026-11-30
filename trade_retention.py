"""Retencja zamkniętych transakcji w plikach CSV (paper i LIVE).

Ustawienie ``TRADE_RETENTION_DAYS`` (dni, liczba >= 0; 0 = nie usuwaj nic).
Bot raz na dobę usuwa wiersze starsze niż N dni z ``DEX_TRADES_FILE`` i
``DEX_LIVE_TRADES_FILE``, licząc po kolumnie ``ts`` (czas zamknięcia).

Zasady bezpieczeństwa:
- wiersz z nieczytelnym ``ts`` NIE jest usuwany (nie wiemy, ile ma lat);
- wiersze zachowują oryginalny format (także mieszany stary/nowy) i nagłówek;
- przed każdym usunięciem powstaje kopia ``<plik>.bak.<znacznik>``;
- zapis jest atomowy (plik tymczasowy + ``os.replace``).

Nie dotyczy: ledger SQLite (niemutowalny z założenia, audyt), log decyzji LIVE
(``dex_live_decisions.jsonl``, ślad audytowy) ani ``wallet_snapshots`` (własne
narzędzie: ``tools/wallet_retention.py``).

Ręcznie (domyślnie podgląd)::

    python tools/trade_retention.py --file dex_trades.csv --days 30
    python tools/trade_retention.py --file dex_trades.csv --days 30 --apply
"""

from __future__ import annotations

import csv
import os
import stat
import tempfile
from datetime import datetime, timezone

from paper_trades import LEGACY_PAPER_TRADE_FIELDS, PAPER_TRADE_FIELDS, _make_backup

SECONDS_PER_DAY = 86400.0


def parse_retention_days(raw) -> float:
    """Waliduje wartość z env. Puste = 0 (wyłączone). Ujemne lub nie-liczba = błąd."""
    text = ("" if raw is None else str(raw)).strip()
    if not text:
        return 0.0
    try:
        days = float(text)
    except ValueError:
        raise ValueError(f"TRADE_RETENTION_DAYS={raw!r}: oczekiwano liczby dni (np. 30)")
    if days != days or days < 0:  # NaN lub ujemne
        raise ValueError(f"TRADE_RETENTION_DAYS={raw!r}: musi być >= 0")
    return days


def _ts_index(header, raw):
    """Indeks kolumny ``ts`` dla danego wiersza; None gdy nie da się ustalić."""
    if "ts" in header and len(raw) == len(header):
        return header.index("ts")
    # Stary format paper (8 kolumn) zaczyna się od ``ts``, kanoniczny ma ``trade_id`` na początku.
    if tuple(header) == PAPER_TRADE_FIELDS and len(raw) == len(LEGACY_PAPER_TRADE_FIELDS):
        return LEGACY_PAPER_TRADE_FIELDS.index("ts")
    return None


def _ts_value(raw, index):
    if index is None or index >= len(raw):
        return None
    try:
        return float(raw[index])
    except (TypeError, ValueError):
        return None


def prune_csv_by_ts(path, days, now=None, apply=False):
    """Usuwa wiersze z ``ts`` starszym niż ``days`` dni. Zwraca raport (dict).

    ``days`` <= 0 nic nie robi. Brak pliku = pusty raport. Bez ``apply`` tylko liczy.
    """
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    report = dict(path=os.fspath(path), days=days, applied=False, rows_in=0,
                  removed=0, kept=0, kept_unknown_ts=0, backup=None,
                  cutoff_utc=None, error=None)
    if days <= 0 or not os.path.isfile(path):
        return report
    cutoff = now - days * SECONDS_PER_DAY
    report["cutoff_utc"] = datetime.fromtimestamp(cutoff, timezone.utc).isoformat()
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        report["error"] = f"nie można odczytać: {exc}"
        return report
    if not rows:
        return report
    header = [cell.strip() for cell in rows[0]]
    kept_rows = []
    for raw in rows[1:]:
        if not raw or not any(cell.strip() for cell in raw):
            continue
        report["rows_in"] += 1
        ts = _ts_value(raw, _ts_index(header, raw))
        if ts is None:
            report["kept_unknown_ts"] += 1
            kept_rows.append(raw)
        elif ts >= cutoff:
            kept_rows.append(raw)
        else:
            report["removed"] += 1
    report["kept"] = len(kept_rows)
    if not apply or report["removed"] == 0:
        return report
    report["backup"] = _make_backup(path)
    _atomic_rewrite(path, rows[0], kept_rows)
    report["applied"] = True
    return report


def _atomic_rewrite(path, header_row, rows):
    target = os.fspath(path)
    directory = os.path.dirname(os.path.abspath(target))
    fd, tmp = tempfile.mkstemp(prefix=".retention.", suffix=".tmp", dir=directory)
    try:
        os.chmod(tmp, stat.S_IMODE(os.stat(target).st_mode))
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(header_row)
            writer.writerows(rows)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        tmp = None
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def prune_configured(paths, days, log=None):
    """Wywoływane przez bota: czyści każdy plik i zwraca listę raportów."""
    reports = []
    for path in paths:
        report = prune_csv_by_ts(path, days, apply=True)
        reports.append(report)
        if log is not None and (report["removed"] or report["error"]):
            log(report)
    return reports
