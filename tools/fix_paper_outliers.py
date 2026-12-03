"""Poprawia PAPER-owe transakcje ze stratą poniżej -100% (niemożliwe dla longa; zły tick ceny).

Domyślnie podgląd. ``--apply`` robi zweryfikowaną kopię zapasową i zapisuje audytowalną poprawkę
(``trade_corrections``, stara wartość zostaje w ``before_json``): strata = cały stawka (-100%).
Wymaga zatrzymanego bota (blokada zapisu ledgera). Prawdziwej ceny wyjścia nie znamy, więc
exit_price zostaje bez zmian; poprawiamy tylko wynik.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ml.ml_base.trade_repository import Filters, SqliteTradeRepository, default_ledger_path


def outliers(repo):
    items = repo.page(Filters(mode="PAPER"), sort="exit_ts", descending=False, limit=None).items
    return [t for t in items if t.pnl_pct is not None and t.pnl_pct < -100 and t.size_usd]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", default=str(default_ledger_path()))
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    ledger = Path(args.ledger)
    with SqliteTradeRepository(ledger, read_only=True) as repo:
        found = outliers(repo)
    for t in found:
        print(f"{t.trade_id} {t.name} {t.mint} pnl {t.pnl_pct:.2f}% / {t.pnl_usd} USD (stawka {t.size_usd})")
    print(f"znaleziono: {len(found)}")
    if not args.apply or not found:
        return 0
    from settings_admin import maintenance
    backup = maintenance.create(srcs={"ledger.sqlite3": ledger})["name"]   # błąd kopii przerywa
    print("kopia:", backup)
    with SqliteTradeRepository(ledger) as repo:
        for t in found:
            done = repo.correct_trade(
                f"fix-outlier-{t.trade_id}", t.trade_id,
                {"pnl_pct": -100.0, "pnl_usd": -float(t.size_usd)},
                "zły tick ceny: strata nie może przekraczać stawki (-100%)")
            print(t.trade_id, "poprawiono" if done else "już poprawione")
    return 0


if __name__ == "__main__":
    sys.exit(main())
