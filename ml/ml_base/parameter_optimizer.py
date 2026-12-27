"""Parameter Optimizer — constrained adaptation of strategy parameters.

Advisory only.  Never overwrites the active configuration before validation.
Provides: candidate creation, param validation against ranges, promotion and
rollback, and a simple grid/random search over a bounded space using a
pluggable scoring function.
"""

# Table of contents:
# - ParamSpace
# - validate_params
# - propose_candidate
# - promote_candidate
# - rollback
# - grid_search

import itertools
import json
import math
import random
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from .store import connect, DEFAULT_DB


def _to_float(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out


def validate_params(param_specs, params):
    """Validate params against list of ParamSpec-like dicts/objects. Returns (ok, errors)."""
    errors = []
    specs = { (s.get("name") if isinstance(s, dict) else getattr(s, "name", None)): s for s in (param_specs or []) }
    for name, value in (params or {}).items():
        spec = specs.get(name)
        if spec is None:
            # unknown param -> reject to avoid silent changes
            errors.append(f"unknown param: {name}")
            continue
        if isinstance(spec, dict):
            mn = spec.get("min")
            mx = spec.get("max")
            step = spec.get("step")
        else:
            mn = getattr(spec, "min", None)
            mx = getattr(spec, "max", None)
            step = getattr(spec, "step", None)
        v = _to_float(value)
        if v is None:
            errors.append(f"{name}: not a number")
            continue
        if mn is not None and v < float(mn):
            errors.append(f"{name}: {v} < min {mn}")
        if mx is not None and v > float(mx):
            errors.append(f"{name}: {v} > max {mx}")
        if step is not None and float(step) > 0:
            base = v - (float(mn) if mn is not None else 0.0)
            rem = base % float(step)
            if rem > 1e-9 and abs(rem - float(step)) > 1e-9:
                errors.append(f"{name}: {v} not multiple of step {step}")
    # required safety: reject empty
    if not params:
        errors.append("empty params")
    return (len(errors) == 0, errors)


def _ensure_tables(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS strategy_config_versions (
        version_id TEXT PRIMARY KEY,
        strategy_id TEXT NOT NULL,
        params_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'candidate',
        parent_version_id TEXT,
        created_at REAL NOT NULL,
        promoted_at REAL,
        rolled_back_at REAL,
        reason TEXT,
        metrics_json TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_scv_strategy ON strategy_config_versions(strategy_id);
    CREATE INDEX IF NOT EXISTS idx_scv_status ON strategy_config_versions(status);
    """)


def propose_candidate(strategy_id, params, db_path=DEFAULT_DB, parent_version_id=None,
                     reason=None, metrics=None):
    """Create a candidate config version (does not overwrite active). Returns version_id."""
    vid = str(uuid.uuid4())
    now = time.time()
    con = connect(db_path)
    try:
        _ensure_tables(con)
        con.execute(
            """INSERT INTO strategy_config_versions
               (version_id, strategy_id, params_json, status, parent_version_id,
                created_at, reason, metrics_json)
               VALUES (?, ?, ?, 'candidate', ?, ?, ?, ?)""",
            (vid, str(strategy_id), json.dumps(params, default=str),
             parent_version_id, now, None if reason is None else str(reason),
             None if metrics is None else json.dumps(metrics, default=str)),
        )
        con.commit()
    finally:
        con.close()
    return vid


def get_active_config(strategy_id, db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        _ensure_tables(con)
        row = con.execute(
            """SELECT * FROM strategy_config_versions
               WHERE strategy_id=? AND status='active'
               ORDER BY promoted_at DESC, created_at DESC LIMIT 1""",
            (str(strategy_id),),
        ).fetchone()
        if row is None:
            return None
        out = dict(row)
        try:
            out["params"] = json.loads(out.get("params_json") or "{}")
        except Exception:
            out["params"] = {}
        return out
    finally:
        con.close()


def promote_candidate(version_id, db_path=DEFAULT_DB, reason=None):
    """Atomically promote candidate to active, retiring previous active."""
    con = connect(db_path)
    try:
        _ensure_tables(con)
        row = con.execute(
            "SELECT * FROM strategy_config_versions WHERE version_id=?", (version_id,)
        ).fetchone()
        if row is None:
            return False
        d = dict(row)
        if d.get("status") not in ("candidate", "shadow", "paper"):
            return False
        strategy_id = d["strategy_id"]
        now = time.time()
        # retire current active
        con.execute(
            """UPDATE strategy_config_versions SET status='retired', rolled_back_at=?
               WHERE strategy_id=? AND status='active'""",
            (now, strategy_id),
        )
        con.execute(
            """UPDATE strategy_config_versions SET status='active', promoted_at=?, reason=COALESCE(?, reason)
               WHERE version_id=?""",
            (now, None if reason is None else str(reason), version_id),
        )
        con.commit()
        return True
    finally:
        con.close()


def rollback_config(strategy_id, db_path=DEFAULT_DB, reason=None):
    """Roll back to the most recent retired/previous active config."""
    con = connect(db_path)
    try:
        _ensure_tables(con)
        # find last retired
        row = con.execute(
            """SELECT * FROM strategy_config_versions
               WHERE strategy_id=? AND status='retired'
               ORDER BY rolled_back_at DESC, created_at DESC LIMIT 1""",
            (str(strategy_id),),
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        now = time.time()
        # retire current active
        con.execute(
            """UPDATE strategy_config_versions SET status='retired', rolled_back_at=?
               WHERE strategy_id=? AND status='active'""",
            (now, str(strategy_id)),
        )
        con.execute(
            """UPDATE strategy_config_versions SET status='active', promoted_at=?, reason=COALESCE(?, reason)
               WHERE version_id=?""",
            (now, None if reason is None else str(reason), d["version_id"]),
        )
        con.commit()
        out = dict(d)
        try:
            out["params"] = json.loads(out.get("params_json") or "{}")
        except Exception:
            out["params"] = {}
        return out
    finally:
        con.close()


def grid_search(param_space, score_fn, max_candidates=50):
    """Generate candidate param dicts from a bounded space.

    param_space: dict name -> list of values OR (min, max, step).
    score_fn: callable(params) -> float (higher better). May be None (just generate).
    Returns list of (params, score) sorted desc by score (if score_fn).
    """
    # Build value lists
    value_lists = {}
    for name, spec in (param_space or {}).items():
        if isinstance(spec, (list, tuple)) and len(spec) == 3 and not isinstance(spec[0], str):
            # (min, max, step)
            mn, mx, step = spec
            vals = []
            v = float(mn)
            while v <= float(mx) + 1e-9:
                vals.append(v)
                v += float(step)
            value_lists[name] = vals
        elif isinstance(spec, (list, tuple)):
            value_lists[name] = list(spec)
        else:
            value_lists[name] = [spec]

    # Cartesian product (capped)
    keys = list(value_lists.keys())
    combos = list(itertools.product(*[value_lists[k] for k in keys]))
    if len(combos) > max_candidates:
        random.shuffle(combos)
        combos = combos[:max_candidates]

    results = []
    for combo in combos:
        params = {keys[i]: combo[i] for i in range(len(keys))}
        score = None
        if score_fn is not None:
            try:
                score = float(score_fn(params))
            except Exception:
                score = None
        results.append((params, score))

    if score_fn is not None:
        results.sort(key=lambda x: (x[1] is not None, x[1] if x[1] is not None else float("-inf")), reverse=True)
    return results


__all__ = ["validate_params", "propose_candidate", "get_active_config",
           "promote_candidate", "rollback_config", "grid_search"]
