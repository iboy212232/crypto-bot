"""Shared bot memory.

Paper-trade outcomes and lessons are stored in the configured database.
SQLite is used by default; PostgreSQL is used when DATABASE_URL (or
SHARED_DATABASE_URL) is set, so several bot instances can share memory.
"""


# Spis treści (sekcje):
# 1. Konfiguracja i progi (env, TTL, progi uczenia)
# 2. Baza danych (connect, db_available, last_db_error)
# 3. Klasyfikacja (bucket, _band_*, _tokens, _similar)
# 4. Rejestracja zdarzeń (record, _log_event, _queue_outbox)
# 5. Lekcje i statystyki (_fetch_lessons, _row_to_lesson, summary)
# 6. Cooldown / check / pattern (cooldown, check, pattern)
# 7. Utrzymanie (trim, snapshot, sync_outbox)
import json
import os
import socket
import time
import uuid
import logging
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

log = logging.getLogger("memory")

# Backward-compatible configuration. The files are still written as an audit log,
# but the database is now the source of truth for lessons.
STATE_FILE = os.getenv("DEX_MEMORY_STATE", "dex_memory.json")
LOG_FILE = os.getenv("DEX_MEMORY_LOG", "dex_memory.jsonl")
WARN_TTL = float(os.getenv("MEMORY_WARN_TTL_D", "60")) * 86400
PATTERN_TTL = float(os.getenv("MEMORY_PATTERN_TTL_D", "90")) * 86400
MIN_SAMPLES = int(os.getenv("MEMORY_MIN_SAMPLES", "8"))
FAST_SAMPLES = int(os.getenv("MEMORY_FAST_SAMPLES", "3"))
WARN_WIN = float(os.getenv("MEMORY_WARN_WIN", "0.25"))
PATTERN_WIN = float(os.getenv("MEMORY_PATTERN_WIN", "0.65"))
PRUNE_WIN = float(os.getenv("MEMORY_PRUNE_WIN", "0.30"))
PATTERN_MIN_N = int(os.getenv("MEMORY_PATTERN_MIN_N", "15"))
WARN_MEAN = float(os.getenv("MEMORY_WARN_MEAN", "-5"))
RECOVER_WIN = float(os.getenv("MEMORY_RECOVER_WIN", "0.50"))
EMA_ALPHA = float(os.getenv("MEMORY_EMA_ALPHA", "0.35"))
SHOCK_PCT = float(os.getenv("MEMORY_SHOCK_PCT", "-50"))
SHOCK_TTL = float(os.getenv("MEMORY_SHOCK_TTL_D", "0.25")) * 86400
SHOCK_REASONS = {"rug", "liq-collapse", "brak-tokenów"}
SIM = float(os.getenv("MEMORY_SIM", "0.70"))
MAX_LESSONS = int(os.getenv("MEMORY_MAX_LESSONS", "500"))

INSTANCE_ID = os.getenv("BOT_INSTANCE_ID", socket.gethostname())
_DB_AVAILABLE = True
_LAST_DB_ERROR = None
_state = None
_dirty = False


def _db_module():
    try:
        from ml.ml_base import db as dbm
        return dbm
    except Exception:
        try:
            import importlib.util
            path = Path(__file__).resolve().parent / "ml" / "ml_base" / "db.py"
            spec = importlib.util.spec_from_file_location("cryptobot_db", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        except Exception:
            return None


def _connect():
    global _DB_AVAILABLE, _LAST_DB_ERROR
    dbm = _db_module()
    if dbm is not None:
        try:
            con = dbm.connect()
            _DB_AVAILABLE = True
            _LAST_DB_ERROR = None
            return con
        except Exception as e:
            _DB_AVAILABLE = False
            _LAST_DB_ERROR = str(e)
            raise
    import sqlite3
    path = Path("dex_memory.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    return con


def db_available():
    try:
        con = _connect()
        con.execute("SELECT 1")
        con.close()
        return True
    except Exception as e:
        global _LAST_DB_ERROR
        _LAST_DB_ERROR = str(e)
        return False


def last_db_error():
    return _LAST_DB_ERROR


def _now():
    return time.time()


def _band_liq(liq):
    liq = float(liq or 0)
    if liq < 10_000:
        return "liq:<10k"
    if liq < 30_000:
        return "liq:10-30k"
    if liq < 100_000:
        return "liq:30-100k"
    return "liq:100k+"


def _band_age(age_min):
    age = float(age_min or 0)
    if age < 30:
        return "age:<30m"
    if age < 120:
        return "age:30-120m"
    return "age:120m+"


def _band_m5(pc):
    pc = float(pc or 0)
    if pc < 0:
        return "m5:<0"
    if pc < 10:
        return "m5:0-10"
    if pc < 30:
        return "m5:10-30"
    return "m5:30+"


def bucket(arm, liq, age_min, pc_m5):
    return f"{arm}|{_band_liq(liq)}|{_band_age(age_min)}|{_band_m5(pc_m5)}"


def _tokens(key):
    return set(key.split("|"))


def _similar(a, b):
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _log_event(ev):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _row_to_lesson(row):
    return {
        "arm": row["arm"],
        "n": int(row["n"] or 0),
        "wins": int(row["wins"] or 0),
        "pnl_sum": float(row["pnl_sum"] or 0),
        "created": float(row["created"] or 0),
        "updated": float(row["updated"] or 0),
        "kind": row["kind"],
        "ttl": float(row["ttl"] or 0),
        "ema_win": None if row["ema_win"] is None else float(row["ema_win"]),
        "ema_pnl": None if row["ema_pnl"] is None else float(row["ema_pnl"]),
        "shock": bool(row["shock"]),
    }


def _fetch_lessons(con, arm=None):
    if arm is None:
        rows = con.execute("SELECT * FROM memory_lessons").fetchall()
    else:
        rows = con.execute("SELECT * FROM memory_lessons WHERE arm=?", (arm,)).fetchall()
    return {row["lesson_key"]: _row_to_lesson(row) for row in rows}


def _load():
    global _state
    try:
        con = _connect()
    except Exception as e:
        log.warning(f"pamięć: baza niedostępna: {e}")
        return {"lessons": {}}
    try:
        lessons = _fetch_lessons(con)
    finally:
        con.close()
    _state = {"lessons": lessons}
    return _state


def _save():
    # Database writes are immediate; kept for compatibility.
    return None


def _sane_pnl(pnl_pct):
    # A long position cannot lose more than 100%; >1000% in one trade has only come from bad price data.
    return -100.0 <= float(pnl_pct) <= 1000.0


def rebuild_in_transaction(con):
    rows = con.execute(
        "SELECT ts, arm, bucket_key, pnl_pct, reason FROM memory_events ORDER BY ts").fetchall()
    con.execute("DELETE FROM memory_lessons")
    used = 0
    for r in rows:
        if r["pnl_pct"] is None or not _sane_pnl(r["pnl_pct"]):
            continue
        _apply(con, r["arm"], r["bucket_key"], float(r["pnl_pct"]), r["reason"], float(r["ts"]))
        used += 1
    _trim_in_transaction(con)
    return rows, used


def rebuild():
    """Recompute all lessons from memory_events (honest stats after the old trim/cooldown bug)."""
    con = _connect()
    try:
        rows, used = rebuild_in_transaction(con)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return {"events": len(rows), "used": used, "skipped": len(rows) - used}


def _apply(con, arm, key, pnl_pct, reason, now):
    """Fold one closed trade into its lesson (shared by record() and rebuild())."""
    lessons = _fetch_lessons(con, arm)
    target = key
    if target not in lessons:
        for k, v in lessons.items():
            if v.get("arm") == arm and _similar(k, key) >= SIM:
                target = k
                break
    row = con.execute("SELECT * FROM memory_lessons WHERE lesson_key=?", (target,)).fetchone()
    if row is None:
        con.execute(
            """INSERT INTO memory_lessons
               (lesson_key, arm, n, wins, pnl_sum, created, updated, kind, ttl,
                ema_win, ema_pnl, shock, instance_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (target, arm, 0, 0, 0.0, now, now, None, 0.0, None, None, 0, INSTANCE_ID),
        )
    item = _row_to_lesson(con.execute(
        "SELECT * FROM memory_lessons WHERE lesson_key=?", (target,)).fetchone())

    item["n"] = int(item["n"]) + 1
    item["wins"] = int(item["wins"]) + (1 if pnl_pct > 0 else 0)
    item["pnl_sum"] = float(item["pnl_sum"]) + float(pnl_pct)
    item["updated"] = now

    w = 1.0 if pnl_pct > 0 else 0.0
    if item.get("ema_win") is None:
        item["ema_win"], item["ema_pnl"] = w, float(pnl_pct)
    else:
        item["ema_win"] = EMA_ALPHA * w + (1 - EMA_ALPHA) * item["ema_win"]
        item["ema_pnl"] = EMA_ALPHA * float(pnl_pct) + (1 - EMA_ALPHA) * item["ema_pnl"]
    ew, ep = item["ema_win"], item["ema_pnl"]

    n, mean = item["n"], item["pnl_sum"] / max(item["n"], 1)
    win = item["wins"] / max(item["n"], 1)
    shock = float(pnl_pct) <= SHOCK_PCT or (reason or "").lower() in SHOCK_REASONS

    kind = item.get("kind")
    ttl = item.get("ttl", 0)
    if shock:
        # A shock must not shorten an already-running statistical WARN.
        ttl = max(now + SHOCK_TTL, ttl if kind == "warn" else 0)
        if n >= MIN_SAMPLES and mean < 0 and (win < WARN_WIN or mean < WARN_MEAN):
            ttl = max(ttl, now + WARN_TTL)
        kind, shock_flag = "warn", True
        log.warning(f"pamięć: szok {key} ({pnl_pct:+.0f}%, {reason}) - blokuję na {SHOCK_TTL/3600:.0f} h")
    elif n >= FAST_SAMPLES and ew is not None and ew < WARN_WIN and ep < 0:
        kind, ttl, shock_flag = "warn", now + WARN_TTL, False
    elif n >= MIN_SAMPLES and mean < 0 and (win < WARN_WIN or mean < WARN_MEAN):
        kind, ttl, shock_flag = "warn", now + WARN_TTL, False
    elif n >= PATTERN_MIN_N and mean > 0 and ew is not None and ew >= PATTERN_WIN and ep > 0:
        # A recent streak alone is not enough: the whole history must be profitable.
        kind, ttl = "pattern", now + PATTERN_TTL
        shock_flag = False
    elif kind == "pattern" and ((ew is not None and ew < PRUNE_WIN) or mean <= 0):
        # Drop the label only; keep n/wins/EMA.
        kind, ttl, shock_flag = None, 0, False
    elif kind == "warn" and n >= FAST_SAMPLES and ew is not None and ew >= RECOVER_WIN and ep > 0:
        kind, ttl, shock_flag = None, 0, False
        log.info(f"pamięć: {key} odzyskał skuteczność {ew:.0%} - zdejmuję WARN")
    else:
        shock_flag = item.get("shock", False)

    con.execute(
        """UPDATE memory_lessons
           SET n=?, wins=?, pnl_sum=?, updated=?, kind=?, ttl=?, ema_win=?, ema_pnl=?, shock=?
           WHERE lesson_key=?""",
        (item["n"], item["wins"], item["pnl_sum"], item["updated"], kind, ttl,
         item["ema_win"], item["ema_pnl"], 1 if shock_flag else 0, target),
    )


def record(arm, liq, age_min, pc_m5, pnl_pct, reason, hold_min, name=None, mint=None):
    global _dirty
    event_id = str(uuid.uuid4())
    key = bucket(arm, liq, age_min, pc_m5)
    now = _now()
    ev = dict(ts=int(now), arm=arm, key=key, pnl_pct=round(float(pnl_pct), 2),
              reason=reason, hold_min=round(float(hold_min), 1),
              name=name, mint=mint, event_id=event_id, instance_id=INSTANCE_ID)
    _log_event(ev)

    try:
        con = _connect()
    except Exception as e:
        _queue_outbox({"action": "record", "event_id": event_id, "args": {
            "arm": arm, "liq": liq, "age_min": age_min, "pc_m5": pc_m5,
            "pnl_pct": pnl_pct, "reason": reason, "hold_min": hold_min,
            "name": name, "mint": mint}})
        log.warning(f"pamięć: zapiszę wynik później (baza niedostępna): {e}")
        return

    try:
        try:
            con.execute(
                """INSERT INTO memory_events
                   (event_id, ts, arm, bucket_key, pnl_pct, reason, hold_min, name, mint, instance_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (event_id, now, arm, key, float(pnl_pct), reason, float(hold_min), name, mint, INSTANCE_ID),
            )
            inserted = True
        except Exception:
            # Duplicate or unavailable event: do not aggregate it twice.
            inserted = False

        if inserted and _sane_pnl(pnl_pct):
            _apply(con, arm, key, float(pnl_pct), reason, now)
        con.commit()
    except Exception as e:
        log.warning(f"pamięć: nie zapisałem wyniku {name}: {e}")
        try:
            con.rollback()
        except Exception:
            pass
    finally:
        try:
            con.close()
        except Exception:
            pass


def cooldown(arm, liq, age_min, pc_m5, minutes=30):
    key = bucket(arm, liq, age_min, pc_m5)
    now = _now()
    try:
        con = _connect()
    except Exception as e:
        _queue_outbox({"action": "cooldown", "args": {
            "arm": arm, "liq": liq, "age_min": age_min, "pc_m5": pc_m5, "minutes": minutes}})
        log.warning(f"pamięć: cooldown zapiszę później (baza niedostępna): {e}")
        return
    try:
        row = con.execute("SELECT * FROM memory_lessons WHERE lesson_key=?", (key,)).fetchone()
        if row is None:
            con.execute(
                """INSERT INTO memory_lessons
                   (lesson_key, arm, n, wins, pnl_sum, created, updated, kind, ttl,
                    ema_win, ema_pnl, shock, instance_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (key, arm, 0, 0, 0.0, now, now, "warn", now + float(minutes) * 60,
                 None, None, 0, INSTANCE_ID),
            )
        elif row["kind"] == "pattern":
            # PATTERN is demoted by record() (PRUNE_WIN); a single loss must not erase it.
            return
        else:
            # Never shorten a longer WARN (60-day stat / 6h shock) nor clear its shock flag.
            ttl = now + float(minutes) * 60
            if row["kind"] == "warn":
                ttl = max(ttl, float(row["ttl"] or 0))
            con.execute(
                """UPDATE memory_lessons
                   SET kind=?, ttl=?, updated=?
                   WHERE lesson_key=?""",
                ("warn", ttl, now, key),
            )
        con.commit()
        log.info(f"pamięć: cooldown {key} na {minutes} min")
    except Exception as e:
        log.warning(f"pamięć: nie mogę zapisać cooldown: {e}")
        try:
            con.rollback()
        except Exception:
            pass
    finally:
        try:
            con.close()
        except Exception:
            pass


def check(arm, liq, age_min, pc_m5):
    try:
        con = _connect()
    except Exception as e:
        log.warning(f"pamięć: baza niedostępna, pomijam blokadę: {e}")
        return True, ""
    now = _now()
    key = bucket(arm, liq, age_min, pc_m5)
    try:
        rows = con.execute("SELECT * FROM memory_lessons WHERE arm=?", (arm,)).fetchall()
    finally:
        con.close()
    lessons = {row["lesson_key"]: _row_to_lesson(row) for row in rows}
    candidates = [key] + [k for k in lessons if k != key and _similar(k, key) >= SIM and lessons[k].get("arm") == arm]
    for k in candidates:
        item = lessons.get(k)
        if not item or item.get("kind") != "warn":
            continue
        if item.get("ttl", 0) < now:
            continue
        n = item["n"]
        win = item["wins"] / max(n, 1)
        mean = item["pnl_sum"] / max(n, 1)
        tag = "szok" if item.get("shock") else "stat"
        return False, f"pamięć[{tag}]: {k} wygrywa {win:.0%} z {n} (śr {mean:+.1f}%)"
    return True, ""


def pattern(arm, liq, age_min, pc_m5):
    try:
        con = _connect()
    except Exception as e:
        log.warning(f"pamięć: baza niedostępna, brak PATTERN: {e}")
        return False
    now = _now()
    key = bucket(arm, liq, age_min, pc_m5)
    try:
        rows = con.execute("SELECT * FROM memory_lessons WHERE arm=?", (arm,)).fetchall()
    finally:
        con.close()
    lessons = {row["lesson_key"]: _row_to_lesson(row) for row in rows}
    candidates = [key] + [k for k in lessons if k != key and _similar(k, key) >= SIM and lessons[k].get("arm") == arm]
    for k in candidates:
        item = lessons.get(k)
        if not item or item.get("kind") != "pattern":
            continue
        if item.get("ttl", 0) and item["ttl"] < now:
            continue
        return True
    return False


def pattern_keys():
    """Active PATTERN bucket keys in one query (for ranking many pools at once)."""
    try:
        con = _connect()
    except Exception:
        return set()
    try:
        rows = con.execute(
            "SELECT lesson_key FROM memory_lessons WHERE kind='pattern' AND (ttl = 0 OR ttl >= ?)",
            (_now(),)).fetchall()
    finally:
        con.close()
    return {row["lesson_key"] for row in rows}


def _trim_in_transaction(con):
    now = _now()
    # Expired WARN/PATTERN: drop the label but keep n/wins/EMA so statistics can accumulate.
    con.execute("DELETE FROM memory_lessons WHERE ttl > 0 AND ttl < ? AND n = 0", (now,))
    con.execute("UPDATE memory_lessons SET kind=NULL, ttl=0, shock=0 WHERE ttl > 0 AND ttl < ?", (now,))
    rows = con.execute("SELECT lesson_key, updated FROM memory_lessons ORDER BY updated ASC").fetchall()
    if len(rows) > MAX_LESSONS:
        for row in rows[:len(rows) - MAX_LESSONS]:
            con.execute("DELETE FROM memory_lessons WHERE lesson_key=?", (row["lesson_key"],))


def trim():
    try:
        con = _connect()
    except Exception as e:
        log.warning(f"pamięć: trim pominięty (baza niedostępna): {e}")
        return
    try:
        _trim_in_transaction(con)
        con.commit()
    except Exception as e:
        log.warning(f"pamięć: trim failed: {e}")
        try:
            con.rollback()
        except Exception:
            pass
    finally:
        try:
            con.close()
        except Exception:
            pass


def summary(limit=8):
    try:
        con = _connect()
    except Exception:
        return []
    now = _now()
    try:
        rows = con.execute("SELECT * FROM memory_lessons").fetchall()
    finally:
        con.close()
    lessons = {row["lesson_key"]: _row_to_lesson(row) for row in rows}
    out = []
    for k, v in lessons.items():
        if v.get("kind") not in ("warn", "pattern"):
            continue
        if v.get("ttl", 0) and v["ttl"] < now:
            continue
        n = v["n"]
        win = v["wins"] / max(n, 1)
        ew = v.get("ema_win")
        ews = f"{ew:.0%}" if ew is not None else "-"
        tag = "szok" if v.get("shock") else "stat"
        out.append(f"{v['kind'].upper()}[{tag}] {k} n={n} win={win:.0%} ema={ews} śr={v['pnl_sum'] / max(n, 1):+.1f}%")
    out.sort(key=lambda x: (not x.startswith("WARN"), x))
    return out[:limit]


def snapshot():
    try:
        con = _connect()
    except Exception:
        return {"lessons": {}}
    try:
        rows = con.execute("SELECT * FROM memory_lessons").fetchall()
    finally:
        con.close()
    return {"lessons": {row["lesson_key"]: _row_to_lesson(row) for row in rows}}


def sync_outbox():
    """Retry memory operations queued during a database outage."""
    dbm = _db_module()
    if dbm is None:
        return 0
    path = Path("dex_memory_outbox.sqlite3")
    if not path.exists():
        return 0
    import sqlite3
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS outbox
                       (id TEXT PRIMARY KEY, created REAL, payload TEXT)""")
        rows = con.execute("SELECT id, payload FROM outbox").fetchall()
    except Exception:
        con.close()
        return 0
    done = 0
    for row in rows:
        try:
            payload = json.loads(row["payload"])
        except Exception:
            continue
        action = payload.get("action")
        args = payload.get("args") or {}
        try:
            if action == "record":
                record(args["arm"], args["liq"], args["age_min"], args["pc_m5"],
                       args["pnl_pct"], args["reason"], args["hold_min"],
                       args.get("name"), args.get("mint"))
            elif action == "cooldown":
                cooldown(args["arm"], args["liq"], args["age_min"], args["pc_m5"],
                         args.get("minutes", 30))
            con.execute("DELETE FROM outbox WHERE id=?", (row["id"],))
            con.commit()
            done += 1
        except Exception:
            continue
    con.close()
    return done


def _queue_outbox(payload):
    import sqlite3
    path = Path("dex_memory_outbox.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS outbox
                       (id TEXT PRIMARY KEY, created REAL, payload TEXT)""")
        con.execute("INSERT INTO outbox(id, created, payload) VALUES (?,?,?)",
                    (str(uuid.uuid4()), _now(), json.dumps(payload)))
        con.commit()
    finally:
        con.close()


