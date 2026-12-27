"""App wallets: demo (from the bot history) and a preview of real addresses (read-only, no keys)."""
import json
import os
import secrets
import time

import requests

SOL_MINT = "So11111111111111111111111111111111111111112"
TOKEN_PROGRAMS = ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
PRICE_URL = "https://lite-api.jup.ag/price/v3"
NAMES_URL = "https://api.dexscreener.com/latest/dex/tokens/"
REFRESH_SEC = 3 * 3600
MAX_SNAPSHOTS = 500
MIN_SHOWN_USD = 5.0


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _store(path, value):
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(value, fh)
    os.replace(path + ".tmp", path)


# --- demo wallet -----------------------------------------------------------

def open_value(positions):
    """Current value of open positions (without a price, computed from the entry amount)."""
    return sum(p["usd"] * (1 + (p["pnl_pct"] or 0) / 100) for p in positions)


def identity(data_dir):
    path = os.path.join(data_dir, "demo_wallet.json")
    me = _load(path, None)
    if not me:
        me = {"id": "PAPER-" + secrets.token_hex(2).upper(), "created": time.time()}
        _store(path, me)
    return me


def deposits(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                    rows.append((float(row["ts"]), float(row["usd"]), str(row.get("note") or "")))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return rows


def ledger(start_usd, created, trades, positions, added):
    """Operations and value curve from history. Returns (operations newest first, points [ts, usd])."""
    first = min([created] + [t["entry_ts"] or t["ts"] for t in trades]
                + [p["t0"] for p in positions if p["t0"]] + [d[0] for d in added])
    ops = [{"ts": first, "title": "Initial deposit", "usd": start_usd}]
    moves = []                                      # only what changes the wallet value
    for ts, usd, note in added:
        ops.append({"ts": ts, "title": "Top-up" + (f": {note}" if note else ""), "usd": usd})
        moves.append((ts, usd))
    for t in trades:
        ref = f"trade:{t['trade_id']}"
        ops.append({"ts": t["entry_ts"] or t["ts"], "title": f"Buy {t['name']}", "usd": -t["usd"], "open": ref})
        ops.append({"ts": t["ts"], "title": f"Sell {t['name']}", "usd": t["usd"] + t["pnl_usd"], "open": ref})
        moves.append((t["ts"], t["pnl_usd"]))
    for p in positions:
        ops.append({"ts": p["t0"] or first, "title": f"Buy {p['name']}", "usd": -p["usd"], "open": f"pos:{p['id']}"})
    ops.sort(key=lambda o: o["ts"], reverse=True)
    value, curve = start_usd, [[first, start_usd]]
    for ts, delta in sorted(moves):
        value += delta
        curve.append([ts, value])
    return ops, curve


# --- address preview -----------------------------------------------------------

def rpc_post(url, method, params):
    r = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=15)
    r.raise_for_status()
    body = r.json()
    if body.get("error"):
        raise RuntimeError(f"RPC: {str(body['error'].get('message'))[:120]}")
    return body["result"]


def get_json(url, **params):
    r = requests.get(url, params=params or None, timeout=15)
    r.raise_for_status()
    return r.json()


def holdings(rpc_url, address):
    """[{mint, name, qty, usd}] from the largest; usd = None when there is no quote."""
    qty = {SOL_MINT: rpc_post(rpc_url, "getBalance", [address])["value"] / 1e9}
    for program in TOKEN_PROGRAMS:
        accounts = rpc_post(rpc_url, "getTokenAccountsByOwner",
                            [address, {"programId": program}, {"encoding": "jsonParsed"}])["value"]
        for account in accounts:
            info = account["account"]["data"]["parsed"]["info"]
            amount = float(info["tokenAmount"].get("uiAmountString") or 0)
            if amount > 0:
                qty[info["mint"]] = qty.get(info["mint"], 0) + amount
    mints = list(qty)[:100]                 # shortcut: pricing up to 100 tokens, the rest without a price
    prices = {}
    for i in range(0, len(mints), 50):
        prices.update(get_json(PRICE_URL, ids=",".join(mints[i:i + 50])) or {})
    out = []
    for mint, amount in qty.items():
        price = (prices.get(mint) or {}).get("usdPrice")
        out.append({"mint": mint, "name": "SOL" if mint == SOL_MINT else mint[:4] + "…" + mint[-4:],
                    "qty": amount, "usd": amount * price if price else None})
    out.sort(key=lambda h: -(h["usd"] or 0))
    wanted = [h["mint"] for h in out if h["mint"] != SOL_MINT and (h["usd"] or 0) >= MIN_SHOWN_USD][:30]
    if wanted:
        try:
            names = {p["baseToken"]["address"]: p["baseToken"]["symbol"]
                     for p in get_json(NAMES_URL + ",".join(wanted)).get("pairs") or []}
            for h in out:
                h["name"] = names.get(h["mint"], h["name"])[:20]
        except (requests.RequestException, ValueError, KeyError, TypeError):
            pass                             # names are decoration, address abbreviations stay
    return out


def watched(data_dir):
    return _load(os.path.join(data_dir, "watch.json"), {})


def add(data_dir, address, name):
    all_ = watched(data_dir)
    all_.setdefault(address, {"snaps": [], "holdings": []})["name"] = name.strip()[:40] or "Wallet"
    _store(os.path.join(data_dir, "watch.json"), all_)


def remove(data_dir, address):
    all_ = watched(data_dir)
    all_.pop(address, None)
    _store(os.path.join(data_dir, "watch.json"), all_)


def refresh(data_dir, rpc_url, address, force=False):
    """A new snapshot, when forced or older than a few hours. Returns the address entry."""
    all_ = watched(data_dir)
    entry = all_[address]
    if not force and entry["snaps"] and time.time() - entry["snaps"][-1][0] < REFRESH_SEC:
        return entry
    entry["holdings"] = holdings(rpc_url, address)
    total = sum(h["usd"] or 0 for h in entry["holdings"])
    # shortcut: snapshots only on open and refresh; periodic in the background, when the chart should be dense
    entry["snaps"] = (entry["snaps"] + [[time.time(), total]])[-MAX_SNAPSHOTS:]
    _store(os.path.join(data_dir, "watch.json"), all_)
    return entry
