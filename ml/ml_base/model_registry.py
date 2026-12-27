"""Model Registry — versioned ML models with promotion/rollback (Champion/Challenger).

Advisory only.  ML never authorizes trades.  Promotion is atomic and
requires explicit gates; rollback restores the previous champion exactly.
"""

# Table of contents:
# - register_model
# - get_model
# - list_models
# - get_champion
# - promote
# - rollback
# - retire

import json
import time
import uuid
from typing import Any, Dict, List, Optional

from .store import connect, DEFAULT_DB


def _ensure_tables(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS model_registry (
        model_id TEXT PRIMARY KEY,
        version TEXT NOT NULL,
        family TEXT,
        status TEXT NOT NULL DEFAULT 'candidate',
        artifact_hash TEXT,
        schema_version INTEGER,
        dataset_id TEXT,
        dataset_hash TEXT,
        train_start REAL,
        train_end REAL,
        metrics_json TEXT,
        regime_metrics_json TEXT,
        promoted_at REAL,
        retired_at REAL,
        reason TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_mr_status ON model_registry(status);
    CREATE INDEX IF NOT EXISTS idx_mr_family ON model_registry(family);
    """)


def register_model(model_id=None, version="1", family="default", artifact_hash=None,
                   schema_version=None, dataset_id=None, dataset_hash=None,
                   train_start=None, train_end=None, metrics=None, regime_metrics=None,
                   db_path=DEFAULT_DB, status="candidate", reason=None):
    mid = model_id or str(uuid.uuid4())
    now = time.time()
    con = connect(db_path)
    try:
        _ensure_tables(con)
        con.execute(
            """INSERT INTO model_registry
               (model_id, version, family, status, artifact_hash, schema_version,
                dataset_id, dataset_hash, train_start, train_end, metrics_json,
                regime_metrics_json, reason, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (mid, str(version), family, status, artifact_hash,
             None if schema_version is None else int(schema_version),
             dataset_id, dataset_hash,
             None if train_start is None else float(train_start),
             None if train_end is None else float(train_end),
             None if metrics is None else json.dumps(metrics, default=str),
             None if regime_metrics is None else json.dumps(regime_metrics, default=str),
             None if reason is None else str(reason), now),
        )
        con.commit()
    finally:
        con.close()
    return mid


def get_model(model_id, db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        _ensure_tables(con)
        row = con.execute("SELECT * FROM model_registry WHERE model_id=?", (str(model_id),)).fetchone()
        if row is None:
            return None
        out = dict(row)
        for key in ("metrics_json", "regime_metrics_json"):
            try:
                out[key.replace("_json", "")] = json.loads(out.get(key) or "{}")
            except Exception:
                out[key.replace("_json", "")] = {}
        return out
    finally:
        con.close()


def list_models(db_path=DEFAULT_DB, status=None, family=None):
    con = connect(db_path)
    try:
        _ensure_tables(con)
        sql = "SELECT * FROM model_registry"
        params = []
        where = []
        if status is not None:
            where.append("status=?")
            params.append(str(status))
        if family is not None:
            where.append("family=?")
            params.append(str(family))
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC"
        rows = con.execute(sql, tuple(params)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for key in ("metrics_json", "regime_metrics_json"):
                try:
                    d[key.replace("_json", "")] = json.loads(d.get(key) or "{}")
                except Exception:
                    d[key.replace("_json", "")] = {}
            out.append(d)
        return out
    finally:
        con.close()


def get_champion(db_path=DEFAULT_DB, family=None):
    models = list_models(db_path=db_path, status="champion", family=family)
    return models[0] if models else None


def _gates_pass(candidate, champion, gates):
    """Fail-closed promotion gates; missing evidence is not a pass."""
    gates = gates or {}
    metrics = candidate.get("metrics") or {}
    if not isinstance(metrics, dict):
        return False, "candidate metrics missing or invalid"

    min_rows = gates.get("min_rows", 100)
    min_mints = gates.get("min_mints", 50)
    rows = metrics.get("rows", metrics.get("n", metrics.get("count")))
    mints = metrics.get("mints", metrics.get("unique_mints"))
    try:
        if rows is None or int(rows) < int(min_rows):
            return False, f"rows {rows} < {min_rows} or missing"
    except (TypeError, ValueError):
        return False, "invalid rows"
    try:
        if mints is None or int(mints) < int(min_mints):
            return False, f"mints {mints} < {min_mints} or missing"
    except (TypeError, ValueError):
        return False, "invalid mints"

    if champion is not None:
        cmetrics = champion.get("metrics") or {}
        cand_mae = metrics.get("mae", metrics.get("holdout_mae"))
        champ_mae = cmetrics.get("mae", cmetrics.get("holdout_mae"))
        if cand_mae is None or champ_mae is None:
            return False, "candidate/champion holdout MAE missing"
        try:
            cand_mae, champ_mae = float(cand_mae), float(champ_mae)
            if not (cand_mae >= 0 and champ_mae >= 0):
                return False, "invalid MAE"
            if cand_mae > champ_mae:
                return False, f"candidate mae {cand_mae} > champion {champ_mae}"
        except (TypeError, ValueError):
            return False, "invalid MAE"

    if gates.get("max_drift") is not None:
        drift = metrics.get("drift")
        if drift is None:
            return False, "drift metric missing"
        try:
            drift = float(drift)
            if drift < 0 or drift > float(gates["max_drift"]):
                return False, f"drift {drift} exceeds limit {gates['max_drift']}"
        except (TypeError, ValueError):
            return False, "invalid drift"

    if gates.get("require_stability", True) and metrics.get("stable") is not True:
        return False, "stability evidence missing or failed"
    if gates.get("require_out_of_sample", False) and metrics.get("out_of_sample") is not True:
        return False, "out-of-sample validation missing or failed"
    return True, "gates passed"

def promote(candidate_id, db_path=DEFAULT_DB, gates=None, reason=None, force=False):
    """Promote candidate to champion atomically. Returns (ok, msg)."""
    cand = get_model(candidate_id, db_path=db_path)
    if cand is None:
        return False, "candidate not found"
    if cand.get("status") not in ("candidate", "shadow", "paper"):
        return False, f"status {cand.get('status')} not promotable"
    family = cand.get("family")
    champion = get_champion(db_path=db_path, family=family)
    if not force:
        ok, msg = _gates_pass(cand, champion, gates)
        if not ok:
            return False, msg
    con = connect(db_path)
    try:
        _ensure_tables(con)
        now = time.time()
        # retire current champion
        if champion is not None:
            con.execute(
                """UPDATE model_registry SET status='retired', retired_at=?, reason=COALESCE(?, reason)
                   WHERE model_id=?""",
                (now, None if reason is None else str(reason), champion["model_id"]),
            )
        con.execute(
            """UPDATE model_registry SET status='champion', promoted_at=?, reason=COALESCE(?, reason)
               WHERE model_id=?""",
            (now, None if reason is None else str(reason), candidate_id),
        )
        con.commit()
        return True, "promoted"
    finally:
        con.close()


def rollback_model(family=None, db_path=DEFAULT_DB, reason=None):
    """Roll back to the most recent retired champion."""
    con = connect(db_path)
    try:
        _ensure_tables(con)
        # current champion
        champ = get_champion(db_path=db_path, family=family)
        # last retired
        sql = "SELECT * FROM model_registry WHERE status='retired'"
        params = []
        if family is not None:
            sql += " AND family=?"
            params.append(str(family))
        sql += " ORDER BY retired_at DESC, created_at DESC LIMIT 1"
        row = con.execute(sql, tuple(params)).fetchone()
        if row is None:
            return None, "no retired model to restore"
        prev = dict(row)
        now = time.time()
        if champ is not None:
            con.execute(
                """UPDATE model_registry SET status='retired', retired_at=?, reason=COALESCE(?, reason)
                   WHERE model_id=?""",
                (now, None if reason is None else str(reason), champ["model_id"]),
            )
        con.execute(
            """UPDATE model_registry SET status='champion', promoted_at=?, reason=COALESCE(?, reason)
               WHERE model_id=?""",
            (now, None if reason is None else str(reason), prev["model_id"]),
        )
        con.commit()
        return prev["model_id"], "rolled back"
    finally:
        con.close()


def retire_model(model_id, db_path=DEFAULT_DB, reason=None):
    con = connect(db_path)
    try:
        _ensure_tables(con)
        now = time.time()
        con.execute(
            """UPDATE model_registry SET status='retired', retired_at=?, reason=COALESCE(?, reason)
               WHERE model_id=?""",
            (now, None if reason is None else str(reason), str(model_id)),
        )
        con.commit()
        return True
    finally:
        con.close()


__all__ = ["register_model", "get_model", "list_models", "get_champion",
           "promote", "rollback_model", "retire_model"]
