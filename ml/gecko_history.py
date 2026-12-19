"""Resumable GMGN / GeckoTerminal minute candles around observed Solana trades."""

import datetime as dt
import json
import math
from pathlib import Path
import sqlite3
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from itertools import groupby

import gmgn

DEX = "https://api.dexscreener.com/token-pairs/v1/solana/"
BASE = "https://api.geckoterminal.com/api/v2/networks/solana/"


def windows(rows):
    # Input sorted by mint and timestamp. Merge nearby trades, respecting 1000 bars per page.
    for mint, group in groupby(rows, key=lambda x: x[0]):
        events = list(group)
        priority = len({r[2] for r in events})
        start = stop = None
        index = 0
        for _, ts, _ in events:
            minute = ts // 60 * 60
            if start is None or minute + 181 * 60 > start + 60000:
                if start is not None:
                    yield mint, start, stop, priority, index
                    index += 1
                start = minute - 3600
            stop = minute + 181 * 60
        yield mint, start, stop, priority, index


def prepare(db, source):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS jobs(mint TEXT, start INTEGER, stop INTEGER, priority INTEGER,
        seq INTEGER, state TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0,
        retry INTEGER DEFAULT 0, pool TEXT, bars INTEGER, PRIMARY KEY(mint,start));
    CREATE INDEX IF NOT EXISTS queue ON jobs(state,seq,priority DESC,start DESC);
    CREATE TABLE IF NOT EXISTS pools(mint TEXT PRIMARY KEY, addresses TEXT);
    CREATE TABLE IF NOT EXISTS dex_pools(mint TEXT PRIMARY KEY, addresses TEXT);
    CREATE TABLE IF NOT EXISTS misses(mint TEXT,start INTEGER,pool TEXT, PRIMARY KEY(mint,start,pool));
    CREATE TABLE IF NOT EXISTS limits(provider TEXT PRIMARY KEY, ready REAL, delay REAL, failures INTEGER);
    CREATE TABLE IF NOT EXISTS requests(kind TEXT,status INTEGER,n INTEGER, PRIMARY KEY(kind,status));
    CREATE TABLE IF NOT EXISTS candles(mint TEXT,pool TEXT,ts INTEGER,o REAL,h REAL,l REAL,
        c REAL,volume_usd REAL, PRIMARY KEY(mint,pool,ts)) WITHOUT ROWID;
    """)
    if not db.execute("SELECT 1 FROM jobs LIMIT 1").fetchone():
        with db:
            rows = source.execute("SELECT mint,ts,wallet FROM trades ORDER BY mint,ts")
            db.executemany(
                "INSERT INTO jobs(mint,start,stop,priority,seq) VALUES(?,?,?,?,?)",
                windows(rows),
            )
    print("windows", db.execute("SELECT count(*) FROM jobs").fetchone()[0], flush=True)


def retry_seconds(value):
    if not value:
        return 0
    if value.isdigit():
        return int(value)
    try:
        return max(0, math.ceil(parsedate_to_datetime(value).timestamp() - time.time()))
    except (ValueError, TypeError, OverflowError):
        return 0


def read_source(path=Path("/data/candle-source")):
    try:
        mode = path.read_text().strip()
    except FileNotFoundError:
        return "auto"
    if mode not in ("auto", "gmgn", "hybrid", "gecko"):
        raise ValueError("Invalid candle source")
    return mode


class Client:
    def __init__(self, db):
        self.db = db
        self.mode = "auto"

    def request(self, kind, url):
        dex = kind == "dex"
        provider = "dex" if dex else "gecko"
        ready, delay, failures = self.db.execute(
            "SELECT ready,delay,failures FROM limits WHERE provider=?", (provider,)
        ).fetchone() or (0, 1 if dex else 40, 0)
        time.sleep(max(0, ready - time.time()))
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "CryptoBotResearch/1.0",
            },
        )
        status = 0
        wait = delay
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = resp.status
                data = json.load(resp)
            failures = 0
            if not dex:
                delay = wait = max(30, delay - 0.25)
            return data
        except urllib.error.HTTPError as error:
            status = error.code
            if status in (401, 403, 429, 503):
                failures += 1
                if not dex:
                    delay = min(180, delay * 1.5)
                wait = max(
                    delay,
                    retry_seconds(error.headers.get("Retry-After")),
                    min(3600, 90 * 2 ** min(failures - 1, 6)),
                )
            raise
        finally:
            with self.db:
                self.db.execute(
                    "INSERT OR REPLACE INTO limits VALUES(?,?,?,?)",
                    (provider, time.time() + wait, delay, failures),
                )
                self.db.execute(
                    """INSERT INTO requests VALUES(?,?,1)
                    ON CONFLICT(kind,status) DO UPDATE SET n=n+1""",
                    (kind, status),
                )
            print(kind, status, "next in", round(wait, 1), flush=True)

    def get(self, path):
        kind = "candles" if path.startswith("pools/") else "gecko_pools"
        return self.request(kind, BASE + path)["data"]

    def dex(self, mint):
        data = self.request("dex", DEX + mint)
        if not isinstance(data, list):
            raise TypeError("Invalid pair list")
        pools = []
        for pair in data:
            if pair["chainId"] != "solana" or mint not in (
                pair["baseToken"]["address"],
                pair["quoteToken"]["address"],
            ):
                continue
            created = (pair.get("pairCreatedAt") or 0) / 1000
            liquidity = (pair.get("liquidity") or {}).get("usd") or 0
            pools.append((liquidity, pair["pairAddress"], created))
        return [[address, since] for _, address, since in sorted(pools, reverse=True)]


def pool_candidates(db, client, mint, start, stop):
    # Reuse existing Gecko lookups. For new tokens use Dex first and query Gecko
    # only if no suitable Dex pool returned usable candles.
    gecko = db.execute("SELECT addresses FROM pools WHERE mint=?", (mint,)).fetchone()
    dex = db.execute("SELECT addresses FROM dex_pools WHERE mint=?", (mint,)).fetchone()
    seen = set()
    providers = ("gecko", "dex") if gecko and not dex else ("dex", "gecko")
    if getattr(client, "mode", "auto") == "gecko":
        providers = ("gecko",)
    for provider in providers:
        if provider == "dex":
            pools = json.loads(dex[0]) if dex else client.dex(mint)
            if not dex:
                with db:
                    db.execute(
                        "INSERT INTO dex_pools VALUES(?,?)", (mint, json.dumps(pools))
                    )
        elif gecko:
            pools = json.loads(gecko[0])
        else:
            pools = []
            for item in client.get(f"tokens/{mint}/pools"):
                attr = item["attributes"]
                created = attr.get("pool_created_at")
                since = dt.datetime.fromisoformat(created).timestamp() if created else 0
                pools.append([attr["address"], since])
            with db:
                db.execute("INSERT INTO pools VALUES(?,?)", (mint, json.dumps(pools)))
        # Prefer pools already present at the first trade, then unknown dates.
        eligible = [(p, t) for p, t in pools if t < stop and p not in seen]
        eligible.sort(
            key=lambda pair: (
                0 if 0 < pair[1] <= start + 3600 else 1 if not pair[1] else 2
            )
        )
        for pool, _ in eligible[:2]:
            if pool not in seen:
                seen.add(pool)
                yield pool


def collect(db, client, mint, start, stop):
    tried = False
    for pool in pool_candidates(db, client, mint, start, stop):
        tried = True
        if db.execute(
            "SELECT 1 FROM misses WHERE mint=? AND start=? AND pool=?",
            (mint, start, pool),
        ).fetchone():
            continue
        path = (
            f"pools/{pool}/ohlcv/minute?before_timestamp={stop}&limit={(stop - start) // 60}"
            f"&currency=usd&token={mint}"
        )
        try:
            rows = client.get(path)["attributes"]["ohlcv_list"]
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            rows = []
        bars = [
            (mint, pool, t, o, h, l, c, v)
            for t, o, h, l, c, v in rows
            if start <= t < stop
            and t % 60 == 0
            and 0 < l <= min(o, c) <= max(o, c) <= h
            and math.isfinite(h)
            and v >= 0
            and math.isfinite(v)
        ]
        if bars:
            with db:
                db.executemany(
                    "INSERT OR IGNORE INTO candles VALUES(?,?,?,?,?,?,?,?)", bars
                )
            return "data", pool, len(bars)
        with db:
            db.execute(
                "INSERT OR IGNORE INTO misses VALUES(?,?,?)", (mint, start, pool)
            )
    return ("empty" if tried else "no_pool"), None, 0


def collect_window(db, client, mint, start, stop):
    """Use token candles first. Keep pool-specific Gecko observations separate."""
    if (
        getattr(client, "mode", "auto") in ("auto", "gmgn")
        and gmgn.available()
        and not db.execute(
            "SELECT 1 FROM misses WHERE mint=? AND start=? AND pool='gmgn'",
            (mint, start),
        ).fetchone()
    ):
        gate = db.execute("SELECT ready FROM limits WHERE provider='gmgn'").fetchone()
        delay = gate[0] - time.time() if gate else 0
        if delay <= 4:
            time.sleep(max(0, delay))
            try:
                rows = gmgn.candles(mint, start, stop)
                status, wait = 200, 3
            except gmgn.Unavailable as exc:
                rows = None
                status = exc.status if isinstance(exc.status, int) else 0
                wait = max(30, exc.wait)
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO limits VALUES('gmgn',?,?,0)",
                    (time.time() + wait, wait),
                )
                db.execute(
                    """INSERT INTO requests VALUES('gmgn',?,1)
                        ON CONFLICT(kind,status) DO UPDATE SET n=n+1""",
                    (status,),
                )
                if rows:
                    db.executemany(
                        "INSERT OR IGNORE INTO candles VALUES(?,?,?,?,?,?,?,?)",
                        ((mint, "gmgn", *r) for r in rows),
                    )
                elif rows == []:
                    db.execute(
                        "INSERT OR IGNORE INTO misses VALUES(?,?,'gmgn')", (mint, start)
                    )
            print("gmgn", status, "bars", len(rows or []), flush=True)
            if rows:
                return "data", "gmgn", len(rows)
    if getattr(client, "mode", "auto") == "gmgn":
        if db.execute("SELECT 1 FROM misses WHERE mint=? AND start=? AND pool='gmgn'",
                      (mint, start)).fetchone():
            return "empty", "gmgn", 0
        # Keep the job pending on rate limits or transient errors.
        return "pending", None, 0
    return collect(db, client, mint, start, stop)


def main():
    if __package__:
        import envfile

        envfile.load()
    db = sqlite3.connect("/data/gecko.sqlite3")
    source = sqlite3.connect(
        "file:/input/history.sqlite3?mode=ro&immutable=1", uri=True
    )
    prepare(db, source)
    source.close()
    client = Client(db)
    while True:
        job = db.execute(
            """SELECT mint,start,stop,attempts FROM jobs WHERE state='pending'
            AND retry<=? ORDER BY seq,priority DESC,start DESC LIMIT 1""",
            (time.time(),),
        ).fetchone()
        if not job:
            if db.execute(
                "SELECT 1 FROM jobs WHERE state='pending' LIMIT 1"
            ).fetchone():
                time.sleep(60)
                continue
            print("KONIEC", flush=True)
            while True:
                time.sleep(3600)
        mint, start, stop, attempts = job
        try:
            client.mode = read_source()
            state, pool, n = collect_window(db, client, mint, start, stop)
            if state == "pending":
                time.sleep(5)
                continue
        except (OSError, ValueError, KeyError, TypeError) as error:
            code = getattr(error, "code", None)
            print("error", code, type(error).__name__, mint, flush=True)
            if code in (401, 403, 429, 503):
                # Defer this window too, so a single unavailable pool cannot block the queue.
                with db:
                    db.execute(
                        "UPDATE jobs SET retry=? WHERE mint=? AND start=?",
                        (time.time() + 600, mint, start),
                    )
                continue
            with db:
                db.execute(
                    """UPDATE jobs SET attempts=attempts+1,retry=?,state=?
                    WHERE mint=? AND start=?""",
                    (
                        time.time() + 900,
                        "error" if attempts >= 3 else "pending",
                        mint,
                        start,
                    ),
                )
            time.sleep(30)
            continue
        with db:
            db.execute(
                "UPDATE jobs SET state=?,pool=?,bars=? WHERE mint=? AND start=?",
                (state, pool, n, mint, start),
            )
        print(state, mint, start, n, flush=True)


if __name__ == "__main__":
    main()
