"""Manual retention of trade files (paper/LIVE CSV). Preview only by default.

    python tools/trade_retention.py --file dex_trades.csv --days 30
    python tools/trade_retention.py --file dex_trades.csv --days 30 --apply

Run with the bot stopped, or running but knowing that the bot
appends to the file in its loop; ``--apply`` creates a copy ``.bak`` before the change.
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
    parser = argparse.ArgumentParser(description="Retention of closed trades (CSV).")
    parser.add_argument("--file", required=True, help="CSV file (e.g. dex_trades.csv)")
    parser.add_argument("--days", type=float, required=True, help="delete older than N days")
    parser.add_argument("--apply", action="store_true", help="actually delete (preview by default)")
    args = parser.parse_args(argv)
    if args.days < 0:
        parser.error("--days must be >= 0")
    if not Path(args.file).is_file():
        parser.error(f"no file: {args.file}")
    report = prune_csv_by_ts(args.file, args.days, apply=args.apply)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["error"] is None else 1


if __name__ == "__main__":
    sys.exit(main())
