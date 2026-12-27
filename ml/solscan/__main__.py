"""Run with python -m ml.solscan --help."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import time

from dotenv import load_dotenv

from .history import ApiError, BASE, Solscan, address, collect, database, wallet_file
from .learn import learn


def main():
    parser = argparse.ArgumentParser(description="Solscan · historical analysis, no trading")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--token", type=address, help="mint Solana")
    mode.add_argument("--auto", action="store_true", help="popular Solscan tokens from the last hour")
    mode.add_argument("--wallets", type=Path, help="TXT addresses or an Axiom JSON export")
    mode.add_argument("--offline", action="store_true", help="training on the local database only")
    parser.add_argument("--hours", type=int, default=6, help="the first history window, default 6 h")
    parser.add_argument("--limit", type=int, choices=range(1,11), default=3, help="new tokens per cycle")
    parser.add_argument("--budget", type=int, default=20, help="maximum requests per cycle")
    parser.add_argument("--interval", type=int, default=0, help="seconds between cycles, 0 = one cycle")
    parser.add_argument("--dir", type=Path, default=Path("ml/data/solscan"))
    args = parser.parse_args()
    if args.token in BASE:
        parser.error("Provide the mint of the analysed token, not the base currency")
    if not 1 <= args.hours <= 720 or not 2 <= args.budget <= 1000 or (args.interval and args.interval < 60):
        parser.error("hours 1–720, budget 2–1000, interval 0 or at least 60 s")
    if args.offline and args.interval:
        parser.error("Offline training runs one cycle")
    load_dotenv(".env")
    key = os.getenv("SOLSCAN_API_KEY", "").strip()
    if not key and not args.offline:
        parser.error("No SOLSCAN_API_KEY in the environment or .env")
    api = Solscan(key)
    args.dir.mkdir(parents=True, exist_ok=True)
    with closing(database(args.dir / "history.sqlite3")) as db:
        while True:
            stats = {}
            if not args.offline:
                try:
                    wallets = wallet_file(args.wallets) if args.wallets else None
                    stats = collect(db, api, end=int(time.time()//60)*60-60, hours=args.hours,
                                    budget=args.budget, limit=args.limit, token=args.token, wallets=wallets)
                except ApiError as exc:
                    print(str(exc), flush=True)
                    if not args.interval or not exc.retry:
                        raise SystemExit(1)
            stats.update(learn(db, args.dir))
            print(json.dumps(stats), flush=True)
            if not args.interval:
                return
            time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
