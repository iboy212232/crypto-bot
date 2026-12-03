"""Kursy SOL/USD/EUR tylko do wyświetlania w panelu; nigdy nie wpływają na decyzje bota."""

import threading
import time

import requests

URL = "https://api.coingecko.com/api/v3/simple/price"
TTL_SEC = 60.0
STALE_SEC = 600.0

_lock = threading.Lock()
_last = {"sol_usd": None, "sol_eur": None, "ts": None}
_tried = 0.0  # kiedy ostatnio pytaliśmy (także nieudanie), żeby nie męczyć API


def _reset():
    global _tried
    with _lock:
        _last.update(sol_usd=None, sol_eur=None, ts=None)
        _tried = 0.0


def _num(v):
    try:
        v = float(v)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def get_rates(now=None, http_get=requests.get):
    global _tried
    now = time.time() if now is None else now
    with _lock:
        if now - _tried >= TTL_SEC:
            _tried = now
            try:
                r = http_get(URL, params={"ids": "solana", "vs_currencies": "usd,eur"}, timeout=10)
                r.raise_for_status()
                sol = (r.json() or {}).get("solana") or {}
                usd, eur = _num(sol.get("usd")), _num(sol.get("eur"))
                if usd or eur:
                    _last.update(sol_usd=usd, sol_eur=eur, ts=now)
            except Exception:
                pass  # zostaje ostatnia znana wartość
        ts = _last["ts"]
        age = None if ts is None else now - ts
        return {"sol_usd": _last["sol_usd"], "sol_eur": _last["sol_eur"], "ts": ts,
                "age_sec": age, "stale": age is None or age > STALE_SEC}


def convert(sol, currency, rates):
    cur = str(currency).upper()
    if cur == "SOL":
        return sol
    rate = (rates or {}).get("sol_" + cur.lower())
    return None if not rate else sol * rate
