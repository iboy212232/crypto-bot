"""Kursy SOL/USD/EUR tylko do wyświetlania w panelu; nigdy nie wpływają na decyzje bota."""

import os
import threading
import time

import requests

URL = "https://api.coingecko.com/api/v3/simple/price"
TTL_SEC = 60.0
STALE_SEC = 600.0
TIMEOUT_SEC = 3.0

_lock = threading.Lock()
_last = {"sol_usd": None, "sol_eur": None, "ts": None}
_thread = None
_tried = 0.0  # kiedy ostatnio pytaliśmy (także nieudanie), żeby nie męczyć API


def _reset():
    global _tried, _thread
    with _lock:
        _thread = None
        _last.update(sol_usd=None, sol_eur=None, ts=None)
        _tried = 0.0


def _num(v):
    try:
        v = float(v)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def refresh(now=None, http_get=requests.get):
    """Pobiera kursy (maks. raz na TTL). Sieć działa poza blokadą, żeby czytelnicy nie czekali."""
    global _tried
    now = time.time() if now is None else now
    with _lock:
        if now - _tried < TTL_SEC:
            return
        _tried = now
    try:
        r = http_get(URL, params={"ids": "solana", "vs_currencies": "usd,eur"}, timeout=TIMEOUT_SEC)
        r.raise_for_status()
        sol = (r.json() or {}).get("solana") or {}
        usd, eur = _num(sol.get("usd")), _num(sol.get("eur"))
        if usd or eur:
            with _lock:
                _last.update(sol_usd=usd, sol_eur=eur, ts=now)
    except Exception:
        pass  # zostaje ostatnia znana wartość


def _loop():
    while True:
        refresh()
        time.sleep(TTL_SEC)


def _ensure_thread():
    global _thread
    if os.getenv("FX_OFFLINE"):  # testy: bez wątku i sieci
        return
    with _lock:
        if _thread is not None:
            return
        _thread = threading.Thread(target=_loop, name="fx-refresh", daemon=True)
    _thread.start()


def get_rates(now=None, http_get=None):
    """Bez http_get: tylko odczyt z cache, kursy odświeża wątek w tle (nigdy nie blokuje).
    Z http_get: odświeża synchronicznie (testy, CLI)."""
    now = time.time() if now is None else now
    if http_get is not None:
        refresh(now, http_get)
    else:
        _ensure_thread()
    with _lock:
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
