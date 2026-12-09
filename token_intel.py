"""Cechy tokenu logowane przy wejściu (Etap C). Tylko zapis do analizy: nic tu nie filtruje wejść.

Źródła: pełny raport RugCheck (już używany przez bota) oraz, opcjonalnie, strumień
PumpPortal subscribeNewToken (PUMPPORTAL_STREAM=true, domyślnie wyłączony).
Do PumpPortal nie idzie żaden klucz, portfel ani dane bota: tylko odczyt publicznego strumienia.
"""
import json
import os
import threading
import time

from ml.ml_base.db import DEFAULT_DB, connect

PUMPPORTAL_STREAM = os.getenv("PUMPPORTAL_STREAM", "false").lower() == "true"
PUMPPORTAL_URL = os.getenv("PUMPPORTAL_URL", "wss://pumpportal.fun/api/data")

_DDL = (
    "CREATE TABLE IF NOT EXISTS token_intel(decision_id TEXT PRIMARY KEY, ts REAL, mint TEXT, intel_json TEXT)",
    "CREATE TABLE IF NOT EXISTS pump_launches(mint TEXT PRIMARY KEY, creator TEXT, ts REAL)",
)


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def extract_intel(report, mint=None):
    """Spłaszcza raport RugCheck do stałych kluczy. Brak danych = None, nigdy 0.

    Nazwy pól RugCheck wzięte z dotychczasowego użycia i dokumentacji; nie sprawdzone na żywym API.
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
    """Ile startów tego deployera widział strumień przed before_ts. None bez creatora."""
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
    """True/False czy mint pojawił się w strumieniu pump.fun; None gdy strumień wyłączony."""
    if not PUMPPORTAL_STREAM:
        return None
    con = connect(db_path)
    try:
        _ensure(con)
        return con.execute("SELECT 1 FROM pump_launches WHERE mint=?", (mint,)).fetchone() is not None
    finally:
        con.close()


def record_intel(decision_id, mint, intel, ts=None, db_path=DEFAULT_DB):
    """Zapis do tabeli token_intel, łączonej z decisions po decision_id (wynik jest w decisions)."""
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


def _stream_loop(log, db_path):  # pragma: no cover - sieć
    import asyncio
    import websockets

    async def run():
        async with websockets.connect(PUMPPORTAL_URL, ping_interval=20) as ws:
            await ws.send(json.dumps({"method": "subscribeNewToken"}))  # tylko odczyt, bez klucza
            async for raw in ws:
                try:
                    m = json.loads(raw)
                    if m.get("mint") and m.get("traderPublicKey"):
                        record_launch(m["mint"], m["traderPublicKey"], db_path=db_path)
                except Exception as e:
                    log.warning(f"PumpPortal msg: {e}")

    while True:
        try:
            asyncio.run(run())
        except Exception as e:
            log.warning(f"PumpPortal stream: {e}; ponowna próba za 30 s")
        time.sleep(30)


def start_stream(log, db_path=DEFAULT_DB):
    """Daemon thread; no-op gdy PUMPPORTAL_STREAM != true."""
    if not PUMPPORTAL_STREAM:
        return None
    t = threading.Thread(target=_stream_loop, args=(log, db_path), daemon=True, name="pumpportal")
    t.start()
    return t
