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
    parser = argparse.ArgumentParser(description="Solscan · analiza historyczna, bez handlu")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--token", type=address, help="mint Solana")
    mode.add_argument("--auto", action="store_true", help="popularne tokeny Solscan z ostatniej godziny")
    mode.add_argument("--wallets", type=Path, help="adresy TXT lub eksport JSON Axiom")
    mode.add_argument("--offline", action="store_true", help="trening tylko na lokalnej bazie")
    parser.add_argument("--hours", type=int, default=6, help="pierwsze okno historii, domyślnie 6 h")
    parser.add_argument("--limit", type=int, choices=range(1,11), default=3, help="nowe tokeny na cykl")
    parser.add_argument("--budget", type=int, default=20, help="maksimum zapytań na cykl")
    parser.add_argument("--interval", type=int, default=0, help="sekundy między cyklami, 0 = jeden cykl")
    parser.add_argument("--dir", type=Path, default=Path("ml/data/solscan"))
    args = parser.parse_args()
    if args.token in BASE:
        parser.error("Podaj mint analizowanego tokena, nie walutę bazową")
    if not 1 <= args.hours <= 720 or not 2 <= args.budget <= 1000 or (args.interval and args.interval < 60):
        parser.error("hours 1–720, budget 2–1000, interval 0 lub minimum 60 s")
    if args.offline and args.interval:
        parser.error("Trening offline wykonuje jeden cykl")
    load_dotenv(".env")
    key = os.getenv("SOLSCAN_API_KEY", "").strip()
    if not key and not args.offline:
        parser.error("Brak SOLSCAN_API_KEY w środowisku lub .env")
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
