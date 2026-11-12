"""SQLite event store for decision snapshots and later trade outcomes."""
import json, sqlite3, uuid, time
from pathlib import Path
from .schema import validate_features, SCHEMA_VERSION

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "ml_events.sqlite3"

def connect(db_path=DEFAULT_DB):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("""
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
    """)
    return con

def record_decision(mint: str, features: dict, ts=None, db_path=DEFAULT_DB) -> str:
    """Call once at decision time, before entry/outcome is known."""
    if not mint or not str(mint).strip():
        raise ValueError("mint is required")
    clean = validate_features(features)
    decision_id = str(uuid.uuid4())
    now = float(ts if ts is not None else time.time())
    con = connect(db_path)
    try:
        con.execute(
            "INSERT INTO decisions(decision_id,ts,mint,strategy,schema_version,features_json) VALUES(?,?,?,?,?,?)",
            (decision_id, now, str(mint), clean["strategy"], SCHEMA_VERSION,
             json.dumps(clean, allow_nan=False))
        )
        con.commit()
    finally:
        con.close()
    return decision_id

def label_outcome(decision_id: str, net_return_pct: float, exit_reason: str,
                  labelled_at=None, db_path=DEFAULT_DB):
    """Call only after the paper position is fully closed and reconciled."""
    value = float(net_return_pct)
    if not (-100.0 <= value <= 10000.0):
        raise ValueError("net_return_pct outside sanity bounds")
    con = connect(db_path)
    try:
        cur = con.execute(
            """UPDATE decisions SET labelled_at=?, net_return_pct=?, exit_reason=?
               WHERE decision_id=? AND labelled_at IS NULL""",
            (float(labelled_at if labelled_at is not None else time.time()),
             value, str(exit_reason), decision_id)
        )
        con.commit()
        if cur.rowcount != 1:
            raise ValueError("Unknown decision_id or outcome already labelled")
    finally:
        con.close()
