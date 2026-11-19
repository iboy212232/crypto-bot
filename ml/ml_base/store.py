"""SQLite event store for decision snapshots and later trade outcomes."""
import json, math, sqlite3, uuid, time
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
    CREATE TABLE IF NOT EXISTS shadow_predictions (
      decision_id TEXT PRIMARY KEY,
      candidate_id TEXT NOT NULL,
      estimated_return_pct REAL NOT NULL,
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
      FOREIGN KEY(decision_id) REFERENCES decisions(decision_id)
    );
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


def record_shadow_prediction(decision_id: str, candidate_id: str,
                             estimated_return_pct: float, db_path=DEFAULT_DB):
    """Store one research-only candidate prediction for a captured decision."""
    estimate = float(estimated_return_pct)
    if not math.isfinite(estimate):
        raise ValueError("estimated_return_pct must be finite")
    if not candidate_id or not str(candidate_id).strip():
        raise ValueError("candidate_id is required")
    con = connect(db_path)
    try:
        if not con.execute(
            "SELECT 1 FROM decisions WHERE decision_id=?", (decision_id,)
        ).fetchone():
            raise ValueError("Unknown decision_id")
        try:
            con.execute(
                "INSERT INTO shadow_predictions(decision_id,candidate_id,estimated_return_pct) VALUES(?,?,?)",
                (decision_id, str(candidate_id), estimate),
            )
            con.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("Shadow prediction already exists for decision") from exc
    finally:
        con.close()


def _audit_json(payload: dict) -> str:
    if not isinstance(payload, dict):
        raise ValueError("audit payload must be an object")
    try:
        return json.dumps(payload, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"audit payload must contain finite JSON values: {exc}") from exc


def record_entry_audit(decision_id: str, payload: dict, db_path=DEFAULT_DB):
    """Persist an immutable paper-entry context, separate from ML features."""
    encoded = _audit_json(payload)
    con = connect(db_path)
    try:
        if not con.execute(
            "SELECT 1 FROM decisions WHERE decision_id=?", (decision_id,)
        ).fetchone():
            raise ValueError("Unknown decision_id")
        try:
            con.execute(
                "INSERT INTO decision_audits(decision_id,entry_json,created_at) VALUES(?,?,?)",
                (decision_id, encoded, time.time()),
            )
            con.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("Entry audit already exists for decision") from exc
    finally:
        con.close()


def record_exit_audit(decision_id: str, payload: dict, db_path=DEFAULT_DB):
    """Attach one finalized paper-exit context to its entry audit."""
    encoded = _audit_json(payload)
    con = connect(db_path)
    try:
        cur = con.execute(
            "UPDATE decision_audits SET exit_json=?,closed_at=? "
            "WHERE decision_id=? AND exit_json IS NULL",
            (encoded, time.time(), decision_id),
        )
        con.commit()
        if cur.rowcount != 1:
            raise ValueError("Unknown decision audit or exit audit already recorded")
    finally:
        con.close()


def autopsy_summary(db_path=DEFAULT_DB):
    """Summarize closed paper decisions by observed pool condition and exit."""
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT entry_json,exit_json FROM decision_audits WHERE exit_json IS NOT NULL"
        ).fetchall()
    finally:
        con.close()
    summary = {"closed_decisions": len(rows), "by_pool_condition": {}, "by_exit_reason": {}}
    for row in rows:
        entry, exit_ = json.loads(row["entry_json"]), json.loads(row["exit_json"])
        net = exit_.get("net_return_pct")
        for group, key in (("by_pool_condition", "pool_condition"),
                           ("by_exit_reason", "exit_reason")):
            label = str((entry if group == "by_pool_condition" else exit_).get(key) or "unknown")
            item = summary[group].setdefault(
                label, {"trades": 0, "labeled_trades": 0, "net_return_sum_pct": 0.0}
            )
            item["trades"] += 1
            if net is not None:
                item["labeled_trades"] += 1
                item["net_return_sum_pct"] += float(net)
    for group in (summary["by_pool_condition"], summary["by_exit_reason"]):
        for item in group.values():
            item["mean_net_return_pct"] = (
                item["net_return_sum_pct"] / item["labeled_trades"]
                if item["labeled_trades"] else None
            )
            del item["net_return_sum_pct"]
    return summary


def shadow_metrics(db_path=DEFAULT_DB):
    """Summarize shadow estimates against outcomes once decisions are labeled."""
    con = connect(db_path)
    try:
        rows = con.execute(
            """SELECT p.candidate_id,p.estimated_return_pct,d.net_return_pct
               FROM shadow_predictions p JOIN decisions d USING(decision_id)
               ORDER BY p.candidate_id"""
        ).fetchall()
    finally:
        con.close()
    candidates = {}
    for row in rows:
        item = candidates.setdefault(row["candidate_id"], {
            "predictions": 0, "labeled_predictions": 0, "absolute_error_sum": 0.0,
        })
        item["predictions"] += 1
        if row["net_return_pct"] is not None:
            item["labeled_predictions"] += 1
            item["absolute_error_sum"] += abs(
                row["estimated_return_pct"] - row["net_return_pct"]
            )
    for item in candidates.values():
        count = item.pop("labeled_predictions")
        error_sum = item.pop("absolute_error_sum")
        item["labeled_predictions"] = count
        item["mae"] = error_sum / count if count else None
    labeled = [row for row in rows if row["net_return_pct"] is not None]
    return {
        "predictions": len(rows),
        "labeled_predictions": len(labeled),
        "mae": (sum(abs(r["estimated_return_pct"] - r["net_return_pct"])
                     for r in labeled) / len(labeled)) if labeled else None,
        "by_candidate": candidates,
    }


def claim_training_attempt(row_count: int, db_path=DEFAULT_DB, cadence=10) -> bool:
    """Atomically reserve a training attempt at the initial gate and each cadence."""
    con = connect(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT state_value FROM learning_state WHERE state_key='last_attempt_rows'"
        ).fetchone()
        last = int(row[0]) if row else None
        if last is not None and row_count < last + cadence:
            con.rollback()
            return False
        con.execute(
            "INSERT INTO learning_state(state_key,state_value) VALUES('last_attempt_rows',?) "
            "ON CONFLICT(state_key) DO UPDATE SET state_value=excluded.state_value",
            (str(int(row_count)),),
        )
        con.commit()
        return True
    finally:
        con.close()
