"""Ręczna retencja plików transakcji (paper/LIVE CSV). Domyślnie tylko podgląd.

    python tools/trade_retention.py --file dex_trades.csv --days 30
    python tools/trade_retention.py --file dex_trades.csv --days 30 --apply

Uruchamiaj przy zatrzymanym bocie albo przy działającym, ale wiedząc, że bot
dopisuje do pliku w swojej pętli; ``--apply`` tworzy kopię ``.bak`` przed zmianą.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from trade_retention import prune_csv_by_ts  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description="Retencja zamkniętych transakcji (CSV).")
    parser.add_argument("--file", required=True, help="plik CSV (np. dex_trades.csv)")
    parser.add_argument("--days", type=float, required=True, help="usuwaj starsze niż N dni")
    parser.add_argument("--apply", action="store_true", help="faktycznie usuń (domyślnie podgląd)")
    args = parser.parse_args(argv)
    if args.days < 0:
        parser.error("--days musi być >= 0")
    if not Path(args.file).is_file():
        parser.error(f"brak pliku: {args.file}")
    report = prune_csv_by_ts(args.file, args.days, apply=args.apply)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["error"] is None else 1


if __name__ == "__main__":
    sys.exit(main())
