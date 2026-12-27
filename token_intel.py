"""Token features logged at entry (Stage C). Write-only for analysis: nothing here filters entries.

Sources: the full RugCheck report (already used by the bot) and, optionally, the stream
PumpPortal subscribeNewToken (PUMPPORTAL_STREAM=true, disabled by default).
No key, wallet or bot data goes to PumpPortal: it only reads the public stream.
"""
import json
import os
import threading
import time
from collections import deque

from ml.ml_base.db import DEFAULT_DB, connect

PUMPPORTAL_STREAM = os.getenv("PUMPPORTAL_STREAM", "false").lower() == "true"
PUMPPORTAL_URL = os.getenv("PUMPPORTAL_URL", "wss://pumpportal.fun/api/data")
# Candidate sources from the same stream (SCAN_SOURCES in dex_bot / the dashboard). Free subscriptions only.
_SRC_NEW, _SRC_MIG = "pumpportal_new_token", "pumpportal_migration"
CAND_TTL_SEC = 3 * 3600
_cands = {_SRC_NEW: deque(maxlen=500), _SRC_MIG: deque(maxlen=500)}  # (ts, mint)
_cand_lock = threading.Lock()


def _sources():
    # read on use, not on import: the dashboard overlays SCAN_SOURCES to the environment only after this module is imported
    return {x.strip() for x in os.getenv("SCAN_SOURCES", "").split(",")}


def _want_new():
    return PUMPPORTAL_STREAM or _SRC_NEW in _sources()


def _stream_enabled():
    return _want_new() or _SRC_MIG in _sources()


def add_candidate(kind, mint, ts=None):
    with _cand_lock:
        _cands[kind].append((float(ts if ts is not None else time.time()), mint))


def candidates(kind, limit=30, now=None):
    """The freshest unique mints from the stream (not older than the TTL), newest first. Does not remove:
    a token younger than MIN_AGE_MIN should return in the next scan, once it passes the age filter."""
    now = float(now if now is not None else time.time())
    out = []
    with _cand_lock:
        for ts, m in reversed(_cands[kind]):
            if now - ts <= CAND_TTL_SEC and m not in out:
                out.append(m)
            if len(out) >= limit:
                break
    return out

_DDL = (
    "CREATE TABLE IF NOT EXISTS token_intel(decision_id TEXT PRIMARY KEY, ts REAL, mint TEXT, intel_json TEXT)",
    "CREATE TABLE IF NOT EXISTS pump_launches(mint TEXT PRIMARY KEY, creator TEXT, ts REAL)",
)


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def extract_intel(report, mint=None):
    """Flattens the RugCheck report to fixed keys. Missing data = None, never 0.

    RugCheck field names taken from existing use and the documentation; not checked against the live API.
    """
    r = report if isinstance(report, dict) else {}
    holders = r.get("totalHolders")
    risks = [x for x in (r.get("risks") or []) if isinstance(x, dict)]
    locks = [_num((m.get("lp") or {}).get("lpLockedPct")) for m in (r.get("markets") or []) if isinstance(m, dict)]
    locks = [x for x in locks if x is not None]
    return {
        "holders": int(holders) if _num(holders) is not None and holders >= 0 else None,
        "creator": r.get("creator") or None,
        "mint_authority_set": (r.get("mintAuthority") is not None) if "mintAuthority" in r else None,
        "freeze_authority_set": (r.get("freezeAuthority") is not None) if "freezeAuthority" in r else None,
        "lp_locked_pct_max": max(locks) if locks else None,
        "risk_names": sorted(str(x.get("name")) for x in risks if x.get("name")),
        "risk_danger": sorted(str(x.get("name")) for x in risks if str(x.get("level", "")).lower() == "danger"),
        "rugcheck_score": _num(r.get("score_normalised", r.get("score"))),
        "pump_suffix": bool(mint) and str(mint).endswith("pump"),
        "launchpad": r.get("launchpad") if isinstance(r.get("launchpad"), str) else None,
    }


def _ensure(con):
    for ddl in _DDL:
        con.execute(ddl)


def record_launch(mint, creator, ts=None, db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        _ensure(con)
        con.execute("INSERT INTO pump_launches(mint,creator,ts) VALUES(?,?,?) ON CONFLICT(mint) DO NOTHING",
                    (mint, creator, float(ts if ts is not None else time.time())))
        con.commit()
    finally:
        con.close()


def prior_launches(creator, before_ts, db_path=DEFAULT_DB):
    """How many launches by this deployer the stream saw before_ts. None without a creator."""
    if not creator:
        return None
    con = connect(db_path)
    try:
        _ensure(con)
        cur = con.execute("SELECT COUNT(*) FROM pump_launches WHERE creator=? AND ts<?", (creator, float(before_ts)))
        return int(cur.fetchone()[0])
    finally:
        con.close()


def stream_seen(mint, db_path=DEFAULT_DB):
    """True/False whether the mint appeared in the pump.fun stream; None when the stream is disabled."""
    if not PUMPPORTAL_STREAM:
        return None
    con = connect(db_path)
    try:
        _ensure(con)
        return con.execute("SELECT 1 FROM pump_launches WHERE mint=?", (mint,)).fetchone() is not None
    finally:
        con.close()


def record_intel(decision_id, mint, intel, ts=None, db_path=DEFAULT_DB):
    """Write to the token_intel table, joined with decisions by decision_id (the result is in decisions)."""
    intel = dict(intel)
    now = float(ts if ts is not None else time.time())
    intel["deployer_prior_launches"] = prior_launches(intel.get("creator"), now, db_path) if PUMPPORTAL_STREAM else None
    intel["pump_stream_seen"] = stream_seen(mint, db_path)
    con = connect(db_path)
    try:
        _ensure(con)
        con.execute("INSERT INTO token_intel(decision_id,ts,mint,intel_json) VALUES(?,?,?,?) "
                    "ON CONFLICT(decision_id) DO NOTHING",
                    (decision_id, now, mint, json.dumps(intel, allow_nan=False)))
        con.commit()
    finally:
        con.close()
    return intel


def handle_message(m, db_path=DEFAULT_DB):
    """One stream message: a migration or a new token. Returns the kind or None."""
    if not isinstance(m, dict) or not m.get("mint"):
        return None
    if m.get("txType") == "migrate":
        if _SRC_MIG in _sources():
            add_candidate(_SRC_MIG, m["mint"])
        return "migration"
    if m.get("traderPublicKey"):
        if _want_new():
            record_launch(m["mint"], m["traderPublicKey"], db_path=db_path)
        if _SRC_NEW in _sources():
            add_candidate(_SRC_NEW, m["mint"])
        return "new"
    return None


def _auth_failed(e):
    code = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)
    return code in (401, 403)


def _stream_loop(log, db_path):  # pragma: no cover - network
    import asyncio
    import websockets

    async def run():
        async with websockets.connect(PUMPPORTAL_URL, ping_interval=20) as ws:
            # free subscriptions only, read-only, no key
            if _want_new():
                await ws.send(json.dumps({"method": "subscribeNewToken"}))
            if _SRC_MIG in _sources():
                await ws.send(json.dumps({"method": "subscribeMigration"}))
            async for raw in ws:
                try:
                    message = json.loads(raw)
                    if handle_message(message, db_path) == 'new' and _want_new():
                        from lab_wallet_feed import launch
                        launch(message)
                except Exception as e:
                    log.warning(f"PumpPortal msg: {e}")

    while True:
        try:
            asyncio.run(run())
        except Exception as e:
            if _auth_failed(e):
                log.error(f"PumpPortal denied access ({e}); the stream requires an API key, which we do not use. "
                          "The pumpportal sources_* are inactive until the bot restarts.")
                return
            log.warning(f"PumpPortal stream: {e}; retry in 30 s")
        time.sleep(30)


def start_stream(log, db_path=DEFAULT_DB):
    """Daemon thread; no-op when neither PUMPPORTAL_STREAM, nor the pumpportal source_* is not enabled."""
    if not _stream_enabled():
        return None
    t = threading.Thread(target=_stream_loop, args=(log, db_path), daemon=True, name="pumpportal")
    t.start()
    return t
