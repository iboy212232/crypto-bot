"""Fixes PAPER trades with a loss below -100% (impossible for a long; bad price tick).

Preview by default. ``--apply`` makes a verified backup and writes an auditable correction
(``trade_corrections``, the old value stays in ``before_json``): strata = the whole stake (-100%).
Requires a stopped bot (the ledger write lock). We do not know the real exit price, so
exit_price stays unchanged; we fix only the result.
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
    # profit from an exit at an absurd price (a bad tick), e.g. 20000x the entry price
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
        print(f"{t.trade_id} {t.name} {t.mint} pnl {t.pnl_pct:.2f}% / {t.pnl_usd} USD (stake {t.size_usd})")
    print(f"found: {len(found)}")
    if not args.apply or not found:
        return 0
    from settings_admin import maintenance
    backup = maintenance.create(srcs={"ledger.sqlite3": ledger})["name"]   # a backup error aborts
    print("backup:", backup)
    with SqliteTradeRepository(ledger) as repo:
        for t in found:
            if _loss(t):
                changes, why = ({"pnl_pct": -100.0, "pnl_usd": -float(t.size_usd)},
                                "bad price tick: the loss must not exceed the stake (-100%)")
            else:   # we do not know the real exit: a neutral result instead of a false profit
                changes, why = {"pnl_pct": 0.0, "pnl_usd": 0.0}, "bad price tick at exit: profit cancelled"
            done = repo.correct_trade(f"fix-outlier-{t.trade_id}", t.trade_id, changes, why)
            print(t.trade_id, "fixed" if done else "already fixed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
