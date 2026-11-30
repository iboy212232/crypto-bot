"""Jednorazowy import historii PAPER z dex_trades.csv do ledgera. Domyślnie tylko podgląd.

    python tools/import_paper_csv.py --file dex_trades.csv
    python tools/import_paper_csv.py --file dex_trades.csv --apply

Import jest idempotentny: wiersz o tym samym numerze źródłowym nie powstaje drugi raz.
Przy ``--apply`` ledger zostaje utworzony, jeśli go nie ma. Bot musi być zatrzymany
albo nie trzymać ledgera (repozytorium piszące jest pojedyncze).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.ml_base.trade_repository import (  # noqa: E402
    LedgerError,
    SqliteTradeRepository,
    default_ledger_path,
    initialize_ledger,
)
from paper_trades import load_paper_trades  # noqa: E402


# Rekordy odłożone przez starego bota (`<plik>.unwritten.jsonl`) dostają numery
# z osobnej przestrzeni, żeby nie kolidować z numerami wierszy CSV.
PARKED_ORDINAL_BASE = 1_000_000


def load_parked(path):
    """Czyta odłożone rekordy. Zwraca (wiersze, numery, odrzucone)."""
    rows, ordinals, rejected = [], [], 0
    if not path.is_file():
        return rows, ordinals, rejected
    with open(path, encoding="utf-8") as fh:
        for index, line in enumerate(fh):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                row = record["row"]
                if not isinstance(row, dict):
                    raise ValueError("row nie jest obiektem")
            except (ValueError, KeyError):
                rejected += 1
                continue
            rows.append(row)
            ordinals.append(PARKED_ORDINAL_BASE + index)
    return rows, ordinals, rejected


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import dex_trades.csv do ledgera PAPER.")
    parser.add_argument("--file", default=os.getenv("DEX_TRADES_FILE", "dex_trades.csv"))
    parser.add_argument("--ledger", help="ścieżka ledgera (domyślnie jak w botie)")
    parser.add_argument("--parked", help="plik odłożonych rekordów (domyślnie <file>.unwritten.jsonl)")
    parser.add_argument("--apply", action="store_true", help="zapisz do ledgera")
    args = parser.parse_args(argv)
    source = Path(args.file)
    if not source.is_file():
        parser.error(f"brak pliku: {source}")
    ledger_path = Path(args.ledger) if args.ledger else default_ledger_path()

    loaded = load_paper_trades(source)
    parked_path = Path(args.parked) if args.parked else Path(f"{source}.unwritten.jsonl")
    parked_rows, parked_ordinals, parked_rejected = load_parked(parked_path)
    rows = list(loaded.rows) + parked_rows
    ordinals = list(loaded.ordinals) + parked_ordinals
    rejected = len(loaded.errors) + parked_rejected
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    report = dict(source=str(source), ledger=str(ledger_path), sha256=digest,
                  rows_valid=len(rows), rows_from_csv=len(loaded.rows),
                  rows_parked=len(parked_rows), rows_rejected=rejected,
                  legacy_format=loaded.legacy_count, canonical_format=loaded.canonical_count,
                  errors=(loaded.errors + [f"odłożony: {n}" for n in range(parked_rejected)])[:20],
                  applied=False)
    if not args.apply:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    try:
        if not ledger_path.is_file():
            initialize_ledger(ledger_path)
        with SqliteTradeRepository(ledger_path) as repo:
            result = repo.import_legacy_paper(rows, ordinals, str(source), digest,
                                              rows_rejected=rejected)
    except LedgerError as exc:
        report["error"] = str(exc)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 1
    report.update(applied=True, result=result)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
