"""The schema and explicit initialisation of the trade ledger (a separate SQLite file).

Specification v2: ``docs/architecture/TRADE_HISTORY_DB_SPEC.md`` (sections 3 and 6).
Schema v1 never reached production, so there is no v1 migration -> v2;
a v1 file is rejected.

The ledger deliberately does NOT use ``ml.ml_base.db.connect()``: that function on
on every connection creates the ML tables and may switch to PostgreSQL.

Nothing happens automatically: the file is created only by
``initialize_ledger()``. Types and SQL are portable (TEXT/REAL/INTEGER), so that
a PostgreSQL backend could be added later.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 2

UNRESOLVED_STATUSES = ("prepared", "submitted", "unknown")


def _digits(column):
    """A raw integer amount as TEXT: full precision above 2**63."""
    return (f"CHECK ({column} IS NULL OR (typeof({column}) = 'text' AND {column} <> '' "
            f"AND {column} NOT GLOB '*[^0-9]*'))")
BUSY_TIMEOUT_SEC = 10.0


class LedgerError(Exception):
    """The base ledger error."""


class LedgerSchemaError(LedgerError):
    """The file is not a ledger or has an unsupported schema version."""


class LedgerNotInitialized(LedgerSchemaError):
    """The ledger file does not exist or was not initialised."""


_TABLES = {
    "ledger_meta": """
        CREATE TABLE ledger_meta (
          key   TEXT PRIMARY KEY,
          value INTEGER NOT NULL
        )""",
    "import_batches": """
        CREATE TABLE import_batches (
          batch_id             TEXT PRIMARY KEY,
          source_kind          TEXT NOT NULL,
          source_path          TEXT NOT NULL,
          source_sha256        TEXT NOT NULL,
          rows_in              INTEGER NOT NULL,
          rows_imported        INTEGER NOT NULL,
          rows_already_present INTEGER NOT NULL,
          rows_rejected        INTEGER NOT NULL,
          status               TEXT NOT NULL
                               CHECK (status IN ('dry-run','running','done','failed')),
          started_at           REAL NOT NULL,
          finished_at          REAL,
          CHECK (status <> 'done'
                 OR rows_in = rows_imported + rows_already_present + rows_rejected)
        )""",
    "import_rejects": """
        CREATE TABLE import_rejects (
          batch_id    TEXT NOT NULL REFERENCES import_batches(batch_id),
          source_line INTEGER NOT NULL,
          raw_text    TEXT NOT NULL,
          reason      TEXT NOT NULL,
          PRIMARY KEY (batch_id, source_line)
        )""",
    "position_journal": """
        CREATE TABLE position_journal (
          position_id      TEXT NOT NULL PRIMARY KEY,
          mode             TEXT NOT NULL CHECK (mode IN ('PAPER','LIVE')),
          arm              TEXT NOT NULL,
          mint             TEXT NOT NULL,
          pool             TEXT,
          decision_id      TEXT,
          state            TEXT NOT NULL CHECK (state IN ('OPEN','CLOSING','CLOSED','ABANDONED')),
          trade_id         TEXT NOT NULL UNIQUE,
          opened_at        REAL NOT NULL CHECK (opened_at > 0),
          state_changed_at REAL NOT NULL,
          payload_json     TEXT NOT NULL
        )""",
    "trades": """
        CREATE TABLE trades (
          trade_id            TEXT NOT NULL PRIMARY KEY,
          seq                 INTEGER NOT NULL UNIQUE,
          position_id         TEXT NOT NULL UNIQUE,
          mode                TEXT NOT NULL CHECK (mode IN ('PAPER','LIVE')),
          arm                 TEXT NOT NULL,
          pool                TEXT,
          mint                TEXT NOT NULL,
          name                TEXT,
          decision_id         TEXT,
          link_confidence     TEXT NOT NULL DEFAULT 'none'
                              CHECK (link_confidence IN ('exact','none')),
          strategy_version_id TEXT,
          params_json         TEXT,
          entry_ts            REAL CHECK (entry_ts IS NULL OR entry_ts > 0),
          exit_ts             REAL NOT NULL CHECK (exit_ts > 0),
          entry_price         REAL,
          exit_price          REAL,
          qty                 REAL,
          size_usd            REAL,
          size_sol            REAL,
          pnl_usd             REAL,
          pnl_pct             REAL,
          pnl_sol             REAL,
          reason              TEXT NOT NULL,
          hold_min            REAL,
          closure_json        TEXT,
          source              TEXT NOT NULL,
          source_ref          TEXT,
          import_batch_id     TEXT REFERENCES import_batches(batch_id),
          legacy_ordinal      INTEGER,
          schema_version      INTEGER NOT NULL,
          created_at          REAL NOT NULL,
          CHECK ((link_confidence = 'none') = (decision_id IS NULL)),
          CHECK (NOT (mode = 'LIVE' AND source = 'bot') OR closure_json IS NOT NULL)
        )""",
    # Presumed historical links: separately, outside the training export.
    "trade_link_candidates": """
        CREATE TABLE trade_link_candidates (
          trade_id    TEXT NOT NULL REFERENCES trades(trade_id),
          decision_id TEXT NOT NULL,
          method      TEXT NOT NULL,
          score       REAL,
          created_at  REAL NOT NULL,
          PRIMARY KEY (trade_id, decision_id, method)
        )""",
    # LIVE executions hang on a position: the buy happens before a trade exists.
    # Row 'prepared' is a durable record of the intent, committed before sending.
    "trade_executions": f"""
        CREATE TABLE trade_executions (
          exec_id                 TEXT NOT NULL PRIMARY KEY,
          position_id             TEXT NOT NULL REFERENCES position_journal(position_id),
          trade_id                TEXT REFERENCES trades(trade_id),
          side                    TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
          status                  TEXT NOT NULL
              CHECK (status IN ('prepared','submitted','unknown','confirmed','failed')),
          request_id              TEXT,
          blockhash               TEXT NOT NULL,
          last_valid_block_height INTEGER,
          sig                     TEXT,
          router                  TEXT,
          slippage_bps            INTEGER,
          planned_sol_lamports    TEXT {_digits("planned_sol_lamports")},
          planned_token_amount    TEXT {_digits("planned_token_amount")},
          sol_lamports            TEXT {_digits("sol_lamports")},
          token_amount            TEXT {_digits("token_amount")},
          evidence_json           TEXT,
          created_at              REAL NOT NULL,
          updated_at              REAL NOT NULL,
          CHECK (request_id IS NOT NULL OR sig IS NOT NULL),
          CHECK (status <> 'confirmed' OR sig IS NOT NULL),
          CHECK (status <> 'failed' OR evidence_json IS NOT NULL)
        )""",
    "ledger_outbox": """
        CREATE TABLE ledger_outbox (
          event_id     TEXT NOT NULL PRIMARY KEY,
          kind         TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          created_at   REAL NOT NULL,
          delivered_at REAL,
          attempts     INTEGER NOT NULL DEFAULT 0,
          last_error   TEXT
        )""",
    # Rejected writes that contradict the history: nothing is lost silently.
    "conflicts": """
        CREATE TABLE conflicts (
          conflict_id      TEXT NOT NULL PRIMARY KEY,
          kind             TEXT NOT NULL CHECK (kind IN ('close','execution')),
          position_id      TEXT NOT NULL,
          trade_id         TEXT,
          payload_json     TEXT NOT NULL,
          differences_json TEXT NOT NULL,
          created_at       REAL NOT NULL,
          resolved_at      REAL,
          resolution       TEXT
        )""",
    "trade_corrections": """
        CREATE TABLE trade_corrections (
          correction_id TEXT NOT NULL PRIMARY KEY,
          trade_id      TEXT NOT NULL REFERENCES trades(trade_id),
          reason        TEXT NOT NULL,
          changes_json  TEXT NOT NULL,
          before_json   TEXT NOT NULL,
          created_at    REAL NOT NULL
        )""",
}

_INDEXES = {
    "ix_trades_exit": "CREATE INDEX ix_trades_exit ON trades(exit_ts DESC, seq)",
    "ix_trades_mode_exit": "CREATE INDEX ix_trades_mode_exit ON trades(mode, exit_ts DESC, seq)",
    "ix_trades_arm": "CREATE INDEX ix_trades_arm ON trades(mode, arm, exit_ts DESC, seq)",
    "ix_trades_mint": "CREATE INDEX ix_trades_mint ON trades(mint)",
    "ix_trades_decision": "CREATE INDEX ix_trades_decision ON trades(decision_id)",
    # PAPER and LIVE have separate CSV files, so row numbers repeat between modes.
    "ux_trades_legacy": "CREATE UNIQUE INDEX ux_trades_legacy ON trades(mode, legacy_ordinal) "
                        "WHERE legacy_ordinal IS NOT NULL",
    "ix_journal_state": "CREATE INDEX ix_journal_state ON position_journal(state)",
    "ix_exec_position": "CREATE INDEX ix_exec_position ON trade_executions(position_id)",
    "ix_outbox_pending": "CREATE INDEX ix_outbox_pending ON ledger_outbox(created_at) "
                         "WHERE delivered_at IS NULL",
    # At most one execution per position side that has not been proven to be
    # failed: no second sale until the first is resolved.
    "ux_exec_position_side": "CREATE UNIQUE INDEX ux_exec_position_side "
                             "ON trade_executions(position_id, side) WHERE status <> 'failed'",
    "ux_exec_sig": "CREATE UNIQUE INDEX ux_exec_sig ON trade_executions(sig) "
                   "WHERE sig IS NOT NULL",
    "ux_exec_request": "CREATE UNIQUE INDEX ux_exec_request ON trade_executions(request_id) "
                       "WHERE request_id IS NOT NULL",
}


def _immutable(name, table, columns):
    changed = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in columns)
    return (f"CREATE TRIGGER {name} BEFORE UPDATE OF {', '.join(columns)} ON {table} "
            f"WHEN {changed} BEGIN SELECT RAISE(ABORT, 'immutable field in {table}'); END")


_TRIGGERS = {
    "trg_journal_identity": _immutable(
        "trg_journal_identity", "position_journal",
        ("position_id", "trade_id", "mode", "arm", "mint", "opened_at")),
    "trg_trades_identity": _immutable(
        "trg_trades_identity", "trades", ("trade_id", "position_id", "mode", "seq")),
    "trg_exec_identity": _immutable(
        "trg_exec_identity", "trade_executions",
        ("exec_id", "position_id", "side", "blockhash", "planned_sol_lamports",
         "planned_token_amount")),
    "trg_exec_live_only": (
        "CREATE TRIGGER trg_exec_live_only BEFORE INSERT ON trade_executions "
        "WHEN (SELECT mode FROM position_journal WHERE position_id = NEW.position_id) "
        "IS NOT 'LIVE' "
        "BEGIN SELECT RAISE(ABORT, 'executions for LIVE positions only'); END"),
}

REQUIRED_TABLES = frozenset(_TABLES)
REQUIRED_INDEXES = frozenset(_INDEXES)
REQUIRED_TRIGGERS = frozenset(_TRIGGERS)


def default_ledger_path() -> Path:
    """``DEX_LEDGER_DB`` or ``trades.sqlite3`` next to the ML database (the same volume)."""
    explicit = (os.getenv("DEX_LEDGER_DB") or "").strip()
    if explicit:
        return Path(explicit)
    ml_db = os.getenv("CRYPTBOT_DB_PATH") or str(
        Path(__file__).resolve().parents[1] / "data" / "ml_events.sqlite3")
    return Path(ml_db).with_name("trades.sqlite3")


def open_sqlite(path, mode="rw") -> sqlite3.Connection:
    """A connection to an existing file (``rw``/``ro``) or the creating one (``rwc``).

    ``isolation_level=None``: we open and close transactions explicitly.
    """
    uri = f"{Path(path).resolve().as_uri()}?mode={mode}"
    con = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_SEC, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        # FULL: a committed transaction survives even a power loss (WAL).
        con.execute("PRAGMA synchronous=FULL")
    except BaseException:
        con.close()
        raise
    return con


def _objects(con, kind):
    rows = con.execute("SELECT name FROM sqlite_master WHERE type=? AND name NOT LIKE 'sqlite_%'",
                       (kind,))
    return {row[0] for row in rows}


def verify_schema(con) -> None:
    """Checks the version and the full set of objects. Changes nothing."""
    tables = _objects(con, "table")
    if "ledger_meta" not in tables:
        raise LedgerNotInitialized("no ledger_meta table - the ledger is not initialised")
    row = con.execute("SELECT value FROM ledger_meta WHERE key='schema_version'").fetchone()
    if row is None or row[0] != SCHEMA_VERSION:
        found = None if row is None else row[0]
        raise LedgerSchemaError(
            f"unsupported ledger schema version: {found!r}, expected {SCHEMA_VERSION}")
    missing = (sorted(REQUIRED_TABLES - tables)
               + sorted(REQUIRED_INDEXES - _objects(con, "index"))
               + sorted(REQUIRED_TRIGGERS - _objects(con, "trigger")))
    if missing:
        raise LedgerSchemaError(f"incomplete ledger schema, missing: {', '.join(missing)}")


def _refuse_foreign_database(tables):
    if tables and "ledger_meta" not in tables:
        raise LedgerSchemaError(
            "the file contains foreign tables and is not a ledger; I refuse to initialise "
            "(check the DEX_LEDGER_DB - must not point to the ML database)")


def initialize_ledger(path) -> bool:
    """Creates the schema in a single transaction. Returns False when the ledger already exists.

    Refuses to work on a foreign database before changing anything in it.
    """
    path = Path(path)
    try:
        if path.exists() and path.stat().st_size > 0:
            probe = open_sqlite(path, "ro")
            try:
                _refuse_foreign_database(_objects(probe, "table"))
            finally:
                probe.close()
        path.parent.mkdir(parents=True, exist_ok=True)
        con = open_sqlite(path, "rwc")
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("BEGIN IMMEDIATE")
            try:
                tables = _objects(con, "table")
                _refuse_foreign_database(tables)
                created = not tables
                if created:
                    for ddl in (*_TABLES.values(), *_INDEXES.values(), *_TRIGGERS.values()):
                        con.execute(ddl)
                    con.execute("INSERT INTO ledger_meta(key,value) VALUES ('schema_version',?)",
                                (SCHEMA_VERSION,))
                    con.execute("INSERT INTO ledger_meta(key,value) VALUES ('version',0)")
                    con.execute("INSERT INTO ledger_meta(key,value) VALUES ('writer_epoch',0)")
                verify_schema(con)
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
            return created
        finally:
            con.close()
    except sqlite3.Error as exc:
        raise LedgerSchemaError(f"cannot initialise the ledger {path}: {exc}") from exc
