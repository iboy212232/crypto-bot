"""Bounded scanner event store (Phase B).

Observation-only storage for what the scan pipeline discovered, evaluated,
rejected, shortlisted and entered.  Nothing here affects trading decisions.
All writes are best-effort from the caller's point of view: the module raises
on database errors so the caller can wrap it in try/except and keep going.
"""
import json
import os
import time
from pathlib import Path

from .db import connect, DEFAULT_DB

SCAN_INTERVAL_SEC = float(os.getenv("SCAN_SEC", "150"))
RETENTION_ROWS = 5000
RETENTION_HOURS = 48
VALID_STAGES = ("discovered", "evaluated", "rejected", "shortlisted", "entered")
VALID_SECURITY = ("PASS", "FAIL", "UNKNOWN")


def _clean(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def record_scan_event(
    ts=None,
    mint=None,
    pool=None,
    symbol=None,
    stage="discovered",
    reason=None,
    security="UNKNOWN",
    age_min=None,
    liq_usd=None,
    vol_5m=None,
    txns=None,
    price=None,
    arm=None,
    db_path=DEFAULT_DB,
):
    """Insert one scanner event. Returns the new row id."""
    if ts is None:
        ts = time.time()
    if stage not in VALID_STAGES:
        stage = str(stage or "discovered")
    if security not in VALID_SECURITY:
        security = "UNKNOWN"
    con = connect(db_path)
    try:
        cur = con.execute(
            """
            INSERT INTO scan_events
                (ts, mint, pool, symbol, stage, reason, security,
                 age_min, liq_usd, vol_5m, txns, price, arm)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                float(ts),
                mint,
                pool,
                symbol,
                stage,
                reason,
                security,
                _clean(age_min),
                _clean(liq_usd),
                _clean(vol_5m),
                int(txns) if txns is not None else None,
                _clean(price),
                arm,
            ),
        )
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def record_scan_events(events, db_path=DEFAULT_DB):
    """Batch insert scanner events in one transaction."""
    if not events:
        return 0
    rows = []
    for ev in events:
        ev = dict(ev or {})
        ts = ev.get("ts")
        if ts is None:
            ts = time.time()
        stage = ev.get("stage", "discovered")
        if stage not in VALID_STAGES:
            stage = str(stage or "discovered")
        security = ev.get("security", "UNKNOWN")
        if security not in VALID_SECURITY:
            security = "UNKNOWN"
        txns = ev.get("txns")
        rows.append((
            float(ts),
            ev.get("mint"),
            ev.get("pool"),
            ev.get("symbol"),
            stage,
            ev.get("reason"),
            security,
            _clean(ev.get("age_min")),
            _clean(ev.get("liq_usd")),
            _clean(ev.get("vol_5m")),
            int(txns) if txns is not None else None,
            _clean(ev.get("price")),
            ev.get("arm"),
        ))
    con = connect(db_path)
    try:
        con.executemany(
            """
            INSERT INTO scan_events
                (ts, mint, pool, symbol, stage, reason, security,
                 age_min, liq_usd, vol_5m, txns, price, arm)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        con.commit()
        return len(rows)
    finally:
        con.close()


def record_scan_cycle(cycle, db_path=DEFAULT_DB):
    """Insert one scan_cycles row."""
    cycle = dict(cycle or {})
    ts = cycle.get("ts")
    if ts is None:
        ts = time.time()
    con = connect(db_path)
    try:
        cur = con.execute(
            """
            INSERT INTO scan_cycles
                (ts, duration, pools_fetched, unique_tokens, evaluated,
                 rejected, shortlisted, entered, provider_used, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                float(ts),
                _clean(cycle.get("duration")),
                int(cycle.get("pools_fetched") or 0),
                int(cycle.get("unique_tokens") or 0),
                int(cycle.get("evaluated") or 0),
                int(cycle.get("rejected") or 0),
                int(cycle.get("shortlisted") or 0),
                int(cycle.get("entered") or 0),
                cycle.get("provider_used"),
                cycle.get("error"),
            ),
        )
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def prune_scan_events(now=None, db_path=DEFAULT_DB):
    """Keep last RETENTION_ROWS rows or RETENTION_HOURS, whichever is smaller."""
    if now is None:
        now = time.time()
    cutoff = float(now) - RETENTION_HOURS * 3600.0
    con = connect(db_path)
    try:
        con.execute("DELETE FROM scan_events WHERE ts < ?", (cutoff,))
        con.execute(
            """
            DELETE FROM scan_events
            WHERE id NOT IN (
                SELECT id FROM scan_events
                ORDER BY ts DESC, id DESC
                LIMIT ?
            )
            """,
            (RETENTION_ROWS,),
        )
        con.commit()
    finally:
        con.close()


def query_scan_events(limit=50, stage=None, q=None, before=None, db_path=DEFAULT_DB):
    """Newest-first scanner events with optional filters."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 50
    if limit < 1:
        limit = 1
    if limit > 200:
        limit = 200

    where = []
    params = []
    if stage and str(stage).lower() not in ("", "all"):
        where.append("stage = ?")
        params.append(str(stage))
    if q:
        q = str(q).strip()
        if q:
            like = f"%{q}%"
            where.append("(symbol LIKE ? OR mint LIKE ? OR pool LIKE ?)")
            params.extend([like, like, like])
    if before is not None:
        try:
            b = float(before)
            if b < 1e8:
                where.append("id < ?")
            else:
                where.append("ts < ?")
            params.append(b)
        except (TypeError, ValueError):
            pass

    sql = "SELECT * FROM scan_events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY ts DESC, id DESC LIMIT ?"
    params.append(limit)

    con = connect(db_path)
    try:
        rows = con.execute(sql, tuple(params)).fetchall()
    finally:
        con.close()

    out = []
    for r in rows:
        d = dict(r)
        # Normalize Row/JSON friendly types.
        for key in ("ts", "age_min", "liq_usd", "vol_5m", "price"):
            if key in d and d[key] is not None:
                try:
                    d[key] = float(d[key])
                except (TypeError, ValueError):
                    pass
        out.append(d)
    return out


def latest_scan_events(mints, db_path=DEFAULT_DB):
    """Latest event per mint, decisions first; mints without events are skipped."""
    con = connect(db_path)
    try:
        rows = [con.execute("""SELECT * FROM scan_events WHERE mint = ?
            ORDER BY stage IN ('shortlisted','entered','rejected') DESC, ts DESC, id DESC LIMIT 1""",
                            (mint,)).fetchone() for mint in mints]
    finally:
        con.close()
    return [dict(row) for row in rows if row]


# Backwards-friendly aliases.
get_scan_events = query_scan_events
list_scan_events = query_scan_events


def scanner_summary(db_path=DEFAULT_DB):
    """Return a compact summary of the latest scan cycle."""
    con = connect(db_path)
    try:
        row = con.execute(
            "SELECT * FROM scan_cycles ORDER BY ts DESC, id DESC LIMIT 1"
        ).fetchone()
        event_count = con.execute("SELECT COUNT(*) FROM scan_events").fetchone()[0]
    finally:
        con.close()

    if row is None:
        return {
            "available": False,
            "reason": "no scan cycles yet",
            "last_cycle": None,
            "counters": None,
            "last_scan_age": None,
            "stale": True,
            "events_total": int(event_count or 0),
        }

    cycle = dict(row)
    now = time.time()
    last_scan_age = max(0.0, now - float(cycle.get("ts") or now))
    interval = SCAN_INTERVAL_SEC if SCAN_INTERVAL_SEC > 0 else 150.0
    stale = last_scan_age > (2.0 * interval)
    counters = {
        "pools_fetched": int(cycle.get("pools_fetched") or 0),
        "unique_tokens": int(cycle.get("unique_tokens") or 0),
        "evaluated": int(cycle.get("evaluated") or 0),
        "rejected": int(cycle.get("rejected") or 0),
        "shortlisted": int(cycle.get("shortlisted") or 0),
        "entered": int(cycle.get("entered") or 0),
    }
    return {
        "available": True,
        "reason": None,
        "last_cycle": cycle,
        "counters": counters,
        "last_scan_age": round(last_scan_age, 1),
        "stale": bool(stale),
        "events_total": int(event_count or 0),
    }
