"""Manual history retention ``wallet_snapshots``. Preview only by default.

    python tools/wallet_retention.py --db ml_events.sqlite3 --days 3
    python tools/wallet_retention.py --db ml_events.sqlite3 --days 3 --apply

Protected are the baseline'y, the current and first state of each wallet, the latest
snapshots and (by default) the snapshots pointed to by copy signals. Deletion
goes in small batches and can be interrupted. The database file does not shrink; freed
pages are reused. The preview reads the whole history (on a large database: a big
read from disk). Before ``--apply`` make a backup.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.ml_base.wallet import prune_wallet_snapshots  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description="Retencja wallet_snapshots.")
    parser.add_argument("--db", required=True, help="ML database path (no default, deliberately)")
    parser.add_argument("--days", type=float, required=True, help="delete older than N days")
    parser.add_argument("--apply", action="store_true", help="actually delete (preview by default)")
    parser.add_argument("--keep-per-address", type=int, default=2)
    parser.add_argument("--drop-signal-rows", action="store_true",
                        help="also delete the snapshots pointed to by signals")
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--max-batches", type=int)
    parser.add_argument("--pause-sec", type=float, default=0.2)
    args = parser.parse_args(argv)
    if not Path(args.db).is_file():
        parser.error(f"no database file: {args.db}")
    try:
        report = prune_wallet_snapshots(
            args.days * 86400, db_path=args.db, apply=args.apply,
            keep_per_address=args.keep_per_address,
            keep_signal_rows=not args.drop_signal_rows, batch_size=args.batch_size,
            max_batches=args.max_batches, pause_sec=args.pause_sec)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
