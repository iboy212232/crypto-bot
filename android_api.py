"""Dane dla ekranów apki: ten sam snapshot() co panel web, bez serwera HTTP."""
import json
import time

import android_entry


def _app(data_dir):
    android_entry.configure(data_dir, trim=False)   # logu nie tniemy, bot może do niego pisać
    from gui import app
    return app


def _closes(candles):
    return [[c[0], c[4]] for c in candles or []]


def _positions(app, shown):
    """Pozycje ze snapshotu uzupełnione o to, czego potrzebuje ekran pozycji."""
    raw = (app.read_json(app.STATE_FILE, {}) or {}).get("pos") or {}
    by_pos = {(p.get("pool") or k.split("|", 1)[0], p.get("arm") or k.rsplit("|", 1)[-1]): p
              for k, p in raw.items()}
    out = []
    for p in shown:
        r = by_pos.get((p["pool"], p["arm"]), {})
        usd = app.num(r.get("usd"), app.num(app.config_get("TRADE_USD", "10")))
        levels = p["levels"] or {}
        out.append({
            "id": f"{p['pool']}|{p['arm']}", "name": p["name"], "arm": p["arm"], "mint": p["mint"],
            "pnl_pct": p["pnl_pct"], "age_min": p["age_min"], "t0": p["entry_ts"],
            "entry": p["entry"], "last": p["last"], "usd": usd,
            "tp": levels.get("tp"), "sl": levels.get("sl"), "trail_stop": levels.get("trail_stop"),
            "liq": app.num((r.get("mem") or {}).get("liq")) or app.num(r.get("liq0")) or None,
            "points": _closes(p["candles"]),
        })
    return out


def trade(data_dir, trade_id):
    """Szczegóły zamkniętej transakcji z wykresem (GeckoTerminal, a gdy zawiedzie, ceny bota)."""
    d = _app(data_dir)._trade_chart_payload(trade_id=trade_id)
    if not d.get("available"):
        return json.dumps({"error": d.get("msg") or "brak transakcji"})
    t = d["trade"]
    candles = (d["chart"] or {}).get("candles") or []
    start, end, entry = t["entry_time"], t["exit_time"], t["entry_price"]
    # świece minutowe: ta z wejściem zaczyna się przed samym wejściem
    held = [c[2] for c in candles if start and end and start - 60 < c[0] <= end]
    levels = d["levels"] or {}
    return json.dumps({
        "name": t["name"], "arm": t["arm"], "reason": t["reason"], "usd": t["size_usd"],
        "pnl_usd": t["realized_pnl"], "pnl_pct": t["realized_pnl_pct"], "hold_min": t["hold_min"],
        "entry_ts": start, "exit_ts": end, "entry": entry, "exit": t["exit_price"],
        "peak_pct": (max(held) / entry - 1) * 100 if held and entry else None,
        "tp": levels.get("tp"), "sl": levels.get("sl"),
        "points": _closes(candles),
    }, allow_nan=False)


def state(data_dir):
    app = _app(data_dir)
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
        "positions": _positions(app, s["positions"]),
        # shortcut: tylko 300 najnowszych, stronicowanie gdy historia urośnie
        "trades": [{k: t[k] for k in ("trade_id", "ts", "name", "reason", "pnl_usd", "pnl_pct")}
                   for t in paper["trades"][:300]],
        "trade_usd": s["trade_usd"],
        "start_usd": paper["start_usd"],
        "min_liq": s["config"]["min_liq"],
        "min_age": s["config"]["min_age"],
        "scan_sec": s["config"]["scan_sec"],
    }, allow_nan=False)
