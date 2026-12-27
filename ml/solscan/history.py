"""Bounded Solscan collection with restartable, fixed time windows."""
import json
import math
import sqlite3
import time
from pathlib import Path

import requests
from solders.pubkey import Pubkey

BASE = {
    "So11111111111111111111111111111111111111111": "SOL",
    "So11111111111111111111111111111111111111112": "SOL",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
}
SWAPS = {"ACTIVITY_TOKEN_SWAP", "ACTIVITY_AGG_TOKEN_SWAP"}


def address(value):
    return str(Pubkey.from_string(value))


def wallet_file(path):
    raw = Path(path).read_text(encoding="utf-8-sig").strip()
    items = json.loads(raw) if raw.startswith("[") else raw.split()
    keys = [address(x.get("trackedWalletAddress") or x.get("address"))
            if isinstance(x, dict) else address(x) for x in items]
    if not keys:
        raise ValueError("Empty wallet list")
    return list(dict.fromkeys(keys))


class ApiError(Exception):
    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


class Solscan:
    def __init__(self, key):
        self.key = key
        self.last = 0

    def get(self, path, **params):
        time.sleep(max(0, 0.6 - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        try:
            r = requests.get("https://pro-api.solscan.io/v2.0/" + path,
                             params=params, headers={"token": self.key},
                             allow_redirects=False, timeout=(5, 25))
            if r.status_code != 200:
                raise ApiError(f"Solscan HTTP {r.status_code} ({path}). Check the plan, the limit and the key.",
                               retry=r.status_code == 429 or r.status_code >= 500)
            data = r.json()
            if not isinstance(data, dict) or data.get("success") is not True or not isinstance(data.get("data"), list):
                raise ApiError("Unexpected Solscan response format")
            return data["data"]
        except (requests.RequestException, ValueError):
            raise ApiError("No valid Solscan response", retry=True) from None


def database(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
          kind TEXT, addr TEXT, start INTEGER, stop INTEGER, page INTEGER DEFAULT 1,
          last_run INTEGER DEFAULT 0, PRIMARY KEY(kind,addr));
        CREATE TABLE IF NOT EXISTS trades(
          mint TEXT, quote TEXT, ts INTEGER, sig TEXT, wallet TEXT, side TEXT,
          amount REAL, cost REAL, price REAL,
          PRIMARY KEY(mint,quote,sig,wallet,side,amount,cost));
        CREATE INDEX IF NOT EXISTS history ON trades(mint,quote,ts);
        CREATE TABLE IF NOT EXISTS discoveries(
          wallet TEXT, mint TEXT, ts INTEGER, sig TEXT, PRIMARY KEY(wallet,mint,sig));
        CREATE TABLE IF NOT EXISTS coverage(mint TEXT, start INTEGER, stop INTEGER);
        CREATE UNIQUE INDEX IF NOT EXISTS window_start ON coverage(mint,start);
    """)
    return db


def swap(row):
    """Use only the outer route to avoid counting intermediate DEX legs."""
    if row["activity_type"] not in SWAPS:
        return None
    route = row["routers"]
    src, dst = route["token1"], route["token2"]
    if (src in BASE) == (dst in BASE):
        return None
    buy = src in BASE
    mint, quote = (dst, src) if buy else (src, dst)
    qty = []
    for i in (1, 2):
        decimals = int(route[f"token{i}_decimals"])
        if not 0 <= decimals <= 30:
            raise ValueError
        qty.append(float(route[f"amount{i}"]) / 10**decimals)
    amount, cost = reversed(qty) if buy else qty
    if not all(math.isfinite(x) and x > 0 for x in (amount, cost)):
        return None
    return (address(mint), BASE[quote], int(row["block_time"]), row["trans_id"],
            address(row["from_address"]), "buy" if buy else "sell", amount, cost, cost / amount)


def enqueue(db, kind, addr, end, hours):
    if addr not in BASE:
        db.execute("INSERT OR IGNORE INTO jobs(kind,addr,start,stop) VALUES(?,?,?,?)",
                   (kind, address(addr), end - hours * 3600, end))


def page(db, api, job, end):
    kind, addr = job["kind"], job["addr"]
    start, stop, n = job["start"], job["stop"], job["page"]
    if start == stop:
        stop = end
    rows = api.get(kind + "/defi/activities", address=addr, from_time=start, to_time=stop-1,
                   page=n, page_size=100, sort_by="block_time", sort_order="asc",
                   **{"activity_type[]": sorted(SWAPS)})
    accepted = 0
    with db:
        for row in rows:
            try:
                trade = swap(row)
            except (TypeError, ValueError, KeyError, OverflowError):
                raise ApiError("An incomplete swap record. The cursor was not advanced.") from None
            if not trade:
                continue
            mint, _, ts, sig, wallet, side, *_ = trade
            if not start <= ts < stop:
                raise ApiError("Solscan returned a transaction outside the window")
            if kind == "account":
                if side == "buy" and wallet == addr:
                    accepted += db.execute("INSERT OR IGNORE INTO discoveries VALUES(?,?,?,?)",
                                           (wallet, mint, ts, sig)).rowcount
            elif mint == addr:
                accepted += db.execute("INSERT OR IGNORE INTO trades VALUES(?,?,?,?,?,?,?,?,?)", trade).rowcount
        # A page may end midway through a second. Only train on closed minutes.
        if kind == "token":
            covered = stop if len(rows) < 100 else int(rows[-1]["block_time"])
            db.execute("INSERT OR REPLACE INTO coverage VALUES(?,?,?)", (addr, start, covered))
        if len(rows) < 100:
            start, n = stop, 1
        else:
            n += 1
        db.execute("UPDATE jobs SET start=?,stop=?,page=?,last_run=? WHERE kind=? AND addr=?",
                   (start, stop, n, time.time_ns(), kind, addr))
    return accepted


def collect(db, api, *, end, hours, budget, limit, token=None, wallets=None):
    """Rotate addresses and reserve market pages even with hundreds of wallets."""
    calls = new = 0
    with db:
        if token:
            enqueue(db, "token", token, end, hours)
        elif wallets:
            for a in wallets:
                enqueue(db, "account", a, end, hours)
        else:
            rows = api.get("token/trending", timeframe="1h", page=1, page_size=10)
            calls += 1
            for row in rows[:limit]:
                enqueue(db, "token", row["address"], end, hours)
    if wallets:
        allowed = set(wallets)
        for job in db.execute("SELECT * FROM jobs WHERE kind='account' AND start<? ORDER BY last_run,rowid", (end,)).fetchall():
            if calls >= budget // 2:
                break
            if job["addr"] in allowed:
                new += page(db, api, job, end)
                calls += 1
        with db:
            picks = db.execute("""SELECT mint FROM discoveries WHERE ts>=? GROUP BY mint
                                  ORDER BY max(ts) DESC, count(DISTINCT wallet) DESC LIMIT ?""", (end - hours * 3600, limit))
            for pick in picks.fetchall():
                enqueue(db, "token", pick["mint"], end, hours)
    while calls < budget:
        job = db.execute("""SELECT * FROM jobs WHERE kind='token' AND start<?
                            AND (? IS NULL OR addr=?) ORDER BY last_run,rowid LIMIT 1""",
                         (end, token, token)).fetchone()
        if job is None:
            break
        new += page(db, api, job, end)
        calls += 1
    return {"requests": calls, "added": new,
            "unfinished": db.execute("SELECT count(*) FROM jobs WHERE start<stop").fetchone()[0]}
