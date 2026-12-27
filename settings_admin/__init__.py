"""Dashboard settings: a typed schema, versions and change history (Phase 1).

Only keys from SCHEMA can be saved. Secrets and hard risk limits are not here
deliberately: they go to ``.env``/code, and not to a table editable from the dashboard. The values
saved here do NOT yet change the bot behaviour (Phase 2 connects the resolver).
"""

import os
import re
import sqlite3
import time
from pathlib import Path

from ml.ml_base.ledger_schema import default_ledger_path

# restart: the bot reads .env at startup, so every change requires a restart (Phase 1).
# default: the bot value when neither the dashboard nor .env sets it (must match dex_bot/
# ai_advisor; a test guards this). The dashboard only shows it, it writes nothing.
SCHEMA = {
    "TRADE_RETENTION_DAYS": dict(type=int, min=0, max=36500, restart=True, default="0"),
    "MAX_POSITION_USD": dict(type=float, min=0, max=100_000, restart=True, default="0"),
    "MIN_AGE_MIN": dict(type=float, min=0.5, max=10_080, restart=True, default="10"),
    "MIN_LIQ": dict(type=float, min=0, max=1e9, restart=True, default="15000"),
    "SCAN_SEC": dict(type=float, min=1, max=3600, restart=True, default="150"),
    "MAX_RISK_MULT": dict(type=float, min=0.1, max=10, restart=True, default="2.0"),
    # where the bot gets candidates (comma-separated list, at least one); pumpportal_* disabled by default
    "SCAN_SOURCES": dict(type=str, restart=True, default="geckoterminal,gmgn,dexscreener_boosts",
                         regex=r"(wallets|gmgn|geckoterminal|dexscreener_boosts|pumpportal_migration|pumpportal_new_token)"
                               r"(,(wallets|gmgn|geckoterminal|dexscreener_boosts|pumpportal_migration|pumpportal_new_token))*"),
    # toggles from the table „Strategy intelligence”; the bot reads them every few seconds. "none" = none disabled.
    "PAPER_ADAPTIVE_MODE": dict(type=str, choices=("true", "false"), restart=False, default="true"),
    "PAPER_DISABLED_ARMS": dict(type=str, restart=False, regex=r"[a-z0-9_]+(,[a-z0-9_]+)*"),
    # "danger" flags from RugCheck, which the bot should not treat as a reason for rejection; empty = block all
    "RUGCHECK_IGNORE": dict(type=str, restart=True, default="",
                            regex=r"|(top10|single_holder|high_ownership|lp_unlocked|low_liquidity|creator_history|symbol_mismatch|missing_metadata)(,(top10|single_holder|high_ownership|lp_unlocked|low_liquidity|creator_history|symbol_mismatch|missing_metadata))*"),
    "AI_MODE": dict(type=str, choices=("off", "shadow", "veto", "helper"), restart=True,
                    default="off"),
    # ntfy: read live by settings_admin.notify, without a restart. The token and server address
    # (NTFY_TOKEN, NTFY_URL) exist only in the environment: an address changed from the dashboard would send the token to a foreign host.
    "NTFY_ENABLED": dict(type=str, choices=("off", "on"), restart=False, default="off"),
    "NTFY_TOPIC": dict(type=str, regex=r"[A-Za-z0-9_-]{1,64}", restart=False),
    # events muted from the dashboard (comma-separated list); empty = all sent
    "NTFY_MUTE": dict(type=str, regex=r"[a-z_,]{0,200}", restart=False),
    "NTFY_QUIET": dict(type=str, regex=r"|([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d",
                       restart=False),
}


class SettingsError(ValueError):
    """Rejected change; nothing was written."""


def settings_path():
    explicit = (os.getenv("SETTINGS_DB") or "").strip()
    return Path(explicit) if explicit else default_ledger_path().with_name("settings.sqlite3")


def _connect(path=None):
    con = sqlite3.connect(str(path or settings_path()), timeout=10, isolation_level=None)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY, value TEXT NOT NULL, version INTEGER NOT NULL,
            updated_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS settings_history(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor TEXT NOT NULL,
            key TEXT NOT NULL, old TEXT, new TEXT, outcome TEXT NOT NULL);
    """)
    return con


def validate(key, raw):
    """Returns the value as text or raises SettingsError with a hint."""
    spec = SCHEMA.get(key)
    if spec is None:
        raise SettingsError(f"{key}: unknown setting (secrets and risk limits are not editable)")
    if spec["type"] is str:
        if "regex" in spec:
            if not isinstance(raw, str) or not re.fullmatch(spec["regex"], raw):
                raise SettingsError(f"{key}: bad format")
        elif raw not in spec["choices"]:
            raise SettingsError(f"{key}: dozwolone {', '.join(spec['choices'])}")
        return raw
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise SettingsError(f"{key}: must be a number") from None
    if value != value or not spec["min"] <= value <= spec["max"]:
        raise SettingsError(f"{key}: range {spec['min']}..{spec['max']}")
    if spec["type"] is int and (not value.is_integer() or isinstance(raw, bool)):
        raise SettingsError(f"{key}: an integer is required")
    return f"{value:g}"


def get_all(path=None):
    con = _connect(path)
    try:
        stored = {k: dict(value=v, version=ver, updated_at=ts)
                  for k, v, ver, ts in con.execute(
                      "SELECT key, value, version, updated_at FROM settings")}
    finally:
        con.close()
    return {k: dict(spec_info(k), **stored.get(k, {})) for k in SCHEMA}


def spec_info(key):
    spec = SCHEMA[key]
    info = dict(type=spec["type"].__name__, restart_required=spec["restart"])
    info.update({n: spec[n] for n in ("min", "max", "choices", "regex", "default") if n in spec})
    return info


def update(changes, actor, path=None):
    """Atomically writes all changes or none. Returns the keys that need a restart."""
    if not isinstance(changes, dict) or not changes:
        raise SettingsError("no changes")
    con = _connect(path)
    try:
        try:
            clean = {k: validate(k, v) for k, v in changes.items()}
        except SettingsError as e:
            con.execute("INSERT INTO settings_history(ts, actor, key, old, new, outcome) "
                        "VALUES (?,?,?,?,?,?)",
                        (time.time(), actor, ",".join(map(str, changes)), None, None,
                         f"rejected: {e}"))
            raise
        con.execute("BEGIN IMMEDIATE")
        try:
            now = time.time()
            for key, value in clean.items():
                row = con.execute("SELECT value, version FROM settings WHERE key = ?",
                                  (key,)).fetchone()
                old, version = (row[0], row[1]) if row else (None, 0)
                if old == value:
                    continue
                con.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?,?)",
                            (key, value, version + 1, now))
                con.execute("INSERT INTO settings_history(ts, actor, key, old, new, outcome) "
                            "VALUES (?,?,?,?,?,'applied')", (now, actor, key, old, value))
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()
    return [k for k in clean if SCHEMA[k]["restart"]]


def clear(key, actor, path=None):
    """Removes a saved override so that the environment (.env/compose) applies again."""
    con = _connect(path)
    try:
        row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row:
            con.execute("DELETE FROM settings WHERE key = ?", (key,))
            con.execute("INSERT INTO settings_history(ts, actor, key, old, new, outcome) "
                        "VALUES (?,?,?,?,NULL,'cleared')", (time.time(), actor, key, row[0]))
    finally:
        con.close()


CONFIG_CONFIRM = "RESET CONFIG"


def reset_config(apply=False, confirm="", actor="owner", path=None):
    """Deletes all saved overrides (.env/compose/bot defaults apply again).

    Does not touch .env, secrets or LIVE_MODE (they are not in SCHEMA). The previous values
    stay in settings_history, so this is also the recovery path.
    """
    keys = sorted(k for k, v in get_all(path).items() if "value" in v)
    out = dict(applied=False, would_clear=keys, confirm_phrase=CONFIG_CONFIRM)
    if not apply:
        return out
    if confirm != CONFIG_CONFIRM:
        raise ValueError(f"type exactly: {CONFIG_CONFIRM}")
    for key in keys:
        clear(key, actor, path)
    return dict(out, applied=True)


def apply_to_environ(path=None):
    """Saved settings win over .env and compose (for keys from SCHEMA).

    Called once, before the bot constants are read. A damaged settings database must not
    stop the bot: then the environment values stay.
    """
    try:
        if not Path(path or settings_path()).is_file():
            return {}               # no file = no overrides; we do not create it at startup
        values = export(path)
    except Exception:
        return {}
    os.environ.update(values)
    return values


def history(limit=100, path=None):
    con = _connect(path)
    try:
        cols = ("id", "ts", "actor", "key", "old", "new", "outcome")
        return [dict(zip(cols, r)) for r in con.execute(
            "SELECT id, ts, actor, key, old, new, outcome FROM settings_history "
            "ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 1000)),))]
    finally:
        con.close()


def export(path=None):
    """Only saved values; there are no secrets in the schema, so there are none here either."""
    return {k: v["value"] for k, v in get_all(path).items() if "value" in v}
