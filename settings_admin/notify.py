"""ntfy notifications: a durable queue, retries, quiet hours, deduplication.

``emit`` only writes a row (fast, no network), so it does not slow down trading.
Sends the thread ``start_worker``. The content is a short text without secrets; the caller
pass names and reasons, never keys or wallet addresses. Templates and
there are no templates. Events can be muted individually (NTFY_MUTE from the dashboard).
"""

import os
import re
import threading
import time
from urllib.parse import urlsplit

import requests

from . import _connect, export

# ntfy priority 1-5; critical ones bypass quiet hours
EVENTS = {
    "shadow_trade": (2, False), "shadow_problem": (4, False),
    "needs_review": (5, True), "kill_switch": (5, True), "execution_failed": (5, True),
    "backup_failed": (5, True), "position_closed": (3, False), "bot_started": (2, False), "test": (3, True),
    "bot_stalled": (5, True), "loop_error": (5, True),
}
MAX_ATTEMPTS = 5
BACKOFF_SEC = 30
_TABLE = """CREATE TABLE IF NOT EXISTS notifications(
    id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe_key TEXT UNIQUE NOT NULL, event TEXT NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, priority INTEGER NOT NULL, critical INTEGER NOT NULL,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL,
    created_at REAL NOT NULL, last_error TEXT)"""


def config(path=None):
    """Settings from the store (live), and when missing - from the environment."""
    try:
        stored = export(path) if path or _has_store() else {}
    except Exception:
        stored = {}
    get = lambda k, d="": stored.get(k) or os.environ.get(k, d)
    return dict(enabled=get("NTFY_ENABLED", "off") == "on",
                url=os.environ.get("NTFY_URL", "").strip(),     # environment only, see SCHEMA
                topic=get("NTFY_TOPIC"), quiet=get("NTFY_QUIET"),
                muted={e for e in get("NTFY_MUTE").split(",") if e},
                token=os.environ.get("NTFY_TOKEN", ""))


def _has_store():
    from . import settings_path
    return settings_path().is_file()


def _db(path=None):
    con = _connect(path)
    con.execute(_TABLE)
    return con


def in_quiet(spec, now=None):
    """spec 'HH:MM-HH:MM' in local time (the container TZ); the window may pass through midnight."""
    if not spec:
        return False
    t = time.localtime(now)
    cur = t.tm_hour * 60 + t.tm_min
    (a, b) = (int(h) * 60 + int(m) for h, m in (p.split(":") for p in spec.split("-")))
    return a <= cur < b if a <= b else cur >= a or cur < b


def emit(event, key, title, body, path=None):
    """Queues a notification. ``key`` stably identifies the event (deduplication)."""
    cfg = config(path)
    if not (cfg["enabled"] and cfg["url"] and cfg["topic"]) or event not in EVENTS:
        return False
    if event in cfg["muted"] and event != "test":      # a test from the dashboard always passes
        return False
    priority, critical = EVENTS[event]
    con = _db(path)
    try:
        now = time.time()
        cur = con.execute(
            "INSERT OR IGNORE INTO notifications(dedupe_key, event, title, body, priority, "
            "critical, status, next_at, created_at) VALUES (?,?,?,?,?,?,'queued',?,?)",
            (f"{event}:{key}", event, title[:200], body[:1000], priority, int(critical), now, now))
        return cur.rowcount == 1
    finally:
        con.close()


def status(path=None):
    """Summary for the dashboard: without the token, the address without credentials."""
    cfg = config(path)
    parts = urlsplit(cfg["url"])
    host = parts._replace(netloc=parts.netloc.rsplit("@", 1)[-1]).geturl() if cfg["url"] else ""
    return dict(enabled=cfg["enabled"], url=host, topic=cfg["topic"], quiet=cfg["quiet"],
                muted=sorted(cfg["muted"]), token_set=bool(cfg["token"]),
                events=[dict(name=n, priority=p, critical=c) for n, (p, c) in EVENTS.items()
                        if n != "test"])


def _redact(text, cfg):
    for secret in filter(None, (cfg["token"],)):
        text = text.replace(secret, "***")
    return text[:300]


def _post(cfg, row):
    # The token only over HTTPS and without userinfo in the address; over http (e.g. ntfy on the LAN) goes without the token.
    parts = urlsplit(cfg["url"])
    secure = parts.scheme == "https" and "@" not in parts.netloc
    headers = {"Authorization": f"Bearer {cfg['token']}"} if cfg["token"] and secure else {}
    # JSON: ntfy accepts UTF-8 in the title, which HTTP headers cannot carry. TLS: verified by default.
    return requests.post(cfg["url"].rstrip("/"), headers=headers, timeout=10,
                         allow_redirects=False, json=dict(
        topic=cfg["topic"], title=row["title"], message=row["body"], priority=row["priority"]))


def deliver_due(path=None, now=None):
    """Sends the due rows. Returns the number sent."""
    cfg = config(path)
    if not (cfg["enabled"] and cfg["url"] and cfg["topic"]):
        return 0
    now = now if now is not None else time.time()
    quiet = in_quiet(cfg["quiet"], now)
    con = _db(path)
    sent = 0
    try:
        con.row_factory = __import__("sqlite3").Row
        rows = con.execute("SELECT * FROM notifications WHERE status IN ('queued','retrying') "
                           "AND next_at <= ? AND (? = 0 OR critical = 1) "
                           "ORDER BY critical DESC, id LIMIT 20", (now, int(quiet))).fetchall()
        for row in rows:
            # Claim: webui (send_test) and the bot thread read the same queue; without this both will send the row.
            # A crashed process releases its claim itself - the row returns after 60 s.
            if con.execute("UPDATE notifications SET next_at=? WHERE id=? AND next_at=?",
                           (now + 60, row["id"], row["next_at"])).rowcount != 1:
                continue
            attempts = row["attempts"] + 1
            try:
                resp = _post(cfg, row)
                if resp.status_code < 300:
                    con.execute("UPDATE notifications SET status='sent', attempts=?, last_error=NULL "
                                "WHERE id=?", (attempts, row["id"]))
                    sent += 1
                    continue
                error = f"HTTP {resp.status_code}"
                final = resp.status_code in (400, 401, 403, 404)   # retrying will not help
            except requests.RequestException as e:
                error, final = _redact(f"{type(e).__name__}: {e}", cfg), False
            status = "failed" if final or attempts >= MAX_ATTEMPTS else "retrying"
            con.execute("UPDATE notifications SET status=?, attempts=?, last_error=?, next_at=? "
                        "WHERE id=?", (status, attempts, error, now + BACKOFF_SEC * 2 ** attempts,
                                       row["id"]))
    finally:
        con.close()
    return sent


def history(limit=50, path=None):
    con = _db(path)
    try:
        cols = ("id", "event", "title", "priority", "status", "attempts", "created_at", "last_error")
        return [dict(zip(cols, r)) for r in con.execute(
            f"SELECT {','.join(cols)} FROM notifications ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 500)),))]
    finally:
        con.close()


def send_test(path=None):
    """Explicitly invoked by an authorised user; bypasses quiet hours, every call is new."""
    if emit("test", str(time.time()), "CryptoBot: test", "Test notification.", path):
        deliver_due(path)
    return history(1, path)


def start_worker(interval=5.0):
    def loop():
        while True:
            try:
                deliver_due()
            except Exception:
                pass                          # the network/database must not stop the bot
            time.sleep(interval)
    threading.Thread(target=loop, name="ntfy", daemon=True).start()
