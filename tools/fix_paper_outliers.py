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

from dex_bot import MAX_EXIT_JUMP
from ml.ml_base.trade_repository import Filters, SqliteTradeRepository, default_ledger_path


def outliers(repo):
    items = repo.page(Filters(mode="PAPER"), sort="exit_ts", descending=False, limit=None).items
    return [t for t in items if t.size_usd and (_loss(t) or _spike(t))]


def _loss(t):
    return t.pnl_pct is not None and t.pnl_pct < -100


def _spike(t):
    # zysk z wyjścia po absurdalnej cenie (zły tick), np. 20000x ceny wejścia
    return bool(t.entry_price and t.exit_price and t.exit_price > t.entry_price * MAX_EXIT_JUMP)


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
            if _loss(t):
                changes, why = ({"pnl_pct": -100.0, "pnl_usd": -float(t.size_usd)},
                                "zły tick ceny: strata nie może przekraczać stawki (-100%)")
            else:   # prawdziwego wyjścia nie znamy: wynik neutralny zamiast fałszywego zysku
                changes, why = {"pnl_pct": 0.0, "pnl_usd": 0.0}, "zły tick ceny przy wyjściu: zysk anulowany"
            done = repo.correct_trade(f"fix-outlier-{t.trade_id}", t.trade_id, changes, why)
            print(t.trade_id, "poprawiono" if done else "już poprawione")
    return 0


if __name__ == "__main__":
    sys.exit(main())
