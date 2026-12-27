"""Data for the app screens: the same snapshot() as the web dashboard, without an HTTP server."""
import json
import os
import sqlite3
import time

import android_entry
import android_wallet
import android_settings


def _app(data_dir):
    android_entry.configure(data_dir, trim=False)   # we do not trim the log, the bot may be writing to it
    from gui import app
    return app



def _shadow(data_dir):
    android_entry.configure(data_dir, trim=False)
    import shadow_wallet as sw
    import dex_bot
    path = sw.database(os.environ["DEX_STATE_FILE"])
    if not path.exists():
        sw.initialize(path, dex_bot.ARMS, mode="paper")
    return sw, path


def scanner(data_dir, watched_json, selected=""):
    android_entry.configure(data_dir, trim=False)
    import android_scanner
    return json.dumps(dict(ok=True, **android_scanner.snapshot(data_dir, json.loads(watched_json), selected)),
                      allow_nan=False)


def performance(data_dir):
    import android_metrics
    return json.dumps(dict(ok=True, arms=android_metrics.performance(data_dir)), allow_nan=False)


def shadow_state(data_dir):
    sw, path = _shadow(data_dir)
    return json.dumps(dict(ok=True, **sw.report(path)), allow_nan=False)


def shadow_update(data_dir, changes_json):
    sw, path = _shadow(data_dir)
    try:
        sw.configure(path, json.loads(changes_json))
    except ValueError as exc:
        return json.dumps(dict(ok=False, message=str(exc)))
    return shadow_state(data_dir)


def replay(data_dir, options_json):
    import android_replay
    try:
        result = android_replay.run(data_dir, json.loads(options_json))
        return json.dumps(dict(ok=True, **result), allow_nan=False)
    except ValueError as exc:
        return json.dumps(dict(ok=False, message=str(exc)))

def log_tail(data_dir):
    """Skip the truncated line, which may start in the middle of a confidential address."""
    if os.environ.get("ENV_FILE") != os.path.join(data_dir, ".env"):
        android_entry.configure(data_dir, trim=False)
    try:
        with open(os.path.join(data_dir, "bot.log"), "rb") as stream:
            start = max(0, stream.seek(0, os.SEEK_END) - 65536)
            stream.seek(start)
            tail = stream.read(65536)
            if start:
                tail = tail.partition(b"\n")[2]
    except OSError:
        return ""
    return android_entry.redact(tail.decode("utf-8", errors="replace"))



def _closes(candles):
    return [[c[0], c[4]] for c in candles or []]


def _positions(app, shown):
    """Positions from the snapshot completed with what the position screen needs."""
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
    """Details of a closed trade with a chart (GeckoTerminal, and when it fails, bot prices)."""
    d = _app(data_dir)._trade_chart_payload(trade_id=trade_id)
    if not d.get("available"):
        return json.dumps({"error": d.get("msg") or "no trades"})
    import android_metrics
    paired = android_metrics.paired(data_dir, trade_id)
    t = d["trade"]
    candles = (d["chart"] or {}).get("candles") or []
    start, end, entry = t["entry_time"], t["exit_time"], t["entry_price"]
    # minute candles: the one with the entry starts right before the entry
    held = [c[2] for c in candles if start and end and start - 60 < c[0] <= end]
    levels = d["levels"] or {}
    return json.dumps({
        "shadow": paired, "name": t["name"], "arm": t["arm"], "reason": t["reason"], "usd": t["size_usd"],
        "pnl_usd": t["realized_pnl"], "pnl_pct": t["realized_pnl_pct"], "hold_min": t["hold_min"],
        "entry_ts": start, "exit_ts": end, "entry": entry, "exit": t["exit_price"],
        "peak_pct": (max(held) / entry - 1) * 100 if held and entry else None,
        "tp": levels.get("tp"), "sl": levels.get("sl"),
        "points": _closes(candles),
    }, allow_nan=False)


KEYS = {"jupiter": "JUPITER_API_KEY", "dexscreener_api_key": "DEXSCREENER_API_KEY",
        "rugcheck_api_key": "RUGCHECK_API_KEY", "x_bearer_token": "X_BEARER_TOKEN", "ai_key": "AI_ADVISOR_KEY"}
# form field -> (an .env variable, default)
FIELDS = {
    "max_age_h": ("MAX_AGE_H", "6"), "max_open_arm": ("MAX_OPEN_PER_ARM", "10"),
    "trade_usd": ("TRADE_USD", "10"), "demo_start": ("DEMO_START_USD", "1000"),
    "max_position": ("MAX_POSITION_USD", "100"), "min_age": ("MIN_AGE_MIN", "10"),
    "min_liq": ("MIN_LIQ", "15000"), "scan_sec": ("SCAN_SEC", "150"), "risk_mult": ("MAX_RISK_MULT", "2.0"),
    "ai_mode": ("AI_MODE", "off"), "ai_url": ("AI_ADVISOR_URL", ""), "ai_model": ("AI_ADVISOR_MODEL", ""),
    "wallet_name": ("DEMO_WALLET_NAME", "Demo"),
}


def _current_rpc(app):
    rpc = app.config_get("SOLANA_RPC", app.SETUP.PUBLIC_RPC)
    return "" if rpc == app.SETUP.PUBLIC_RPC else rpc


def config(data_dir):
    """Form values. We do not return secrets, only the information that they are saved."""
    app = _app(data_dir)
    out = {field: app.config_get(env, default) for field, (env, default) in FIELDS.items()}
    out.update(android_settings.config(app))
    out["configured"] = bool(app.SETUP.read_env(app.ENV_FILE))
    out["own_rpc"] = bool(_current_rpc(app))
    out["keys"] = {field: bool(app.config_get(env, "")) for field, env in KEYS.items()}
    out["x_verify_required"] = app.config_get("X_VERIFY_REQUIRED", "false").lower() in ("1", "true", "yes")
    return json.dumps(out)


def save(data_dir, changes):
    """Saved through the dashboard wizard (the same validation). ``changes``: JSON with the changed fields only."""
    app = _app(data_dir)
    changes = json.loads(changes)
    if any(isinstance(value, str) and any(c in value for c in "\r\n\0") for value in changes.values()):
        return json.dumps({"ok": False, "message": "A setting must fit on one line."})
    data = json.loads(config(data_dir))
    data.update(changes)
    for field in ("trade_usd", "demo_start", "max_position", "min_age", "min_liq", "scan_sec", "risk_mult"):
        data[field] = str(data[field]).replace(",", ".").strip()
    try:
        advanced = android_settings.validated(data, changes)
    except ValueError as exc:
        return json.dumps({"ok": False, "message": str(exc)})
    for key, maximum in (("max_age_h", 8760), ("max_open_arm", 100)):
        if key in changes:
            text = str(changes[key]).strip()
            if not text.isascii() or not text.isdigit() or len(text) > 5 or not 1 <= int(text) <= maximum:
                return json.dumps({"ok": False, "message": f"{key} requires a number from 1 to {maximum}"})
            advanced[FIELDS[key][0]] = text
    if "max_age_h" in changes or "min_age" in changes:
        try:
            if float(data["min_age"]) > 60 * float(data["max_age_h"]):
                raise ValueError
        except ValueError:
            return json.dumps({"ok": False, "message": "Check the token age range"})
    rpc = (changes.get("rpc_url") or "").strip()
    if not changes.get("public_rpc"):
        rpc = rpc or _current_rpc(app)
    else:
        rpc = ""
    data.update(mode="quote", rpc_mode="custom" if rpc else "public", rpc_url=rpc)
    if not os.path.exists(app.ENV_FILE):
        open(app.ENV_FILE, "a").close()   # without the file, saving would look for .env.example, which is not in the APK
    ok, message, extra = app.save_setup(data)
    if ok:
        if advanced:
            app.SETUP.write_env(advanced)
            os.environ.update(advanced)
        app.SETUP.write_env({"DEMO_WALLET_NAME": str(data["wallet_name"]).strip()[:40] or "Demo"})
        os.environ["DEMO_WALLET_NAME"] = str(data["wallet_name"]).strip()[:40] or "Demo"
        android_entry.settings_changed()
        message = extra.get("warning") or "Saved"
    return json.dumps({"ok": ok, "message": message})


def save_switches(data_dir, changes):
    app = _app(data_dir)
    changes = json.loads(changes)
    allowed = {"adaptive", *("use_" + arm for arm in android_settings.ARMS)}
    if not isinstance(changes, dict) or not changes or not changes.keys() <= allowed:
        return json.dumps({"ok": False, "message": "Unknown switch"})
    fields = android_settings.config(app)
    fields.update(changes)
    try:
        updates = android_settings.validated(fields, changes)
    except ValueError as exc:
        return json.dumps({"ok": False, "message": str(exc)})
    with open(app.ENV_FILE, "a"):
        pass
    app.SETUP.write_env(updates)
    os.environ.update(updates)
    android_entry.settings_changed()
    return json.dumps({"ok": True})


def copy_stats(data_dir):
    payload = _app(data_dir)._copy_trading_payload()
    summary = (payload.get("paper_positions") or {}).get("summary") or {}
    metrics = payload.get("metrics") or {}
    reasons = metrics.get("decision_reasons") or {}
    rows = []
    for raw, count in sorted(reasons.items(), key=lambda pair: -pair[1])[:8]:
        try:
            codes = json.loads(raw)
            if isinstance(codes, list):
                raw = ", ".join(dict.fromkeys(map(str, codes))) or "OK"
        except ValueError:
            pass
        rows.append(dict(reason=raw, count=count))
    module = payload.get("module_status") or {}
    status = None if module.get("detail") == "NO_EXPLICIT_STATUS" else module.get("status")
    return json.dumps(dict(available=payload.get("available", False),
                           status=status,
                           lag=payload.get("last_event_lag_sec"), paper=summary,
                           summary=payload.get("summary"), events=metrics.get("observed_events"),
                           decisions=metrics.get("decisions"), reasons=rows,
                           signals=payload.get("signals", [])[:20]), allow_nan=False)


def services(data_dir):
    app = _app(data_dir)
    checks = android_settings.check_services(_current_rpc(app) or app.SETUP.PUBLIC_RPC)
    return json.dumps(dict(ok=True, checks=checks, ts=time.time()))


def check_rpc(data_dir, url):
    app = _app(data_dir)
    url = url.strip() or _current_rpc(app) or app.SETUP.PUBLIC_RPC
    started = time.monotonic()
    ok, why = app.SETUP.valid_rpc(url)
    ms = round((time.monotonic() - started) * 1000)
    return json.dumps({"ok": ok, "message": f"Connected, response in {ms} ms" if ok else android_entry.redact(why.replace(url, "[hidden]"))})


def portfolio(data_dir):
    """Demo wallet: balance, contents, operations and value curve."""
    app = _app(data_dir)
    s = app.snapshot(include_copy=False)
    paper = s["paper"]
    positions = _positions(app, s["positions"])
    me = android_wallet.identity(data_dir)
    added = android_wallet.deposits(app.paper_wallet.wallet_file(app.path(app.STATE_FILE)))
    own = [t for t in paper["trades"] if t.get("source") != "transfer"]   # the import does not change the balance
    ops, curve = android_wallet.ledger(paper["start_usd"], me["created"], own, positions, added)
    total = paper["cash_usd"] + android_wallet.open_value(positions)
    app.fx.refresh()
    rate = app.fx.get_rates()["sol_usd"]
    held = [{"name": "USD free", "qty": None, "usd": paper["cash_usd"]}]
    held += [{"name": p["name"], "qty": p["usd"] / p["entry"] if p["entry"] else None,
              "usd": android_wallet.open_value([p]), "open": f"pos:{p['id']}"} for p in positions]
    return json.dumps({
        "name": app.config_get("DEMO_WALLET_NAME", "Demo"), "id": me["id"],
        "sol_usd": rate, "total_usd": total, "cash_usd": paper["cash_usd"], "sol": total / rate if rate else None,
        "closed_pnl": sum(t["pnl_usd"] for t in own),
        "open_pnl": (sum(p["usd"] * p["pnl_pct"] / 100 for p in positions)
                     if all(p["pnl_pct"] is not None for p in positions) else None),
        "holdings": held, "operations": ops[:30], "points": curve + [[s["now"], total]],
    }, allow_nan=False)


def deposit(data_dir, usd, note):
    app = _app(data_dir)
    ok, message = app.paper_wallet.add_deposit(
        app.paper_wallet.wallet_file(app.path(app.STATE_FILE)), usd.replace(",", ".").strip(), note.strip())
    return json.dumps({"ok": ok, "message": message})


def watch_list(data_dir):
    return json.dumps({"wallets": [
        {"address": address, "name": w["name"], "usd": w["snaps"][-1][1] if w["snaps"] else None}
        for address, w in android_wallet.watched(data_dir).items()]})


def watch_add(data_dir, address, name):
    app = _app(data_dir)
    address = address.strip()
    # a private key (87-88 characters) and a seed phrase will not pass; we save nothing from them
    if not app._valid_solana_address(address):
        return json.dumps({"ok": False, "message": "This is not a public Solana address (32-44 characters)."})
    android_wallet.add(data_dir, address, name)
    return json.dumps({"ok": True, "message": ""})


def watch_view(data_dir, address, force):
    app = _app(data_dir)
    if address not in android_wallet.watched(data_dir):
        return json.dumps({"error": "there is no such wallet"})
    error = None
    try:
        entry = android_wallet.refresh(
            data_dir, app.config_get("SOLANA_RPC", app.SETUP.PUBLIC_RPC), address, force == "1")
    except Exception as e:
        # the requests exception text contains the RPC address with the key, so we do not show it
        error = str(e) if str(e).startswith("RPC:") else f"No response ({type(e).__name__})"
        entry = android_wallet.watched(data_dir)[address]
    shown = [h for h in entry["holdings"] if (h["usd"] or 0) >= android_wallet.MIN_SHOWN_USD]
    rest = [h for h in entry["holdings"] if h not in shown]
    return json.dumps({
        "name": entry["name"], "address": address, "error": error,
        "total_usd": entry["snaps"][-1][1] if entry["snaps"] else None,
        "holdings": shown, "rest_n": len(rest), "rest_usd": sum(h["usd"] or 0 for h in rest),
        "points": entry["snaps"],
    }, allow_nan=False)


def watch_remove(data_dir, address):
    android_wallet.remove(data_dir, address)
    return json.dumps({"ok": True, "message": ""})


def export_data(data_dir, dest, categories):
    _app(data_dir)
    import data_transfer
    manifest = data_transfer.export(dest, json.loads(categories))
    return json.dumps({"ok": True, "rows": {n: f["rows"] for n, f in manifest["files"].items()},
                       "bytes": os.path.getsize(dest)})


def import_preview(data_dir, path):
    _app(data_dir)
    import data_transfer
    try:
        return json.dumps(data_transfer.preview(path), allow_nan=False)
    except ValueError as e:
        return json.dumps({"error": str(e)})


def import_apply(data_dir, path, categories):
    app = _app(data_dir)
    import data_transfer
    try:
        added = data_transfer.apply(path, json.loads(categories))
    except ValueError as e:
        return json.dumps({"ok": False, "message": str(e)})
    if added.get("model"):                  # a foreign model never goes into operation right away
        _set_ml_mode(app, "shadow")
    return json.dumps({"ok": True, "added": added})


def _set_ml_mode(app, mode):
    if not os.path.exists(app.ENV_FILE):
        open(app.ENV_FILE, "a").close()
    app.SETUP.write_env({"ML_LEARNER_MODE": mode})
    os.environ["ML_LEARNER_MODE"] = mode
    android_entry.settings_changed()


def model(data_dir):
    app = _app(data_dir)
    from ml.ml_base import strategy_learner as learner
    prop = learner.active_proposal(learner.DEFAULT_DB)
    out = {"mode": app.config_get("ML_LEARNER_MODE", "off"), "proposal": None}
    if prop:
        gate, mults = json.loads(prop["gate_json"]), json.loads(prop["mults_json"])
        out["proposal"] = {
            "ts": prop["ts"], "n_train": prop["n_train"], "cells": len(mults),
            "imported": bool(gate.get("imported")), "delta_usd": gate.get("delta_usd"),
            "delta_p05": gate.get("delta_p05"), "positive_folds": gate.get("positive_folds"),
            "top": sorted(mults.items(), key=lambda kv: -abs(kv[1] - 1))[:8],
        }
    return json.dumps(out)


def model_mode(data_dir, mode):
    if mode not in ("off", "shadow", "active"):
        return json.dumps({"ok": False, "message": "unknown mode"})
    _set_ml_mode(_app(data_dir), mode)
    return json.dumps({"ok": True, "message": ""})


def model_train(data_dir):
    _app(data_dir)
    from ml.ml_base import strategy_learner as learner
    try:
        result = learner.retrain()
    except (FileNotFoundError, KeyError, ValueError, sqlite3.OperationalError):
        return json.dumps({"ok": False, "message":
                           f"Too little data. About this many are needed: {learner.MIN_TRAIN + learner.MIN_OOS} closed trades."})
    status = {"PROPOSED": "There is a new multiplier proposal.",
              "NO_EDGE": "The model found no out-of-sample edge. Nothing changes.",
              "INSUFFICIENT_DATA": f"Too little data. About this many are needed: {learner.MIN_TRAIN + learner.MIN_OOS} trades."}
    return json.dumps({"ok": True, "message": status.get(result["status"], result["status"])})


def state(data_dir):
    app = _app(data_dir)
    s = app.snapshot(include_copy=False)
    paper = s["paper"]
    midnight = time.mktime(time.localtime(s["now"])[:3] + (0, 0, 0, 0, 0, -1))
    today = [t for t in paper["trades"] if t["ts"] >= midnight]
    positions = _positions(app, s["positions"])
    return json.dumps({
        "now": s["now"],
        "state_age": s["state_age"],
        "memory": s.get("memory", []),
        "today_usd": paper["today_pnl_usd"],
        "today_n": len(today),
        "today_wins": sum(t["pnl_usd"] > 0 for t in today),
        "equity_usd": paper["cash_usd"] + android_wallet.open_value(positions),
        "positions": positions,
        # shortcut: only the 300 newest, paging when the history grows
        "configured": bool(app.SETUP.read_env(app.ENV_FILE)),
        "wallet_name": app.config_get("DEMO_WALLET_NAME", "Demo"),
        "trades": [{k: t.get(k) for k in ("trade_id", "ts", "name", "reason", "pnl_usd", "pnl_pct", "arm")}
                   for t in paper["trades"][:300]],
        "trade_usd": s["trade_usd"],
        "start_usd": paper["start_usd"],
        "min_liq": s["config"]["min_liq"],
        "min_age": s["config"]["min_age"],
        "scan_sec": s["config"]["scan_sec"],
    }, allow_nan=False)
