"""Dane dla ekranów apki: ten sam snapshot() co panel web, bez serwera HTTP."""
import json
import time

import android_entry


def state(data_dir):
    android_entry.configure(data_dir, trim=False)   # logu nie tniemy, bot może do niego pisać
    from gui import app

    s = app.snapshot(include_copy=False)
    paper = s["paper"]
    midnight = time.mktime(time.localtime(s["now"])[:3] + (0, 0, 0, 0, 0, -1))
    today = [t for t in paper["trades"] if t["ts"] >= midnight]
    return json.dumps({
        "now": s["now"],
        "state_age": s["state_age"],
        "today_usd": paper["today_pnl_usd"],
        "today_n": len(today),
        "today_wins": sum(t["pnl_usd"] > 0 for t in today),
        "equity_usd": paper["equity_usd"],
        "positions": [{k: p[k] for k in ("name", "pnl_pct", "age_min")} for p in s["positions"]],
        # shortcut: tylko 300 najnowszych, stronicowanie gdy historia urośnie
        "trades": [{k: t[k] for k in ("ts", "name", "reason", "pnl_usd", "pnl_pct")}
                   for t in paper["trades"][:300]],
        "trade_usd": s["trade_usd"],
        "start_usd": paper["start_usd"],
        "min_liq": s["config"]["min_liq"],
        "min_age": s["config"]["min_age"],
        "scan_sec": s["config"]["scan_sec"],
    }, allow_nan=False)
