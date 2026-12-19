"""Ustawienia panelu: typowany schemat, wersje i historia zmian (Faza 1).

Tylko klucze ze SCHEMA da się zapisać. Sekretów i twardych limitów ryzyka tu nie ma
celowo: trafiają do ``.env``/kodu, a nie do tabeli edytowalnej z panelu. Wartości
zapisane tutaj NIE zmieniają jeszcze działania bota (Faza 2 podłącza resolver).
"""

import os
import re
import sqlite3
import time
from pathlib import Path

from ml.ml_base.ledger_schema import default_ledger_path

# restart: bot czyta .env przy starcie, więc każda zmiana wymaga restartu (Faza 1).
# default: wartość bota, gdy ani panel, ani .env jej nie ustawia (musi zgadzać się z dex_bot/
# ai_advisor; pilnuje tego test). Panel ją tylko pokazuje, nic jej nie zapisuje.
SCHEMA = {
    "TRADE_RETENTION_DAYS": dict(type=int, min=0, max=36500, restart=True, default="0"),
    "MAX_POSITION_USD": dict(type=float, min=0, max=100_000, restart=True, default="0"),
    "MIN_AGE_MIN": dict(type=float, min=0.5, max=10_080, restart=True, default="10"),
    "MIN_LIQ": dict(type=float, min=0, max=1e9, restart=True, default="15000"),
    "SCAN_SEC": dict(type=float, min=1, max=3600, restart=True, default="150"),
    "MAX_RISK_MULT": dict(type=float, min=0.1, max=10, restart=True, default="2.0"),
    # skąd bot bierze kandydatów (lista po przecinku, min. jedno); pumpportal_* domyślnie wyłączone
    "SCAN_SOURCES": dict(type=str, restart=True, default="geckoterminal,gmgn,dexscreener_boosts",
                         regex=r"(wallets|gmgn|geckoterminal|dexscreener_boosts|pumpportal_migration|pumpportal_new_token)"
                               r"(,(wallets|gmgn|geckoterminal|dexscreener_boosts|pumpportal_migration|pumpportal_new_token))*"),
    # przełączniki z tabelki „Inteligencja strategii”; bot czyta je co kilka sekund. "none" = żadna wyłączona.
    "PAPER_ADAPTIVE_MODE": dict(type=str, choices=("true", "false"), restart=False, default="true"),
    "PAPER_DISABLED_ARMS": dict(type=str, restart=False, regex=r"[a-z0-9_]+(,[a-z0-9_]+)*"),
    # flagi "danger" z RugCheck, których bot ma nie traktować jako powodu odrzucenia; puste = blokują wszystkie
    "RUGCHECK_IGNORE": dict(type=str, restart=True, default="",
                            regex=r"|(top10|single_holder|high_ownership|lp_unlocked|low_liquidity|creator_history|symbol_mismatch|missing_metadata)(,(top10|single_holder|high_ownership|lp_unlocked|low_liquidity|creator_history|symbol_mismatch|missing_metadata))*"),
    "AI_MODE": dict(type=str, choices=("off", "shadow", "veto", "helper"), restart=True,
                    default="off"),
    # ntfy: czytane na bieżąco przez settings_admin.notify, bez restartu. Token i adres serwera
    # (NTFY_TOKEN, NTFY_URL) są tylko w środowisku: zmieniony z panelu adres wysłałby token obcemu hostowi.
    "NTFY_ENABLED": dict(type=str, choices=("off", "on"), restart=False, default="off"),
    "NTFY_TOPIC": dict(type=str, regex=r"[A-Za-z0-9_-]{1,64}", restart=False),
    # zdarzenia wyciszone z panelu (lista po przecinku); puste = wszystkie wysyłane
    "NTFY_MUTE": dict(type=str, regex=r"[a-z_,]{0,200}", restart=False),
    "NTFY_QUIET": dict(type=str, regex=r"|([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d",
                       restart=False),
}


class SettingsError(ValueError):
    """Odrzucona zmiana; nic nie zapisano."""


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
    """Zwraca wartość w postaci tekstowej albo zgłasza SettingsError z podpowiedzią."""
    spec = SCHEMA.get(key)
    if spec is None:
        raise SettingsError(f"{key}: nieznane ustawienie (sekrety i limity ryzyka nie są edytowalne)")
    if spec["type"] is str:
        if "regex" in spec:
            if not isinstance(raw, str) or not re.fullmatch(spec["regex"], raw):
                raise SettingsError(f"{key}: zły format")
        elif raw not in spec["choices"]:
            raise SettingsError(f"{key}: dozwolone {', '.join(spec['choices'])}")
        return raw
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise SettingsError(f"{key}: musi być liczbą") from None
    if value != value or not spec["min"] <= value <= spec["max"]:
        raise SettingsError(f"{key}: zakres {spec['min']}..{spec['max']}")
    if spec["type"] is int and (not value.is_integer() or isinstance(raw, bool)):
        raise SettingsError(f"{key}: wymagana liczba całkowita")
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
    """Atomowo zapisuje wszystkie zmiany albo żadnej. Zwraca klucze wymagające restartu."""
    if not isinstance(changes, dict) or not changes:
        raise SettingsError("brak zmian")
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
    """Usuwa zapisane nadpisanie, żeby znów obowiązywało środowisko (.env/compose)."""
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
    """Kasuje wszystkie zapisane nadpisania (znów .env/compose/domyślne bota).

    Nie dotyka .env, sekretów ani LIVE_MODE (nie ma ich w SCHEMA). Poprzednie wartości
    zostają w settings_history, więc to jest też ścieżka odzysku.
    """
    keys = sorted(k for k, v in get_all(path).items() if "value" in v)
    out = dict(applied=False, would_clear=keys, confirm_phrase=CONFIG_CONFIRM)
    if not apply:
        return out
    if confirm != CONFIG_CONFIRM:
        raise ValueError(f"wpisz dokładnie: {CONFIG_CONFIRM}")
    for key in keys:
        clear(key, actor, path)
    return dict(out, applied=True)


def apply_to_environ(path=None):
    """Zapisane ustawienia wygrywają z .env i compose (dla kluczy ze SCHEMA).

    Wołane raz, przed odczytem stałych bota. Uszkodzona baza ustawień nie może
    zatrzymać bota: wtedy zostają wartości z środowiska.
    """
    try:
        if not Path(path or settings_path()).is_file():
            return {}               # brak pliku = brak nadpisań; nie tworzymy go przy starcie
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
    """Tylko zapisane wartości; sekretów w schemacie nie ma, więc nie ma ich i tu."""
    return {k: v["value"] for k, v in get_all(path).items() if "value" in v}
