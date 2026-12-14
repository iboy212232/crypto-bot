"""Database backend selection for shared bot state.

SQLite remains the default for local/offline use and tests. PostgreSQL is
used when DATABASE_URL (or SHARED_DATABASE_URL) is set, allowing several
bot instances to share paper trades, outcomes and lessons.
"""

# Spis treści (główne elementy):
# - database_url
# - backend_name
# - _adapt_sql
# - DBConnection
# - init_schema
# - connect


import os
import re
import sqlite3
from pathlib import Path

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except Exception:  # pragma: no cover - optional dependency
    psycopg2 = None
    RealDictCursor = None

DEFAULT_DB = Path(os.getenv(
    "CRYPTBOT_DB_PATH",
    str(Path(__file__).resolve().parents[1] / "data" / "ml_events.sqlite3"),
))


def database_url():
    return (os.getenv("DATABASE_URL") or os.getenv("SHARED_DATABASE_URL") or "").strip()


def backend_name(db_path=None):
    if db_path is None or (str(db_path) == str(DEFAULT_DB)):
        if database_url():
            return "postgres"
    return "sqlite"


def _adapt_sql(sql, backend):
    if backend != "postgres":
        return sql
    out = []
    single = double = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'" and not double:
            # Handle SQL escaped single quotes ('').
            if single and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            single = not single
            out.append(ch)
        elif ch == '"' and not single:
            double = not double
            out.append(ch)
        elif ch == "?" and not single and not double:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class DBConnection:
    def __init__(self, raw, backend):
        self._raw = raw
        self.backend = backend
        self.row_factory = getattr(raw, "row_factory", None)

    def cursor(self):
        if self.backend == "postgres":
            return self._raw.cursor(cursor_factory=RealDictCursor)
        return self._raw.cursor()

    def execute(self, sql, params=None):
        cur = self.cursor()
        cur.execute(_adapt_sql(sql, self.backend), params or ())
        return cur

    def executemany(self, sql, seq_of_params):
        cur = self.cursor()
        adapted = _adapt_sql(sql, self.backend)
        cur.executemany(adapted, seq_of_params)
        return cur

    def executescript(self, sql):
        if self.backend == "postgres":
            cur = self.cursor()
            # psycopg2 can execute multiple statements in one call.
            cur.execute(sql)
            return cur
        return self._raw.executescript(sql)

    def commit(self):
        return self._raw.commit()

    def rollback(self):
        return self._raw.rollback()

    def close(self):
        return self._raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            try:
                self.commit()
            except Exception:
                pass
        else:
            try:
                self.rollback()
            except Exception:
                pass
        self.close()
        return False


_SQLITE_SCHEMA = r"""
CREATE TABLE IF NOT EXISTS decisions (
  decision_id TEXT PRIMARY KEY,
  ts REAL NOT NULL,
  mint TEXT NOT NULL,
  strategy TEXT NOT NULL,
  schema_version INTEGER NOT NULL,
  features_json TEXT NOT NULL,
  labelled_at REAL,
  net_return_pct REAL,
  exit_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_decisions_ts ON decisions(ts);
CREATE INDEX IF NOT EXISTS idx_decisions_mint ON decisions(mint);
CREATE TABLE IF NOT EXISTS shadow_predictions (
  decision_id TEXT PRIMARY KEY,
  candidate_id TEXT NOT NULL,
  estimated_return_pct REAL NOT NULL,
  model_id TEXT,
  model_version TEXT,
  schema_version INTEGER,
  regime TEXT,
  uncertainty REAL,
  probability_positive REAL,
  prediction_timestamp REAL,
  FOREIGN KEY(decision_id) REFERENCES decisions(decision_id)
);
CREATE TABLE IF NOT EXISTS learning_state (
  state_key TEXT PRIMARY KEY,
  state_value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decision_audits (
  decision_id TEXT PRIMARY KEY,
  entry_json TEXT NOT NULL,
  exit_json TEXT,
  created_at REAL NOT NULL,
  closed_at REAL,
  regime TEXT,
  regime_version INTEGER,
  regime_snapshot_id TEXT,
  mode TEXT NOT NULL DEFAULT 'PAPER',
  FOREIGN KEY(decision_id) REFERENCES decisions(decision_id)
);
CREATE TABLE IF NOT EXISTS rejections (
  rejection_id TEXT PRIMARY KEY,
  mint TEXT,
  pool TEXT,
  detected_at REAL NOT NULL,
  source TEXT,
  stage TEXT,
  reason_code TEXT NOT NULL,
  reason_text TEXT,
  provider TEXT,
  metadata_json TEXT,
  schema_version INTEGER NOT NULL DEFAULT 1,
  dedup_key TEXT,
  created_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_rejections_detected ON rejections(detected_at);
CREATE TABLE IF NOT EXISTS market_regime_snapshots (
  snapshot_id TEXT PRIMARY KEY,
  ts REAL NOT NULL,
  as_of REAL,
  regime TEXT NOT NULL,
  regime_version INTEGER NOT NULL,
  freshness_sec REAL,
  data_complete INTEGER NOT NULL DEFAULT 0,
  sources_json TEXT,
  features_json TEXT,
  created_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_mrs_ts ON market_regime_snapshots(ts);
CREATE INDEX IF NOT EXISTS idx_mrs_regime ON market_regime_snapshots(regime);
CREATE TABLE IF NOT EXISTS adaptive_recommendations (
  recommendation_id TEXT PRIMARY KEY,
  created_at REAL NOT NULL,
  ts REAL,
  regime TEXT,
  regime_version TEXT,
  mode TEXT NOT NULL DEFAULT 'OBSERVE_ONLY',
  status TEXT NOT NULL DEFAULT 'BASELINE',
  baseline INTEGER NOT NULL DEFAULT 1,
  recommended_ranking_json TEXT,
  baseline_ranking_json TEXT,
  rationale TEXT,
  input_stats_json TEXT,
  algorithm_version INTEGER,
  cooldown_active INTEGER NOT NULL DEFAULT 0,
  kill_switch INTEGER NOT NULL DEFAULT 0,
  rolled_back INTEGER NOT NULL DEFAULT 0,
  rollback_reason TEXT,
  metadata_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_ar_ts ON adaptive_recommendations(ts);
CREATE INDEX IF NOT EXISTS idx_ar_regime ON adaptive_recommendations(regime);
CREATE TABLE IF NOT EXISTS model_evaluations (
  evaluation_id TEXT PRIMARY KEY,
  created_at REAL NOT NULL,
  candidate_id TEXT,
  champion_id TEXT,
  decision TEXT,
  metrics_json TEXT,
  report_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_me_created ON model_evaluations(created_at);
CREATE TABLE IF NOT EXISTS adaptive_state (
  key TEXT PRIMARY KEY,
  value TEXT,
  updated_at REAL
);
CREATE TABLE IF NOT EXISTS memory_events (
  event_id TEXT PRIMARY KEY,
  ts REAL NOT NULL,
  arm TEXT NOT NULL,
  bucket_key TEXT NOT NULL,
  pnl_pct REAL NOT NULL,
  reason TEXT,
  hold_min REAL,
  name TEXT,
  mint TEXT,
  instance_id TEXT,
  created_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_memory_events_ts ON memory_events(ts);
CREATE TABLE IF NOT EXISTS memory_lessons (
  lesson_key TEXT PRIMARY KEY,
  arm TEXT NOT NULL,
  n INTEGER NOT NULL DEFAULT 0,
  wins INTEGER NOT NULL DEFAULT 0,
  pnl_sum REAL NOT NULL DEFAULT 0,
  created REAL NOT NULL,
  updated REAL NOT NULL,
  kind TEXT,
  ttl REAL NOT NULL DEFAULT 0,
  ema_win REAL,
  ema_pnl REAL,
  shock INTEGER NOT NULL DEFAULT 0,
  instance_id TEXT,
  metadata_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_lessons_arm ON memory_lessons(arm);
CREATE TABLE IF NOT EXISTS memory_outbox (
  outbox_id TEXT PRIMARY KEY,
  created_at REAL NOT NULL,
  payload_json TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT
);
CREATE TABLE IF NOT EXISTS adaptive_switches (
  switch_id TEXT PRIMARY KEY,
  ts REAL NOT NULL,
  from_ranking TEXT,
  to_ranking TEXT,
  reason TEXT,
  created_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_as_ts ON adaptive_switches(ts);
CREATE TABLE IF NOT EXISTS adaptive_profiles (
  profile_id TEXT PRIMARY KEY,
  created_at REAL NOT NULL,
  mode TEXT NOT NULL,
  status TEXT NOT NULL,
  ranking_json TEXT NOT NULL,
  evidence_json TEXT,
  activated_at REAL,
  rolled_back_at REAL,
  rollback_reason TEXT
);
CREATE TABLE IF NOT EXISTS scan_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  mint TEXT,
  pool TEXT,
  symbol TEXT,
  stage TEXT NOT NULL,
  reason TEXT,
  security TEXT,
  age_min REAL,
  liq_usd REAL,
  vol_5m REAL,
  txns INTEGER,
  price REAL,
  arm TEXT,
  created_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_scan_events_ts ON scan_events(ts);
CREATE INDEX IF NOT EXISTS idx_scan_events_stage ON scan_events(stage);
CREATE INDEX IF NOT EXISTS idx_scan_events_mint ON scan_events(mint);
CREATE TABLE IF NOT EXISTS scan_cycles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  duration REAL,
  pools_fetched INTEGER,
  unique_tokens INTEGER,
  evaluated INTEGER,
  rejected INTEGER,
  shortlisted INTEGER,
  entered INTEGER,
  provider_used TEXT,
  error TEXT,
  created_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_scan_cycles_ts ON scan_cycles(ts);
CREATE TABLE IF NOT EXISTS strategy_manifests (
  manifest_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  manifest_json TEXT NOT NULL,
  created_at REAL NOT NULL DEFAULT (unixepoch()),
  updated_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_sm_strategy ON strategy_manifests(strategy_id);
CREATE INDEX IF NOT EXISTS idx_sm_version ON strategy_manifests(strategy_id, version);
CREATE TABLE IF NOT EXISTS strategy_signals (
  signal_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  asset TEXT,
  mint TEXT,
  pool TEXT,
  direction TEXT NOT NULL,
  timestamp REAL NOT NULL,
  expires_at REAL,
  confidence REAL,
  reasons_json TEXT,
  reason_codes_json TEXT,
  entry_levels_json TEXT,
  exit_levels_json TEXT,
  recommended_risk REAL,
  snapshot_id TEXT,
  metadata_json TEXT,
  created_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_ss_strategy ON strategy_signals(strategy_id);
CREATE INDEX IF NOT EXISTS idx_ss_timestamp ON strategy_signals(timestamp);
"""

_POSTGRES_SCHEMA = _SQLITE_SCHEMA.replace("unixepoch()", "EXTRACT(EPOCH FROM NOW())")


def init_schema(conn):
    conn.executescript(_POSTGRES_SCHEMA if conn.backend == "postgres" else _SQLITE_SCHEMA)
    # Additive migrations for pre-existing SQLite tables.
    if conn.backend == "sqlite":
        for stmt in (
            "ALTER TABLE decision_audits ADD COLUMN regime TEXT",
            "ALTER TABLE decision_audits ADD COLUMN regime_version INTEGER",
            "ALTER TABLE decision_audits ADD COLUMN regime_snapshot_id TEXT",
            "ALTER TABLE decision_audits ADD COLUMN mode TEXT NOT NULL DEFAULT 'PAPER'",
            # Starsze bazy powstały przed tymi kolumnami; bez nich shadow_metrics pada.
            "ALTER TABLE shadow_predictions ADD COLUMN model_id TEXT",
            "ALTER TABLE shadow_predictions ADD COLUMN model_version TEXT",
            "ALTER TABLE shadow_predictions ADD COLUMN schema_version INTEGER",
            "ALTER TABLE shadow_predictions ADD COLUMN regime TEXT",
            "ALTER TABLE shadow_predictions ADD COLUMN uncertainty REAL",
            "ALTER TABLE shadow_predictions ADD COLUMN probability_positive REAL",
            "ALTER TABLE shadow_predictions ADD COLUMN prediction_timestamp REAL",
        ):
            try:
                conn.execute(stmt)
            except Exception:
                pass
    conn.commit()


_SCHEMA_READY = set()


def connect(db_path=None, *, force_sqlite=False):
    if force_sqlite or not database_url() or (db_path is not None and str(db_path) != str(DEFAULT_DB)):
        path = Path(db_path) if db_path is not None else DEFAULT_DB
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(str(path))
        raw.row_factory = sqlite3.Row
        try:
            raw.execute("PRAGMA journal_mode=WAL")
        except Exception:
            pass
        conn = DBConnection(raw, "sqlite")
        # Schemat raz na plik (po numerze i-węzła, więc podmieniony plik dostaje go znowu).
        try:
            key = (str(path.resolve()), os.stat(path).st_ino)
        except OSError:
            key = None
        # Ten sam numer może dostać nowy, pusty plik: przy trafieniu sprawdzamy jedną tabelę.
        if key is None or key not in _SCHEMA_READY or conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='decisions'").fetchone() is None:
            init_schema(conn)
            if key is not None:
                _SCHEMA_READY.add(key)
        return conn
    if psycopg2 is None:
        raise RuntimeError("DATABASE_URL is set but psycopg2 is not installed")
    url = database_url()
    raw = psycopg2.connect(url, connect_timeout=5)     # pętla bota nie może wisieć na bazie
    conn = DBConnection(raw, "postgres")
    # Raz na proces: CREATE INDEX blokuje tabele, także gdy indeks już istnieje.
    # shortcut: baza wyczyszczona w trakcie działania dostanie schemat dopiero po restarcie
    if url not in _SCHEMA_READY:
        init_schema(conn)
        _SCHEMA_READY.add(url)
    return conn
