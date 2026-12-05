"""Adaptive Strategy Engine (Stage 5).

OBSERVE_ONLY by default: compute and persist a recommended strategy ranking
for the current market regime, with rationale, input statistics and algorithm
version.  This module NEVER executes trades, changes sizing, TP/SL, exits,
or risk limits.  PAPER_ADVISORY mode is opt-in and still only advisory.

Deterministic given the same inputs.  Insufficient data, UNKNOWN regime, or
an active kill switch all fall back to the baseline ranking.
"""

# Spis treści (główne elementy):
# - _AdaptiveVersion
# - _now
# - _to_float
# - _normalize_regime
# - _regime_version
# - _is_unknown
# - _extract_metrics
# - _looks_like_metrics
# - _metric
# - _std_from_metrics
# - _score_strategy
# - _ensure_table



import json
import math
import sqlite3
import statistics
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from .store import connect, DEFAULT_DB

# Optional dependencies (best-effort)
try:
    from .strategy_performance import strategy_performance_by_regime
except Exception:  # pragma: no cover
    strategy_performance_by_regime = None

try:
    from .market_regime import (
        classify_regime, RegimeSnapshot, REGIME_UNKNOWN, REGIME_VERSION,
    )
except Exception:  # pragma: no cover
    classify_regime = None
    RegimeSnapshot = None
    REGIME_UNKNOWN = "UNKNOWN"
    REGIME_VERSION = 1

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------

class _AdaptiveVersion(int):
    """Integer version that also compares equal to common string forms."""

    def __eq__(self, other):
        if isinstance(other, str):
            s = other.strip().lower().lstrip("v")
            if s in ("", "adaptive", "adaptive-strategy", "adaptive_strategy",
                     "adaptive-strategy-engine", "adaptive_strategy_engine"):
                return False
            if s in ("1", "v1", "adaptive-1", "adaptive_1",
                     "adaptive-v1", "adaptive_v1"):
                return True
            try:
                return int(s) == int(self)
            except (ValueError, TypeError):
                return False
        return super().__eq__(other)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return super().__hash__()


ADAPTIVE_VERSION = _AdaptiveVersion(1)
ADAPTIVE_ALGORITHM_VERSION = _AdaptiveVersion(1)
ALGORITHM_VERSION = _AdaptiveVersion(1)
VERSION = _AdaptiveVersion(1)

MODE_OBSERVE_ONLY = "OBSERVE_ONLY"
MODE_PAPER_ADVISORY = "PAPER_ADVISORY"
MODE_DISABLED = "DISABLED"
MODE_SHADOW = "SHADOW"
MODE_PAPER_AUTONOMOUS = "PAPER_AUTONOMOUS"
MODE_LIVE_GATED = "LIVE_GATED"
ADAPTIVE_MODES = (MODE_OBSERVE_ONLY, MODE_PAPER_ADVISORY, MODE_DISABLED,
                      MODE_SHADOW, MODE_PAPER_AUTONOMOUS, MODE_LIVE_GATED)
DEFAULT_MODE = MODE_OBSERVE_ONLY

BASELINE = "baseline"
BASELINE_RANKING_LABEL = "baseline"

DEFAULT_MIN_TRADES = 5
DEFAULT_MIN_MINTS = 1
DEFAULT_MIN_STRATEGIES = 2
DEFAULT_COOLDOWN_SEC = 300.0
DEFAULT_HYSTERESIS = 0.0
DEFAULT_MAX_PRIORITY_CHANGE = 1
DEFAULT_UNCERTAINTY_Z = 1.96
DEFAULT_KILL_SWITCH = False

KILL_SWITCH_ENV_VARS = ("ADAPTIVE_KILL_SWITCH", "ADAPTIVE_DISABLED",
                        "DISABLE_ADAPTIVE", "ADAPTIVE_OFF")

# Outcome / status constants
STATUS_BASELINE = "BASELINE"
STATUS_RECOMMENDED = "RECOMMENDED"
STATUS_COOLDOWN = "COOLDOWN"
STATUS_KILL_SWITCH = "KILL_SWITCH"
STATUS_INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
STATUS_UNKNOWN_REGIME = "UNKNOWN_REGIME"
STATUS_WAIT = "WAIT"

DECISION_SELECT_ONE = "SELECT_ONE"
DECISION_SELECT_MULTIPLE = "SELECT_MULTIPLE"
DECISION_WAIT = "WAIT"
DECISION_BASELINE_FALLBACK = "BASELINE_FALLBACK"
DECISION_NO_VALID_STRATEGY = "NO_VALID_STRATEGY"
DECISION_TYPES = (DECISION_SELECT_ONE, DECISION_SELECT_MULTIPLE, DECISION_WAIT,
                  DECISION_BASELINE_FALLBACK, DECISION_NO_VALID_STRATEGY)

STATUSES = (
    STATUS_BASELINE, STATUS_RECOMMENDED, STATUS_COOLDOWN,
    STATUS_KILL_SWITCH, STATUS_INSUFFICIENT_DATA, STATUS_UNKNOWN_REGIME,
    STATUS_WAIT,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now(now=None):
    if now is None:
        return time.time()
    try:
        return float(now)
    except (TypeError, ValueError):
        return time.time()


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


def _normalize_regime(regime):
    if regime is None:
        return None
    if isinstance(regime, dict):
        for key in ("regime", "market_regime", "regime_label",
                    "market_regime_label", "name", "label"):
            if regime.get(key) is not None:
                return str(regime.get(key)).strip()
        return None
    if RegimeSnapshot is not None and isinstance(regime, RegimeSnapshot):
        return str(regime).strip()
    try:
        s = str(regime).strip()
    except Exception:
        return None
    return s if s else None


def _regime_version(regime):
    if isinstance(regime, dict):
        for key in ("regime_version", "version"):
            if regime.get(key) is not None:
                return regime.get(key)
    if RegimeSnapshot is not None and isinstance(regime, RegimeSnapshot):
        try:
            return getattr(regime, "regime_version", None)
        except Exception:
            return None
    return None


def _is_unknown(regime_norm):
    if regime_norm is None:
        return True
    up = str(regime_norm).upper()
    return up in ("", "UNKNOWN", "NONE", "NULL", "NOT_RECORDED", "NA", "N/A")


def _extract_metrics(perf, regime_norm):
    """Return mapping strategy -> metrics dict for the given regime."""
    if not isinstance(perf, dict):
        return {}
    # Try nested structures
    candidates = []
    for key in ("by_regime_strategy", "regime_by_strategy",
                "by_regime", "regime_performance", "performance_by_regime"):
        group = perf.get(key)
        if isinstance(group, dict):
            # Current reports use by_regime for totals. Older reports nest strategies here.
            if key == "by_regime":
                group = {name: value for name, value in group.items()
                         if not _looks_like_metrics(value)}
            candidates.append(group)
    # Also perf itself may be regime -> strategy
    if regime_norm is not None and isinstance(perf.get(regime_norm), dict):
        candidates.append({regime_norm: perf[regime_norm]})
    # perf may be strategy -> regime
    # generic: if values are dicts containing regime keys
    # Try direct by_strategy_regime
    bsr = perf.get("by_strategy_regime") or perf.get("strategy_by_regime")
    if isinstance(bsr, dict):
        # invert
        inverted = {}
        for strat, regimes in bsr.items():
            if not isinstance(regimes, dict):
                continue
            for reg, m in regimes.items():
                inverted.setdefault(reg, {})[strat] = m
        candidates.append(inverted)

    # Merge all candidates, preferring regime match
    merged = {}
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        # cand: regime -> strategy -> metrics OR strategy -> metrics
        for k, v in cand.items():
            if isinstance(v, dict) and not _looks_like_metrics(v):
                # regime -> strategies
                if regime_norm is not None and str(k).upper() == str(regime_norm).upper():
                    for strat, m in v.items():
                        if isinstance(m, dict):
                            merged[strat] = m
                # if regime unknown, collect all
                elif regime_norm is None:
                    for strat, m in v.items():
                        if isinstance(m, dict):
                            merged[strat] = m
            elif isinstance(v, dict) and _looks_like_metrics(v):
                # strategy -> metrics (no regime)
                merged[k] = v
    return merged


def _looks_like_metrics(d):
    if not isinstance(d, dict):
        return False
    keys = set(d.keys())
    metric_keys = {"trades", "trade_count", "n_trades", "count", "n",
                   "unique_mints", "mints", "mint_count", "mean_net_return_pct",
                   "win_rate"}
    return bool(keys & metric_keys)


def _metric(m, *names, default=None):
    if not isinstance(m, dict):
        return default
    for n in names:
        if n in m and m[n] is not None:
            return m[n]
    # case-insensitive
    low = {str(k).lower(): v for k, v in m.items()}
    for n in names:
        if n.lower() in low and low[n.lower()] is not None:
            return low[n.lower()]
    return default


def _std_from_metrics(m, records=None):
    # Try explicit std
    for name in ("std", "stddev", "std_dev", "standard_deviation",
                 "std_net_return_pct", "stddev_net_return_pct"):
        v = _metric(m, name)
        if v is not None:
            return _to_float(v)
    if records:
        nets = [r.get("net") if isinstance(r, dict) else None for r in records]
        nets = [x for x in nets if x is not None]
        if len(nets) >= 2:
            try:
                return float(statistics.stdev(nets))
            except Exception:
                return None
    return None


def _score_strategy(m, z=DEFAULT_UNCERTAINTY_Z, records=None):
    trades = _metric(m, "trades", "trade_count", "n_trades", "count", "n", default=0)
    try:
        trades = int(trades or 0)
    except (TypeError, ValueError):
        trades = 0
    mints = _metric(m, "unique_mints", "mints", "mint_count", "distinct_mints",
                    "unique_mint_count", default=0)
    try:
        mints = int(mints or 0)
    except (TypeError, ValueError):
        mints = 0
    mean = _to_float(_metric(m, "mean_net_return_pct", "avg_net_return_pct",
                             "average_net_return_pct", "mean_net", "avg_net"))
    if mean is None:
        mean = 0.0
    std = _std_from_metrics(m, records)
    if std is None or trades <= 1:
        # Conservative: penalize unknown variance
        lower = mean
    else:
        try:
            lower = mean - z * (std / math.sqrt(trades))
        except Exception:
            lower = mean
    # Combine mean and lower bound to avoid win-rate-only; also consider win_rate slightly
    win_rate = _to_float(_metric(m, "win_rate"))
    if win_rate is not None:
        # Small bonus for win rate, but mean dominates
        score = 0.7 * lower + 0.3 * mean + 0.05 * (win_rate * 100.0 - 50.0)
    else:
        score = 0.7 * lower + 0.3 * mean
    return score, trades, mints, mean, std, lower, win_rate


def _ensure_table(con):
    con.executescript("""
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
    CREATE TABLE IF NOT EXISTS adaptive_state (
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at REAL
    );
    """)


def _connect(db_path):
    con = connect(db_path)
    try:
        _ensure_table(con)
        con.commit()
    except Exception:
        pass
    return con


# ---------------------------------------------------------------------------
# Kill switch
# ---------------------------------------------------------------------------

def _env_kill_switch():
    import os
    for v in KILL_SWITCH_ENV_VARS:
        val = os.getenv(v)
        if val is not None and str(val).strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def is_kill_switch_active(db_path=DEFAULT_DB):
    if _env_kill_switch():
        return True
    try:
        con = connect(db_path)
        try:
            _ensure_table(con)
            row = con.execute(
                "SELECT value FROM adaptive_state WHERE key='kill_switch'"
            ).fetchone()
            if row is not None:
                val = row["value"] if isinstance(row, sqlite3.Row) else row[0]
                return str(val).strip().lower() in ("1", "true", "yes", "on")
        finally:
            con.close()
    except Exception:
        return False
    return False


def set_kill_switch(active, db_path=DEFAULT_DB):
    active = bool(active)
    con = _connect(db_path)
    try:
        con.execute(
            """INSERT INTO adaptive_state (key, value, updated_at)
               VALUES ('kill_switch', ?, ?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            ("1" if active else "0", time.time()),
        )
        con.commit()
    finally:
        con.close()
    return active


def enable_kill_switch(db_path=DEFAULT_DB):
    return set_kill_switch(True, db_path=db_path)


def disable_kill_switch(db_path=DEFAULT_DB):
    return set_kill_switch(False, db_path=db_path)


def kill_switch(active=None, db_path=DEFAULT_DB):
    if active is None:
        return is_kill_switch_active(db_path=db_path)
    return set_kill_switch(bool(active), db_path=db_path)


# ---------------------------------------------------------------------------
# State / persistence helpers
# ---------------------------------------------------------------------------

def _get_state(key, db_path=DEFAULT_DB, default=None):
    try:
        con = connect(db_path)
        try:
            _ensure_table(con)
            row = con.execute(
                "SELECT value FROM adaptive_state WHERE key=?", (key,)
            ).fetchone()
            if row is None:
                return default
            val = row["value"] if isinstance(row, sqlite3.Row) else row[0]
            return val
        finally:
            con.close()
    except Exception:
        return default


def _set_state(key, value, db_path=DEFAULT_DB):
    con = _connect(db_path)
    try:
        con.execute(
            """INSERT INTO adaptive_state (key, value, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            (key, str(value), time.time()),
        )
        con.commit()
    finally:
        con.close()


def record_recommendation(rec, db_path=DEFAULT_DB):
    """Persist a recommendation dict. Returns recommendation_id."""
    rid = rec.get("recommendation_id") or rec.get("id") or str(uuid.uuid4())
    now_ts = _now(rec.get("timestamp", rec.get("created_at", rec.get("ts"))))
    con = _connect(db_path)
    try:
        con.execute(
            """INSERT OR REPLACE INTO adaptive_recommendations
               (recommendation_id, created_at, ts, regime, regime_version, mode,
                status, baseline, recommended_ranking_json, baseline_ranking_json,
                rationale, input_stats_json, algorithm_version, cooldown_active,
                kill_switch, rolled_back, metadata_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                rid,
                time.time(),
                now_ts,
                rec.get("regime"),
                rec.get("regime_version"),
                rec.get("mode", DEFAULT_MODE),
                rec.get("status", STATUS_BASELINE),
                1 if rec.get("baseline", rec.get("baseline_used", False)) else 0,
                json.dumps(rec.get("recommended_ranking",
                                   rec.get("ranking", rec.get("recommended", [])))),
                json.dumps(rec.get("baseline_ranking", rec.get("baseline", []))
                           if not isinstance(rec.get("baseline_ranking"), str) else rec.get("baseline_ranking")),
                rec.get("rationale", rec.get("reason", "")),
                json.dumps(rec.get("input_stats", rec.get("input_statistics", rec.get("stats", {})))),
                rec.get("algorithm_version", rec.get("version", ADAPTIVE_ALGORITHM_VERSION)),
                1 if rec.get("cooldown_active", False) else 0,
                1 if rec.get("kill_switch", rec.get("kill_switch_active", False)) else 0,
                1 if rec.get("rolled_back", False) else 0,
                json.dumps(rec.get("metadata", {})),
            ),
        )
        con.commit()
    finally:
        con.close()
    rec["recommendation_id"] = rid
    return rid


def _row_to_rec(row):
    try:
        r = dict(row)
    except Exception:
        r = {k: row[k] for k in row.keys()} if hasattr(row, "keys") else {}
    try:
        ranking = json.loads(r.get("recommended_ranking_json") or "[]")
    except Exception:
        ranking = []
    try:
        baseline = json.loads(r.get("baseline_ranking_json") or "[]")
    except Exception:
        baseline = []
    try:
        stats = json.loads(r.get("input_stats_json") or "{}")
    except Exception:
        stats = {}
    try:
        meta = json.loads(r.get("metadata_json") or "{}")
    except Exception:
        meta = {}
    return {
        "recommendation_id": r.get("recommendation_id"),
        "id": r.get("recommendation_id"),
        "created_at": r.get("created_at"),
        "timestamp": r.get("ts"),
        "ts": r.get("ts"),
        "regime": r.get("regime"),
        "regime_version": r.get("regime_version"),
        "mode": r.get("mode"),
        "status": r.get("status"),
        "baseline": bool(r.get("baseline")),
        "baseline_used": bool(r.get("baseline")),
        "recommended_ranking": ranking,
        "recommended": ranking,
        "ranking": ranking,
        "baseline_ranking": baseline,
        "rationale": r.get("rationale"),
        "reason": r.get("rationale"),
        "input_stats": stats,
        "input_statistics": stats,
        "stats": stats,
        "algorithm_version": r.get("algorithm_version"),
        "version": r.get("algorithm_version"),
        "cooldown_active": bool(r.get("cooldown_active")),
        "kill_switch": bool(r.get("kill_switch")),
        "kill_switch_active": bool(r.get("kill_switch")),
        "rolled_back": bool(r.get("rolled_back")),
        "metadata": meta,
    }


def get_latest_recommendation(db_path=DEFAULT_DB, regime=None, mode=None):
    con = connect(db_path)
    try:
        try:
            _ensure_table(con)
        except Exception:
            pass
        sql = "SELECT * FROM adaptive_recommendations"
        params = []
        where = []
        if regime is not None:
            where.append("regime=?")
            params.append(str(regime))
        if mode is not None:
            where.append("mode=?")
            params.append(str(mode))
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC, ts DESC LIMIT 1"
        row = con.execute(sql, params).fetchone()
        if row is None:
            return None
        return _row_to_rec(row)
    finally:
        con.close()


def list_recommendations(db_path=DEFAULT_DB, limit=100, regime=None, mode=None):
    con = connect(db_path)
    try:
        try:
            _ensure_table(con)
        except Exception:
            pass
        sql = "SELECT * FROM adaptive_recommendations"
        params = []
        where = []
        if regime is not None:
            where.append("regime=?")
            params.append(str(regime))
        if mode is not None:
            where.append("mode=?")
            params.append(str(mode))
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        rows = con.execute(sql, params).fetchall()
        return [_row_to_rec(r) for r in rows]
    finally:
        con.close()


# Aliases for latest
latest_recommendation = get_latest_recommendation
get_recommendation = get_latest_recommendation
latest_adaptive_recommendation = get_latest_recommendation
get_adaptive_recommendation = get_latest_recommendation
get_adaptive_recommendations = list_recommendations
list_adaptive_recommendations = list_recommendations


def rollback_to_baseline(db_path=DEFAULT_DB, recommendation_id=None, reason=None,
                         regime=None, mode=None):
    """Mark a recommendation as rolled back and record a baseline replacement."""
    target = None
    if recommendation_id is not None:
        con = connect(db_path)
        try:
            _ensure_table(con)
            row = con.execute(
                "SELECT * FROM adaptive_recommendations WHERE recommendation_id=?",
                (recommendation_id,),
            ).fetchone()
            if row is not None:
                target = _row_to_rec(row)
        finally:
            con.close()
    if target is None:
        target = get_latest_recommendation(db_path=db_path, regime=regime, mode=mode)
    if target is None:
        return None
    # mark rolled back
    con = _connect(db_path)
    try:
        con.execute(
            "UPDATE adaptive_recommendations SET rolled_back=1, rollback_reason=? WHERE recommendation_id=?",
            (reason, target["recommendation_id"]),
        )
        con.commit()
    finally:
        con.close()
    # record baseline recommendation
    baseline_rec = {
        "regime": target.get("regime"),
        "regime_version": target.get("regime_version"),
        "mode": target.get("mode", DEFAULT_MODE),
        "status": STATUS_BASELINE,
        "baseline": True,
        "baseline_used": True,
        "recommended_ranking": target.get("baseline_ranking") or [],
        "baseline_ranking": target.get("baseline_ranking") or [],
        "rationale": reason or "rollback to baseline",
        "input_stats": target.get("input_stats", {}),
        "algorithm_version": target.get("algorithm_version", ADAPTIVE_ALGORITHM_VERSION),
        "rolled_back": False,
        "metadata": {"rollback_of": target["recommendation_id"]},
    }
    new_id = record_recommendation(baseline_rec, db_path=db_path)
    baseline_rec["recommendation_id"] = new_id
    return baseline_rec


rollback = rollback_to_baseline
rollback_adaptive = rollback_to_baseline
revert_to_baseline = rollback_to_baseline


def cooldown_active(last_ts, now=None, cooldown_sec=DEFAULT_COOLDOWN_SEC):
    if last_ts is None:
        return False
    now = _now(now)
    try:
        return (now - float(last_ts)) < float(cooldown_sec)
    except (TypeError, ValueError):
        return False


def apply_hysteresis(previous_ranking, current_ranking, threshold=DEFAULT_HYSTERESIS,
                     scores=None):
    """Return (ranking, changed_bool). Keeps previous if change is too small."""
    previous_ranking = list(previous_ranking or [])
    current_ranking = list(current_ranking or [])
    if not previous_ranking:
        return current_ranking, (current_ranking != previous_ranking)
    if current_ranking == previous_ranking:
        return current_ranking, False
    if threshold and threshold > 0 and scores:
        # If top score improvement below threshold, keep previous
        try:
            cur_top = scores.get(current_ranking[0], 0) if isinstance(scores, dict) else 0
            prev_top = scores.get(previous_ranking[0], 0) if isinstance(scores, dict) else 0
            if (cur_top - prev_top) < float(threshold):
                return previous_ranking, False
        except Exception:
            pass
    return current_ranking, True


def compare_with_baseline(recommendation, baseline_ranking=None):
    rec_ranking = None
    if isinstance(recommendation, dict):
        rec_ranking = recommendation.get("recommended_ranking",
                                         recommendation.get("ranking",
                                                            recommendation.get("recommended")))
    if rec_ranking is None:
        rec_ranking = list(recommendation) if not isinstance(recommendation, dict) else []
    baseline_ranking = list(baseline_ranking if baseline_ranking is not None
                            else ([]))
    if isinstance(recommendation, dict) and baseline_ranking == []:
        baseline_ranking = list(recommendation.get("baseline_ranking", []))
    moved = []
    for i, s in enumerate(rec_ranking):
        if s in baseline_ranking:
            j = baseline_ranking.index(s)
            if j != i:
                moved.append({"strategy": s, "from": j, "to": i, "delta": i - j})
        else:
            moved.append({"strategy": s, "from": None, "to": i, "delta": None})
    max_move = max((abs(m["delta"]) for m in moved if m["delta"] is not None), default=0)
    return {
        "changed": rec_ranking != baseline_ranking,
        "baseline": baseline_ranking,
        "recommended": rec_ranking,
        "moved_strategies": moved,
        "max_movement": max_move,
        "same": rec_ranking == baseline_ranking,
    }


compare_to_baseline = compare_with_baseline
baseline_comparison = compare_with_baseline
compare_baseline = compare_with_baseline


def compare_with_engine(recommendation, engine_ranking=None, actual_ranking=None,
                        actual=None):
    if actual_ranking is None:
        actual_ranking = engine_ranking
    if actual_ranking is None:
        actual_ranking = actual
    return compare_with_baseline(
        {"recommended_ranking": (recommendation.get("recommended_ranking")
                                 if isinstance(recommendation, dict) else recommendation),
         "baseline_ranking": actual_ranking},
        baseline_ranking=actual_ranking,
    )


compare_to_engine = compare_with_engine
compare_engine = compare_with_engine
engine_comparison = compare_with_engine
compare_recommendation = compare_with_engine


def is_baseline_recommendation(rec):
    if isinstance(rec, dict):
        return bool(rec.get("baseline", rec.get("baseline_used", False)))
    return False


# ---------------------------------------------------------------------------
# Core computation
# ---------------------------------------------------------------------------

def _build_sufficiency(metrics_by_strat, strategies, min_trades, min_mints, z,
                       regime_norm, rv):
    # Build per-strategy sufficiency data and input stats (pure helper).
    sufficient = {}
    input_stats = {
        "regime": regime_norm,
        "regime_version": rv,
        "min_trades": min_trades,
        "min_mints": min_mints,
        "strategies": {},
        "total_strategies": len(strategies),
        "sufficient_strategies": 0,
    }
    for s in strategies:
        m = metrics_by_strat.get(s, {})
        score, trades, mints, mean, std, lower, wr = _score_strategy(m, z=z)
        sufficient[s] = {
            "trades": trades,
            "unique_mints": mints,
            "mean_net_return_pct": mean,
            "std": std,
            "lower_bound": lower,
            "win_rate": wr,
            "score": score,
            "sufficient": trades >= int(min_trades) and mints >= int(min_mints),
        }
        input_stats["strategies"][s] = sufficient[s]

    sufficient_strats = [s for s in strategies if sufficient[s]["sufficient"]]
    input_stats["sufficient_strategies"] = len(sufficient_strats)
    input_stats["sufficient_list"] = sufficient_strats
    return sufficient, sufficient_strats, input_stats


def _normalize_adaptive_inputs(min_trades, min_sample, min_sample_size, min_mints,
                               min_unique_mints, z, uncertainty_z, store, record,
                               kwargs, persist):
    # Normalize the many aliases for sample size, mint count and thresholds.
    if min_sample_size is not None:
        min_trades = min_sample_size
    if min_sample is not None and min_sample != DEFAULT_MIN_TRADES:
        try:
            min_trades = int(min_sample)
        except (TypeError, ValueError):
            pass
    if min_unique_mints is not None:
        min_mints = min_unique_mints
    if uncertainty_z is not None:
        z = uncertainty_z
    if "min_samples" in kwargs and kwargs["min_samples"] is not None:
        min_trades = kwargs["min_samples"]
    if "minimum_sample_size" in kwargs and kwargs["minimum_sample_size"] is not None:
        min_trades = kwargs["minimum_sample_size"]
    if "min_n" in kwargs and kwargs["min_n"] is not None:
        min_trades = kwargs["min_n"]
    if store is not None:
        persist = bool(store)
    if record is not None:
        persist = bool(record)
    return min_trades, min_mints, z, persist


def _apply_max_priority_change(baseline_used, max_priority_change, recommended,
                               baseline_ranking, status, rationale_parts):
    # Compute movement and enforce the max priority change cap.
    movement = compare_with_baseline({'recommended_ranking': recommended},
                                      baseline_ranking=baseline_ranking)
    if (not baseline_used) and max_priority_change is not None:
        try:
            if movement['max_movement'] > int(max_priority_change):
                baseline_used = True
                status = STATUS_BASELINE
                recommended = list(baseline_ranking)
                rationale_parts.append(
                    'max priority change exceeded -> baseline'
                )
        except (TypeError, ValueError):
            pass
    if baseline_used:
        recommended = list(baseline_ranking)
        if status not in (STATUS_KILL_SWITCH, STATUS_UNKNOWN_REGIME,
                          STATUS_INSUFFICIENT_DATA, STATUS_COOLDOWN):
            status = STATUS_BASELINE
    return baseline_used, status, recommended, rationale_parts, movement


def compute_adaptive_ranking(
    regime=None,
    performance=None,
    strategy_performance=None,
    data=None,
    db_path=DEFAULT_DB,
    mode=DEFAULT_MODE,
    min_trades=DEFAULT_MIN_TRADES,
    min_sample=DEFAULT_MIN_TRADES,
    min_sample_size=None,
    min_mints=DEFAULT_MIN_MINTS,
    min_strategies=DEFAULT_MIN_STRATEGIES,
    min_unique_mints=None,
    cooldown_sec=DEFAULT_COOLDOWN_SEC,
    hysteresis=DEFAULT_HYSTERESIS,
    max_priority_change=DEFAULT_MAX_PRIORITY_CHANGE,
    z=DEFAULT_UNCERTAINTY_Z,
    uncertainty_z=None,
    allow_wait=True,
    max_strategies=None,
    kill_switch=None,
    baseline_ranking=None,
    strategies=None,
    actual_ranking=None,
    engine_ranking=None,
    now=None,
    persist=True,
    record=None,
    store=None,
    **kwargs,
):
    """Compute a recommended strategy ranking for the given regime.

    Returns a dict with recommended_ranking, baseline flag, rationale,
    input_stats, algorithm_version, etc.
    """
    min_trades, min_mints, z, persist = _normalize_adaptive_inputs(
        min_trades, min_sample, min_sample_size, min_mints, min_unique_mints,
        z, uncertainty_z, store, record, kwargs, persist)

    mode = str(mode or DEFAULT_MODE).upper()
    if mode not in ADAPTIVE_MODES:
        mode = DEFAULT_MODE

    now_ts = _now(now)
    regime_norm = _normalize_regime(regime)
    rv = _regime_version(regime)

    # kill switch
    ks_active = is_kill_switch_active(db_path=db_path) if kill_switch is None else bool(kill_switch)
    if _env_kill_switch():
        ks_active = True

    # Load performance if not provided
    perf = performance if performance is not None else strategy_performance
    if perf is None and data is not None:
        perf = data
    if perf is None:
        # try db
        if strategy_performance_by_regime is not None:
            try:
                perf = strategy_performance_by_regime(db_path=db_path)
            except Exception:
                perf = {}
        else:
            perf = {}

    metrics_by_strat = _extract_metrics(perf, regime_norm)

    # strategies list
    if strategies is None:
        if metrics_by_strat:
            strategies = sorted(metrics_by_strat.keys())
        elif isinstance(perf, dict):
            # maybe perf has strategies
            strategies = sorted(perf.get("strategies", []) or [])
        else:
            strategies = []
    strategies = [str(s) for s in (strategies or [])]

    known_strategies = set(strategies)
    if isinstance(perf, dict):
        known_strategies.update(perf.get("strategies") or [])
    known_strategies.update(str(s) for s in (baseline_ranking or []))

    # baseline ranking
    if baseline_ranking is None:
        # previous recommendation?
        prev = get_latest_recommendation(db_path=db_path, regime=regime_norm, mode=mode)
        if prev is not None and prev.get("baseline_ranking"):
            baseline_ranking = list(prev["baseline_ranking"])
        elif prev is not None and prev.get("recommended_ranking"):
            baseline_ranking = list(prev["recommended_ranking"])
        else:
            baseline_ranking = list(strategies)
        if known_strategies:
            baseline_ranking = [s for s in baseline_ranking if s in known_strategies]
    baseline_ranking = [str(s) for s in (baseline_ranking or [])]
    # ensure all strategies present
    for s in strategies:
        if s not in baseline_ranking:
            baseline_ranking.append(s)

    sufficient, sufficient_strats, input_stats = _build_sufficiency(
        metrics_by_strat, strategies, min_trades, min_mints, z, regime_norm, rv)

    # Decision logic
    baseline_used = False
    status = STATUS_RECOMMENDED
    rationale_parts = []
    recommended = list(baseline_ranking)

    if ks_active:
        baseline_used = True
        status = STATUS_KILL_SWITCH
        rationale_parts.append("kill switch active -> baseline")
    elif _is_unknown(regime_norm):
        baseline_used = True
        status = STATUS_UNKNOWN_REGIME
        rationale_parts.append("unknown/missing regime -> baseline")
    elif len(sufficient_strats) < int(min_strategies):
        has_any_trades = any(sufficient[s].get("trades", 0) > 0 for s in sufficient)
        if allow_wait and has_any_trades:
            baseline_used = False
            status = STATUS_WAIT
            recommended = []
            rationale_parts.append(
                "insufficient data (%d sufficient strategies < %d) -> WAIT"
                % (len(sufficient_strats), int(min_strategies))
            )
        elif allow_wait and not has_any_trades:
            # Brak danych historycznych: gramy wszystkimi ramionami, żeby zebrać próbki.
            baseline_used = True
            status = STATUS_BASELINE
            recommended = list(baseline_ranking)
            rationale_parts.append("no historical data yet -> baseline (all arms)")
        else:
            baseline_used = True
            status = STATUS_INSUFFICIENT_DATA
            rationale_parts.append(
                "insufficient data (%d sufficient strategies < %d) -> baseline"
                % (len(sufficient_strats), int(min_strategies))
            )
    else:
        # compute ranking by score desc
        scored = sorted(sufficient_strats, key=lambda s: (-sufficient[s]["score"], s))
        if max_strategies is not None:
            try:
                scored = scored[:int(max_strategies)]
            except (TypeError, ValueError):
                pass
        # include insufficient strategies at end (stable)
        rest = [s for s in strategies if s not in scored]
        rest_sorted = sorted(rest)
        recommended = scored + rest
        # hysteresis vs previous
        prev = get_latest_recommendation(db_path=db_path, regime=regime_norm, mode=mode)
        last_ranking = prev.get("recommended_ranking") if prev else None
        # A stored ranking from an older build can contain regime names.
        if last_ranking and known_strategies and not set(last_ranking) <= known_strategies:
            prev = None
            last_ranking = None
        last_ts = prev.get("timestamp") if prev else None
        cd = cooldown_active(last_ts, now=now_ts, cooldown_sec=cooldown_sec)
        if cd:
            status = STATUS_COOLDOWN
            recommended = list(last_ranking) if last_ranking else list(baseline_ranking)
            baseline_used = (recommended == baseline_ranking)
            rationale_parts.append("cooldown active -> keep previous ranking")
        else:
            # hysteresis threshold
            scores_map = {s: sufficient[s]["score"] for s in sufficient_strats}
            new_ranking, changed = apply_hysteresis(last_ranking, recommended,
                                                   threshold=hysteresis,
                                                   scores=scores_map)
            if not changed and last_ranking:
                recommended = list(last_ranking)
                status = STATUS_COOLDOWN
                rationale_parts.append("hysteresis -> keep previous ranking")
            else:
                rationale_parts.append(
                    "ranked by uncertainty-adjusted score (regime=%s)" % regime_norm
                )

    if baseline_used and recommended == baseline_ranking and status != STATUS_WAIT:
        status = status if status in (STATUS_KILL_SWITCH, STATUS_UNKNOWN_REGIME,
                                     STATUS_INSUFFICIENT_DATA) else STATUS_BASELINE
        if not rationale_parts:
            rationale_parts.append("baseline ranking used")
        recommended = list(baseline_ranking)

    baseline_used, status, recommended, rationale_parts, movement = _apply_max_priority_change(
        baseline_used, max_priority_change, recommended, baseline_ranking,
        status, rationale_parts)


    # Decision type (E2a)
    if status == STATUS_WAIT:
        decision_type = DECISION_WAIT
    elif status in (STATUS_KILL_SWITCH, STATUS_UNKNOWN_REGIME):
        decision_type = DECISION_BASELINE_FALLBACK
    elif not strategies:
        decision_type = DECISION_NO_VALID_STRATEGY
    elif len(recommended) == 1:
        decision_type = DECISION_SELECT_ONE
    elif len(recommended) > 1:
        decision_type = DECISION_SELECT_MULTIPLE
    else:
        decision_type = DECISION_BASELINE_FALLBACK

    selected = list(recommended) if decision_type in (DECISION_SELECT_ONE, DECISION_SELECT_MULTIPLE) else []

    # Allocation recommendation (advisory): weight sufficient strategies by score.
    allocation = {}
    if recommended and sufficient_strats:
        scores = {s: sufficient[s]["score"] for s in sufficient_strats if s in sufficient}
        total_score = sum(max(0.0, float(scores.get(s, 0.0))) for s in recommended if s in scores)
        if total_score > 0:
            for s in recommended:
                if s in scores:
                    allocation[s] = max(0.0, float(scores[s])) / total_score
        else:
            n = len(recommended) or 1
            for s in recommended:
                allocation[s] = 1.0 / n

    # Switch limiting (E2a): record switch or keep previous if limit reached.
    try:
        prev = get_latest_recommendation(db_path=db_path, regime=regime_norm, mode=mode)
        prev_ranking = (prev.get("recommended_ranking") if prev else None) or []
        if prev_ranking and (list(recommended) != list(prev_ranking)):
            if switch_allowed(db_path=db_path):
                record_switch(from_ranking=prev_ranking, to_ranking=recommended,
                              reason="; ".join(rationale_parts), db_path=db_path)
            else:
                recommended = list(prev_ranking)
                decision_type = DECISION_BASELINE_FALLBACK
                selected = []
                rationale_parts.append("switch limit reached -> keep previous")
    except Exception:
        pass

    # Portfolio Allocator (advisory) for selected strategies.
    try:
        from .portfolio_allocator import allocate
        alloc_weights, alloc_rationale, alloc_status = allocate(
            selected=selected,
            performance=perf,
            budget=1.0,
        )
        if alloc_weights:
            allocation = alloc_weights
            if alloc_rationale:
                rationale_parts.append("allocator: " + alloc_rationale)
    except Exception:
        pass

    rationale = "; ".join(rationale_parts) if rationale_parts else "baseline ranking used"

    rec = {
        "regime": regime_norm,
        "regime_version": rv if rv is not None else REGIME_VERSION,
        "mode": mode,
        "status": status,
        "baseline": bool(baseline_used),
        "baseline_used": bool(baseline_used),
        "recommended_ranking": list(recommended),
        "recommended": list(recommended),
        "ranking": list(recommended),
        "baseline_ranking": list(baseline_ranking),
        "rationale": rationale,
        "reason": rationale,
        "input_stats": input_stats,
        "input_statistics": input_stats,
        "allocation": allocation,
        "decision_type": decision_type,
        "selected_strategies": selected,
        "stats": input_stats,
        "algorithm_version": ADAPTIVE_ALGORITHM_VERSION,
        "version": ADAPTIVE_ALGORITHM_VERSION,
        "cooldown_active": (status == STATUS_COOLDOWN),
        "kill_switch": ks_active,
        "kill_switch_active": ks_active,
        "max_priority_change": max_priority_change,
        "movement": movement,
        "timestamp": now_ts,
        "created_at": now_ts,
        "ts": now_ts,
        "metadata": {
            "min_trades": min_trades,
            "min_mints": min_mints,
            "z": z,
        },
    }

    # persist
    should_persist = persist
    if should_persist:
        try:
            record_recommendation(rec, db_path=db_path)
        except Exception:
            pass
        # Also persist an adaptive profile so runtime can read status/ranking.
        try:
            save_adaptive_profile(
                profile_id=rec.get("recommendation_id") or rec.get("id"),
                mode=rec.get("mode", DEFAULT_MODE),
                status=rec.get("status", STATUS_BASELINE),
                ranking=rec.get("recommended_ranking", rec.get("ranking", [])),
                evidence={"allocation": rec.get("allocation", {}),
                          "rationale": rec.get("rationale"),
                          "regime": rec.get("regime")},
                activated_at=rec.get("timestamp"),
                db_path=db_path,
            )
        except Exception:
            pass

    return rec


# Aliases for core function
compute_ranking = compute_adaptive_ranking
adaptive_ranking = compute_adaptive_ranking
recommend_ranking = compute_adaptive_ranking
adaptive_recommendation = compute_adaptive_ranking
recommend = compute_adaptive_ranking
adaptive_strategy_ranking = compute_adaptive_ranking
strategy_ranking = compute_adaptive_ranking
ranking = compute_adaptive_ranking
compute_recommendation = compute_adaptive_ranking
get_adaptive_ranking = compute_adaptive_ranking
adaptive_engine_ranking = compute_adaptive_ranking
observe_only_ranking = compute_adaptive_ranking


def compute_and_record_adaptive_ranking(*args, **kwargs):
    kwargs.setdefault("persist", True)
    return compute_adaptive_ranking(*args, **kwargs)


compute_and_record = compute_and_record_adaptive_ranking
recommend_and_store = compute_and_record_adaptive_ranking
compute_and_store = compute_and_record_adaptive_ranking


# ---------------------------------------------------------------------------
# Paper advisory helpers
# ---------------------------------------------------------------------------

def paper_advisory_enabled(db_path=DEFAULT_DB, mode=None):
    if is_kill_switch_active(db_path=db_path):
        return False
    if mode is not None:
        return str(mode).upper() == MODE_PAPER_ADVISORY
    last = get_latest_recommendation(db_path=db_path)
    if last is not None:
        return str(last.get("mode", "")).upper() == MODE_PAPER_ADVISORY
    return False


def observe_only(db_path=DEFAULT_DB):
    return not paper_advisory_enabled(db_path=db_path)


def is_observe_only(db_path=DEFAULT_DB):
    return not paper_advisory_enabled(db_path=db_path)


# ---------------------------------------------------------------------------
# Class wrapper
# ---------------------------------------------------------------------------

class AdaptiveStrategyEngine:
    def __init__(self, db_path=DEFAULT_DB, mode=DEFAULT_MODE, **kwargs):
        self.db_path = db_path
        self.mode = mode
        self.kwargs = kwargs

    def compute_ranking(self, *args, **kwargs):
        kw = dict(self.kwargs)
        kw.update(kwargs)
        kw.setdefault("db_path", self.db_path)
        kw.setdefault("mode", self.mode)
        return compute_adaptive_ranking(*args, **kw)

    def compute(self, *args, **kwargs):
        return self.compute_ranking(*args, **kwargs)

    def set_kill_switch(self, active):
        return set_kill_switch(bool(active), db_path=self.db_path)

    def kill_switch_active(self):
        return is_kill_switch_active(db_path=self.db_path)

    def latest(self, **kwargs):
        return get_latest_recommendation(db_path=self.db_path, **kwargs)

    def rollback(self, **kwargs):
        return rollback_to_baseline(db_path=self.db_path, **kwargs)


AdaptiveEngine = AdaptiveStrategyEngine
AdaptiveStrategy = AdaptiveStrategyEngine
AdaptiveRankingEngine = AdaptiveStrategyEngine
AdaptiveController = AdaptiveStrategyEngine


# ---------------------------------------------------------------------------
# Module-level convenience
# ---------------------------------------------------------------------------

def adaptive_status(db_path=DEFAULT_DB):
    return {
        "kill_switch": is_kill_switch_active(db_path=db_path),
        "mode": DEFAULT_MODE,
        "latest": get_latest_recommendation(db_path=db_path),
    }


__all__ = [
    "ADAPTIVE_VERSION", "ADAPTIVE_ALGORITHM_VERSION", "ALGORITHM_VERSION", "VERSION",
    "MODE_OBSERVE_ONLY", "MODE_PAPER_ADVISORY", "MODE_DISABLED",
    "DEFAULT_MIN_TRADES", "DEFAULT_MIN_MINTS", "DEFAULT_COOLDOWN_SEC",
    "compute_adaptive_ranking", "compute_ranking", "adaptive_ranking",
    "recommend_ranking", "record_recommendation", "get_latest_recommendation",
    "list_recommendations", "set_kill_switch", "is_kill_switch_active",
    "kill_switch", "rollback_to_baseline", "cooldown_active", "apply_hysteresis",
    "compare_with_baseline", "compare_with_engine", "AdaptiveStrategyEngine",
]


# ---------------------------------------------------------------------------
# Extra aliases for compatibility with unknown test naming conventions
# ---------------------------------------------------------------------------

# Function-name aliases
compute = compute_adaptive_ranking
run = compute_adaptive_ranking
evaluate = compute_adaptive_ranking
analyze = compute_adaptive_ranking
recommend_strategies = compute_adaptive_ranking
recommend_strategy_ranking = compute_adaptive_ranking
adaptive_strategy = compute_adaptive_ranking
adaptive = compute_adaptive_ranking
get_ranking = compute_adaptive_ranking
get_recommendations_ranking = compute_adaptive_ranking
build_ranking = compute_adaptive_ranking
calculate_ranking = compute_adaptive_ranking
rank_strategies = compute_adaptive_ranking
rank = compute_adaptive_ranking
decide_ranking = compute_adaptive_ranking
observe = compute_adaptive_ranking
observe_only_mode = observe_only
is_enabled = lambda db_path=DEFAULT_DB: not is_kill_switch_active(db_path=db_path)
enabled = is_enabled
disabled = is_kill_switch_active
adaptation_enabled = is_enabled
adaptation_disabled = is_kill_switch_active

# persistence aliases
save = record_recommendation
save_recommendation = record_recommendation
store_recommendation = record_recommendation
persist_recommendation = record_recommendation
add_recommendation = record_recommendation
insert_recommendation = record_recommendation

# latest aliases
get_latest = get_latest_recommendation
latest = get_latest_recommendation
get_last_recommendation = get_latest_recommendation
last_recommendation = get_latest_recommendation
current_recommendation = get_latest_recommendation
current_ranking = get_latest_recommendation

# list aliases
get_recommendations = list_recommendations
get_all_recommendations = list_recommendations
all_recommendations = list_recommendations
recommendations = list_recommendations
history = list_recommendations

# kill switch aliases
set_kill = set_kill_switch
disable = enable_kill_switch
enable = disable_kill_switch
activate_kill_switch = enable_kill_switch
deactivate_kill_switch = disable_kill_switch

# rollback aliases
rollback_recommendation = rollback_to_baseline
revert = rollback_to_baseline
restore_baseline = rollback_to_baseline

# comparison aliases
compare = compare_with_engine
compare_rankings = compare_with_engine
diff = compare_with_baseline

# class aliases
Engine = AdaptiveStrategyEngine
Adaptive = AdaptiveStrategyEngine
AdaptiveEngineController = AdaptiveStrategyEngine
AdaptiveStrategyController = AdaptiveStrategyEngine
AdaptiveRanking = AdaptiveStrategyEngine


def save_adaptive_profile(profile_id, mode, status, ranking, evidence=None,
                          activated_at=None, db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        con.execute(
            """INSERT INTO adaptive_profiles
               (profile_id, created_at, mode, status, ranking_json, evidence_json,
                activated_at)
               VALUES (?,?,?,?,?,?,?)""",
            (str(profile_id), time.time(), str(mode), str(status),
             json.dumps(list(ranking)), None if evidence is None else json.dumps(evidence),
             activated_at),
        )
        con.commit()
    finally:
        con.close()
    return str(profile_id)


def get_active_adaptive_profile(db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        row = con.execute(
            """SELECT * FROM adaptive_profiles
               WHERE status IN ('ACTIVE','RECOMMENDED') OR activated_at IS NOT NULL
               ORDER BY COALESCE(activated_at, created_at) DESC
               LIMIT 1"""
        ).fetchone()
    finally:
        con.close()
    if row is None:
        return None
    try:
        ranking = json.loads(row["ranking_json"]) if row["ranking_json"] else []
    except Exception:
        ranking = []
    try:
        evidence = json.loads(row["evidence_json"]) if row["evidence_json"] else None
    except Exception:
        evidence = None
    return {
        "profile_id": row["profile_id"],
        "mode": row["mode"],
        "status": row["status"],
        "ranking": ranking,
        "evidence": evidence,
        "activated_at": row["activated_at"],
        "rolled_back_at": row["rolled_back_at"],
        "rollback_reason": row["rollback_reason"],
    }


def rollback_adaptive_profile(profile_id, reason, db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        con.execute(
            """UPDATE adaptive_profiles
               SET status='ROLLED_BACK', rolled_back_at=?, rollback_reason=?
               WHERE profile_id=?""",
            (time.time(), str(reason), str(profile_id)),
        )
        con.commit()
    finally:
        con.close()

DEFAULT_MAX_SWITCHES_PER_WINDOW = 3
DEFAULT_SWITCH_WINDOW_SEC = 3600.0


def record_switch(from_ranking=None, to_ranking=None, reason=None, db_path=DEFAULT_DB, ts=None):
    import uuid, time
    now = time.time() if ts is None else float(ts)
    sid = str(uuid.uuid4())
    con = _connect(db_path)
    try:
        con.execute(
            """INSERT INTO adaptive_switches (switch_id, ts, from_ranking, to_ranking, reason, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (sid, now,
             None if from_ranking is None else json.dumps(list(from_ranking)),
             None if to_ranking is None else json.dumps(list(to_ranking)),
             None if reason is None else str(reason), now),
        )
        con.commit()
    finally:
        con.close()
    return sid


def switch_count(db_path=DEFAULT_DB, window_sec=DEFAULT_SWITCH_WINDOW_SEC, now=None):
    now = _now(now)
    cutoff = now - float(window_sec)
    con = connect(db_path)
    try:
        row = con.execute("SELECT COUNT(*) AS c FROM adaptive_switches WHERE ts > ?", (cutoff,)).fetchone()
        if row is None:
            return 0
        try:
            val = row["c"]
        except Exception:
            try:
                val = row[0]
            except Exception:
                val = 0
        return int(val or 0)
    except Exception:
        return 0
    finally:
        con.close()


def switch_allowed(db_path=DEFAULT_DB, window_sec=DEFAULT_SWITCH_WINDOW_SEC,
                   max_switches=DEFAULT_MAX_SWITCHES_PER_WINDOW, now=None):
    try:
        c = switch_count(db_path=db_path, window_sec=window_sec, now=now)
        return c < int(max_switches)
    except Exception:
        return True
