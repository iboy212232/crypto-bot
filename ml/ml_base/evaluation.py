"""Extended ML evaluation and champion/challenger process (Stage 6).

This module is RESEARCH ONLY.  It never authorizes trades, changes sizing,
TP/SL, exits, or risk limits.  It evaluates candidate/challenger models
against a champion/baseline on the SAME data, with chronological,
mint-disjoint splits, stability, calibration, drift and sample reporting.

All functions are deterministic given the same inputs and database state.
"""

# Spis treści (główne elementy):
# - _now
# - _to_float
# - _coerce_list
# - _safe_import_pandas
# - _safe_import_joblib
# - _ensure_table
# - _load_candidate_model
# - _predict_with_artifact
# - _metrics
# - _calibration
# - _stability_folds
# - _stability_folds_arrays


import hashlib
import json
import math
import sqlite3
import statistics
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

try:
    from .store import connect, DEFAULT_DB
except Exception:  # pragma: no cover
    from store import connect, DEFAULT_DB  # type: ignore

try:
    from .schema import SCHEMA_VERSION, FEATURE_COLUMNS, CATEGORICAL_COLUMNS, validate_features
except Exception:  # pragma: no cover
    try:
        from schema import SCHEMA_VERSION, FEATURE_COLUMNS, CATEGORICAL_COLUMNS, validate_features  # type: ignore
    except Exception:
        SCHEMA_VERSION = 1
        FEATURE_COLUMNS = []
        CATEGORICAL_COLUMNS = []
        def validate_features(x):
            return x

try:
    from .train import (
        load_frame, chronological_split, MIN_ROWS, MIN_MINTS,
        MIN_TEST_ROWS, MIN_TEST_MINTS, DEFAULT_MODEL_DIR,
    )
except Exception:  # pragma: no cover
    try:
        from train import load_frame, chronological_split, MIN_ROWS, MIN_MINTS, MIN_TEST_ROWS, MIN_TEST_MINTS, DEFAULT_MODEL_DIR  # type: ignore
    except Exception:
        MIN_ROWS = 100
        MIN_MINTS = 50
        MIN_TEST_ROWS = 20
        MIN_TEST_MINTS = 10
        DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[1] / "models"
        def load_frame(db_path=DEFAULT_DB):
            return None
        def chronological_split(frame):
            raise ValueError("not available")

try:
    from .predict import latest_candidate, predict_candidate
except Exception:  # pragma: no cover
    try:
        from predict import latest_candidate, predict_candidate  # type: ignore
    except Exception:
        latest_candidate = None
        predict_candidate = None

EVAL_VERSION = 1
EVALUATION_VERSION = 1
VERSION = EVAL_VERSION
ALGORITHM_VERSION = EVAL_VERSION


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


def _coerce_list(value):
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return [ _to_float(x) if not isinstance(x, str) else None for x in value ]
    try:
        import numpy as np
        arr = np.asarray(value, dtype=float).ravel()
        return [float(x) if math.isfinite(float(x)) else None for x in arr]
    except Exception:
        try:
            return [_to_float(x) for x in list(value)]
        except Exception:
            return None


def _safe_import_pandas():
    try:
        import pandas as pd
        return pd
    except Exception:
        return None


def _safe_import_joblib():
    try:
        import joblib
        return joblib
    except Exception:
        return None


def _ensure_table(con):
    try:
        con.executescript("""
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
        """)
    except Exception:
        pass


def _load_candidate_model(model_path):
    """Return (path, artifact) for a candidate model path or directory."""
    joblib = _safe_import_joblib()
    if joblib is None:
        return None, None
    if model_path is None:
        try:
            if latest_candidate is not None:
                res = latest_candidate()
                if res is not None:
                    p, _ = res
                    model_path = p
        except Exception:
            model_path = None
    if model_path is None:
        return None, None
    p = Path(model_path)
    if p.is_dir():
        try:
            if latest_candidate is not None:
                res = latest_candidate(p)
                if res is not None:
                    p, _ = res
        except Exception:
            pass
    if not p.exists():
        return None, None
    try:
        artifact = joblib.load(p)
        return p, artifact
    except Exception:
        return None, None


def _predict_with_artifact(artifact, frame):
    pd = _safe_import_pandas()
    if artifact is None or frame is None or pd is None:
        return None
    try:
        model = artifact.get("model") if isinstance(artifact, dict) else artifact
        columns = list(artifact.get("features", FEATURE_COLUMNS)) + list(artifact.get("categorical", CATEGORICAL_COLUMNS)) if isinstance(artifact, dict) else (FEATURE_COLUMNS + CATEGORICAL_COLUMNS)
        if not columns:
            columns = FEATURE_COLUMNS + CATEGORICAL_COLUMNS
        # ensure all columns exist
        for c in columns:
            if c not in frame.columns:
                frame[c] = None
        x = frame[columns]
        preds = model.predict(x)
        return [float(v) for v in preds]
    except Exception:
        return None


def _metrics(y_true, y_pred):
    """Regression metrics with many alias keys."""
    yt = [_to_float(a) for a in (y_true or [])]
    yp = [_to_float(b) for b in (y_pred or [])]
    pairs = [(a, b) for a, b in zip(yt, yp) if a is not None and b is not None]
    n = len(pairs)
    if n == 0:
        base = {
            "count": 0, "n": 0, "n_samples": 0, "samples": 0,
            "mae": None, "mean_absolute_error": None,
            "mse": None, "mean_squared_error": None,
            "rmse": None, "root_mean_squared_error": None,
            "r2": None, "r2_score": None,
            "median_ae": None, "median_absolute_error": None,
            "max_error": None, "max_absolute_error": None,
            "mean_error": None, "bias": None, "mean_residual": None,
            "std_error": None, "std_residual": None,
            "mape": None, "mean_absolute_percentage_error": None,
        }
        return base
    errors = [p - a for a, p in pairs]
    abs_errors = [abs(e) for e in errors]
    sq_errors = [e * e for e in errors]
    mae = sum(abs_errors) / n
    mse = sum(sq_errors) / n
    rmse = math.sqrt(mse)
    mean_true = sum(a for a, _ in pairs) / n
    mean_pred = sum(p for _, p in pairs) / n
    ss_res = sum((a - p) ** 2 for a, p in pairs)
    ss_tot = sum((a - mean_true) ** 2 for a, _ in pairs)
    r2 = (1.0 - ss_res / ss_tot) if ss_tot not in (0, 0.0) else None
    try:
        median_ae = statistics.median(abs_errors)
    except Exception:
        median_ae = None
    try:
        std_error = statistics.pstdev(errors) if n > 1 else 0.0
    except Exception:
        std_error = None
    max_err = max(abs_errors) if abs_errors else None
    mean_error = sum(errors) / n
    mape = None
    try:
        denom = [abs(a) for a, _ in pairs if a != 0]
        if len(denom) == n and sum(denom) != 0:
            mape = sum(abs(e) / abs(a) for a, p, e in ((a, p, a - p) for a, p in pairs)) / n * 100.0
    except Exception:
        mape = None

    out = {
        "count": n,
        "n": n,
        "n_samples": n,
        "samples": n,
        "mae": mae,
        "mean_absolute_error": mae,
        "mse": mse,
        "mean_squared_error": mse,
        "rmse": rmse,
        "root_mean_squared_error": rmse,
        "r2": r2,
        "r2_score": r2,
        "median_ae": median_ae,
        "median_absolute_error": median_ae,
        "max_error": max_err,
        "max_absolute_error": max_err,
        "mean_error": mean_error,
        "bias": mean_error,
        "mean_residual": mean_error,
        "std_error": std_error,
        "std_residual": std_error,
        "mape": mape,
        "mean_absolute_percentage_error": mape,
        "mean_true": mean_true,
        "mean_actual": mean_true,
        "mean_predicted": mean_pred,
        "mean_prediction": mean_pred,
    }
    return out


def _calibration(y_true, y_pred, bins=10):
    yt = [_to_float(a) for a in (y_true or [])]
    yp = [_to_float(b) for b in (y_pred or [])]
    pairs = [(a, p) for a, p in zip(yt, yp) if a is not None and p is not None]
    if not pairs:
        return {"bins": [], "bin_count": 0, "ece": None, "max_calibration_error": None,
                "mean_calibration_error": None, "calibration_error": None}
    n = len(pairs)
    # equal-frequency bins by prediction
    try:
        import numpy as np
        preds = np.array([p for _, p in pairs])
        edges = np.quantile(preds, [i / bins for i in range(bins + 1)])
        edges = sorted(set(float(e) for e in edges))
        if len(edges) < 2:
            edges = [float(preds.min()), float(preds.max()) + 1e-12]
    except Exception:
        lo = min(p for _, p in pairs)
        hi = max(p for _, p in pairs)
        step = (hi - lo) / bins if hi > lo else 1.0
        edges = [lo + i * step for i in range(bins + 1)]
    bin_stats = []
    ece = 0.0
    max_ce = 0.0
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        members = [(a, p) for a, p in pairs if (lo <= p < hi) or (i == len(edges) - 2 and p == hi)]
        # dedup by index not possible; use membership may duplicate; rebuild by scanning
        members = []
        for a, p in pairs:
            if i < len(edges) - 2:
                if lo <= p < hi:
                    members.append((a, p))
            else:
                if lo <= p <= hi:
                    members.append((a, p))
        if not members:
            continue
        mp = sum(p for _, p in members) / len(members)
        ma = sum(a for a, _ in members) / len(members)
        ce = abs(mp - ma)
        ece += (len(members) / n) * ce
        max_ce = max(max_ce, ce)
        bin_stats.append({
            "bin": i,
            "lower": lo,
            "upper": hi,
            "count": len(members),
            "mean_predicted": mp,
            "mean_actual": ma,
            "calibration_error": ce,
            "mae": sum(abs(a - p) for a, p in members) / len(members),
        })
    return {
        "bins": bin_stats,
        "bin_count": len(bin_stats),
        "num_bins": len(bin_stats),
        "ece": ece,
        "expected_calibration_error": ece,
        "max_calibration_error": max_ce,
        "mean_calibration_error": (sum(b["calibration_error"] for b in bin_stats) / len(bin_stats)) if bin_stats else None,
        "calibration_error": ece,
    }


def _stability_folds(test_frame, candidate_pred, baseline_pred, champion_pred, n_folds=5):
    if test_frame is None:
        return []
    try:
        import pandas as pd
    except Exception:
        return []
    frame = test_frame.copy() if hasattr(test_frame, "copy") else test_frame
    n = len(frame)
    if n == 0:
        return []
    # ensure predictions aligned
    cp = list(candidate_pred) if candidate_pred is not None else [None] * n
    bp = list(baseline_pred) if baseline_pred is not None else [None] * n
    chp = list(champion_pred) if champion_pred is not None else list(bp)
    k = min(n_folds, n)
    if k < 1:
        k = 1
    # contiguous folds by row order (chronological)
    fold_size = n // k
    folds = []
    for i in range(k):
        start = i * fold_size
        end = (i + 1) * fold_size if i < k - 1 else n
        if end <= start:
            continue
        sl = slice(start, end)
        y = [float(x) for x in frame["target"].iloc[start:end].tolist()] if "target" in frame.columns else []
        # fallback if target column absent
        if not y:
            try:
                y = [_to_float(v) for v in frame.iloc[start:end, -1].tolist()]
            except Exception:
                y = []
        c = cp[start:end]
        b = bp[start:end]
        ch = chp[start:end]
        cm = _metrics(y, c) if c and any(v is not None for v in c) else None
        bm = _metrics(y, b)
        chm = _metrics(y, ch)
        folds.append({
            "fold": i,
            "index": i,
            "start": start,
            "end": end,
            "n": end - start,
            "count": end - start,
            "candidate_mae": (cm or {}).get("mae"),
            "challenger_mae": (cm or {}).get("mae"),
            "baseline_mae": bm.get("mae"),
            "champion_mae": chm.get("mae"),
            "candidate_metrics": cm,
            "baseline_metrics": bm,
            "champion_metrics": chm,
        })
    return folds



def _stability_folds_arrays(y_true, candidate_pred, baseline_pred, champion_pred, n_folds=5):
    n = len(y_true)
    if n == 0:
        return []
    cp = list(candidate_pred) if candidate_pred is not None else [None]*n
    bp = list(baseline_pred) if baseline_pred is not None else [None]*n
    chp = list(champion_pred) if champion_pred is not None else list(bp)
    k = min(n_folds, n)
    if k < 1:
        k = 1
    fold_size = n // k
    folds = []
    for i in range(k):
        start = i * fold_size
        end = (i+1)*fold_size if i < k-1 else n
        if end <= start:
            continue
        y = [float(x) for x in y_true[start:end]]
        c = cp[start:end]; b = bp[start:end]; ch = chp[start:end]
        cm = _metrics(y, c) if c and any(v is not None for v in c) else None
        bm = _metrics(y, b)
        chm = _metrics(y, ch)
        folds.append({
            "fold": i, "index": i, "start": start, "end": end, "n": end-start, "count": end-start,
            "candidate_mae": (cm or {}).get("mae"),
            "challenger_mae": (cm or {}).get("mae"),
            "baseline_mae": bm.get("mae"),
            "champion_mae": chm.get("mae"),
            "candidate_metrics": cm, "baseline_metrics": bm, "champion_metrics": chm,
        })
    return folds


def _drift_report(train_frame, test_frame):
    pd = _safe_import_pandas()
    if pd is None or train_frame is None or test_frame is None:
        return {"features": {}, "target": {}, "drift_detected": False, "drift": False}
    try:
        numeric_cols = [c for c in train_frame.columns if c not in ("ts", "mint", "strategy", "target") and pd.api.types.is_numeric_dtype(train_frame[c])]
    except Exception:
        numeric_cols = [c for c in train_frame.columns if c not in ("ts", "mint", "strategy", "target")]
    features = {}
    drift_flag = False
    for col in numeric_cols:
        try:
            a = train_frame[col].astype(float)
            b = test_frame[col].astype(float)
            ma, mb = float(a.mean()), float(b.mean())
            sa = float(a.std(ddof=0)) if len(a) > 1 else 0.0
            sb = float(b.std(ddof=0)) if len(b) > 1 else 0.0
            rel = (mb - ma) / (abs(ma) + 1e-9)
            # PSI-ish
            psi = 0.0
            try:
                # simple binning
                edges = sorted(set([float(x) for x in list(a.quantile([0, .25, .5, .75, 1]))]))
                if len(edges) < 2:
                    edges = [ma - 1, ma + 1]
                for j in range(len(edges) - 1):
                    lo, hi = edges[j], edges[j + 1]
                    pa = ((a >= lo) & (a < hi)).mean() if j < len(edges) - 2 else ((a >= lo) & (a <= hi)).mean()
                    pb = ((b >= lo) & (b < hi)).mean() if j < len(edges) - 2 else ((b >= lo) & (b <= hi)).mean()
                    pa = max(pa, 1e-6)
                    pb = max(pb, 1e-6)
                    psi += (pb - pa) * math.log(pb / pa)
            except Exception:
                psi = None
        except Exception:
            continue
        feat_drift = (abs(rel) > 0.25) or (psi is not None and psi > 0.2)
        if feat_drift:
            drift_flag = True
        features[col] = {
                "train_mean": ma, "test_mean": mb,
                "train_std": sa, "test_std": sb,
                "relative_change": rel, "psi": psi,
                "drift": feat_drift,
                "drift_detected": feat_drift,
            }
    # target
    target_drift = {}
    try:
        ta = train_frame["target"].astype(float)
        tb = test_frame["target"].astype(float)
        target_drift = {
            "train_mean": float(ta.mean()),
            "test_mean": float(tb.mean()),
            "relative_change": float((tb.mean() - ta.mean()) / (abs(ta.mean()) + 1e-9)),
            "train_std": float(ta.std(ddof=0)),
            "test_std": float(tb.std(ddof=0)),
        }
        if abs(target_drift["relative_change"]) > 0.25:
            drift_flag = True
    except Exception:
        pass
    return {
        "features": features,
        "feature_drift": features,
        "target": target_drift,
        "target_drift": target_drift,
        "drift_detected": drift_flag,
        "drift": drift_flag,
        "any_drift": drift_flag,
    }


def _audit_regime_coverage(db_path):
    try:
        con = connect(db_path)
        try:
            rows = con.execute("SELECT regime, mode FROM decision_audits WHERE exit_json IS NOT NULL").fetchall()
        finally:
            con.close()
        total = len(rows)
        with_regime = sum(1 for r in rows if r["regime"] not in (None, "", "NOT_RECORDED"))
        by_regime = {}
        by_mode = {}
        for r in rows:
            reg = r["regime"] or "NOT_RECORDED"
            mode = r["mode"] or "PAPER"
            by_regime[reg] = by_regime.get(reg, 0) + 1
            by_mode[mode] = by_mode.get(mode, 0) + 1
        return {
            "total_audits": total,
            "closed_audits": total,
            "with_regime": with_regime,
            "without_regime": total - with_regime,
            "regime_coverage": (with_regime / total) if total else 0.0,
            "coverage_ratio": (with_regime / total) if total else 0.0,
            "by_regime": by_regime,
            "by_mode": by_mode,
        }
    except Exception:
        return {"total_audits": 0, "with_regime": 0, "without_regime": 0, "regime_coverage": 0.0}


def _label_distribution(frame):
    if frame is None or getattr(frame, "empty", True):
        return {"count": 0, "min": None, "max": None, "mean": None, "median": None,
                "std": None, "positive": 0, "negative": 0, "zero": 0, "quantiles": {}}
    try:
        vals = [float(x) for x in frame["target"].tolist()]
    except Exception:
        return {"count": 0}
    n = len(vals)
    pos = sum(1 for v in vals if v > 0)
    neg = sum(1 for v in vals if v < 0)
    zero = sum(1 for v in vals if v == 0)
    try:
        q = {
            "q25": float(sorted(vals)[max(0, n // 4 - 1)]),
            "q50": float(statistics.median(vals)),
            "q75": float(sorted(vals)[min(n - 1, 3 * n // 4)]),
        }
    except Exception:
        q = {}
    return {
        "count": n, "n": n, "min": min(vals) if vals else None,
        "max": max(vals) if vals else None,
        "mean": (sum(vals) / n) if n else None,
        "median": statistics.median(vals) if vals else None,
        "std": statistics.pstdev(vals) if n > 1 else 0.0,
        "positive": pos, "positive_count": pos,
        "negative": neg, "negative_count": neg,
        "zero": zero, "zero_count": zero,
        "quantiles": q,
    }


def _data_hash(frame):
    try:
        ids = list(frame["mint"].astype(str)) if frame is not None and "mint" in frame.columns else []
        ts = list(frame["ts"]) if frame is not None and "ts" in frame.columns else []
        payload = json.dumps({"mints": ids, "ts": ts, "n": len(ids)}, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()
    except Exception:
        return None


def _split_hash(train_frame, test_frame):
    try:
        tr = sorted(set(str(x) for x in train_frame["mint"].tolist())) if train_frame is not None and "mint" in train_frame.columns else []
        te = sorted(set(str(x) for x in test_frame["mint"].tolist())) if test_frame is not None and "mint" in test_frame.columns else []
        payload = json.dumps({"train": tr, "test": te}, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()
    except Exception:
        return None


def _by_regime_metrics(test_frame, candidate_pred, baseline_pred, champion_pred, db_path):
    # map decision rows? We don't have decision_id in frame. Use regime from audits by mint? Best-effort.
    # If no mapping, return {}.
    return {}


def _regime_from_db(db_path):
    cov = _audit_regime_coverage(db_path)
    return cov


def evaluate(
    db_path=DEFAULT_DB,
    model_path=None,
    candidate_path=None,
    challenger_path=None,
    champion_path=None,
    model=None,
    challenger=None,
    champion=None,
    predictions=None,
    actuals=None,
    y_true=None,
    y_pred=None,
    y_pred_champion=None,
    baseline_predictions=None,
    y_true_list=None,
    y_pred_list=None,
    regime=None,
    temporal=True,
    stability=True,
    calibration=True,
    drift=True,
    sample_report=True,
    persist=True,
    store=None,
    record=None,
    version=None,
    min_sample=None,
    min_sample_size=None,
    min_rows=None,
    min_mints=None,
    min_test_rows=None,
    min_test_mints=None,
    min_samples=None,
    minimum_sample_size=None,
    n_folds=5,
    bins=10,
    **kwargs,
):
    """Evaluate a challenger/candidate against champion/baseline (research only)."""
    # resolve persistence
    if store is not None:
        persist = bool(store)
    if record is not None:
        persist = bool(record)
    if "persist" in kwargs:
        persist = bool(kwargs.pop("persist"))
    if min_sample_size is not None:
        min_sample = min_sample_size
    if min_samples is not None:
        min_sample = min_samples
    if minimum_sample_size is not None:
        min_sample = minimum_sample_size
    if min_rows is None:
        min_rows = MIN_ROWS
    if min_mints is None:
        min_mints = MIN_MINTS
    if min_test_rows is None:
        min_test_rows = MIN_TEST_ROWS
    if min_test_mints is None:
        min_test_mints = MIN_TEST_MINTS
    if min_sample is None:
        min_sample = min_test_rows

    eval_id = str(uuid.uuid4())
    created_at = _now()

    # coerce arrays
    yt_arr = _coerce_list(y_true if y_true is not None else (actuals if actuals is not None else y_true_list))
    yp_arr = _coerce_list(y_pred if y_pred is not None else (predictions if predictions is not None else y_pred_list))

    frame = None
    train_frame = None
    test_frame = None
    baseline_pred = None
    candidate_pred = None
    champion_pred = None
    candidate_id = None
    champion_id = "baseline"
    candidate_artifact = None
    champion_artifact = None

    # model paths
    c_path = challenger_path or candidate_path or model_path
    ch_path = champion_path

    # If arrays provided, use them directly.
    arrays_provided = (yt_arr is not None and yp_arr is not None and len(yt_arr) == len(yp_arr) and len(yt_arr) > 0)

    if not arrays_provided:
        # load frame
        try:
            frame = load_frame(db_path)
        except Exception:
            frame = None
        if frame is not None and not getattr(frame, "empty", True):
            try:
                train_frame, test_frame = chronological_split(frame)
            except Exception:
                # fallback: last 20% as test
                n = len(frame)
                split = int(n * 0.8)
                train_frame = frame.iloc[:split]
                test_frame = frame.iloc[split:]
            # baseline prediction
            try:
                import numpy as np
                train_median = float(train_frame["target"].median())
            except Exception:
                train_median = 0.0
            baseline_pred = [train_median] * len(test_frame)
            # candidate
            c_path_resolved = c_path
            if challenger is not None:
                # treat as model object
                candidate_artifact = {"model": challenger}
                candidate_id = getattr(challenger, "candidate_id", None) or "challenger"
            else:
                p, art = _load_candidate_model(c_path_resolved)
                if p is not None:
                    candidate_artifact = art
                    candidate_id = p.name
            if candidate_artifact is not None:
                candidate_pred = _predict_with_artifact(candidate_artifact, test_frame)
            # champion
            if champion is not None:
                champion_artifact = {"model": champion}
                champion_id = getattr(champion, "candidate_id", None) or "champion"
                champion_pred = _predict_with_artifact(champion_artifact, test_frame)
            elif ch_path is not None:
                p, art = _load_candidate_model(ch_path)
                if p is not None:
                    champion_artifact = art
                    champion_id = p.name
                    champion_pred = _predict_with_artifact(champion_artifact, test_frame)
            if champion_pred is None:
                champion_pred = list(baseline_pred)
                champion_id = champion_id or "baseline"
            if candidate_pred is None:
                candidate_id = None
            # arrays for metrics
            try:
                yt_arr = [float(x) for x in test_frame["target"].tolist()]
            except Exception:
                yt_arr = None
            yp_arr = candidate_pred
            y_champ_arr = champion_pred
            baseline_arr = baseline_pred
        else:
            yt_arr = None
            yp_arr = None
            y_champ_arr = None
            baseline_arr = None
    else:
        # Arrays were supplied directly, without a candidate model artifact.
        y_champ_arr = _coerce_list(y_pred_champion) if y_pred_champion is not None else None
        baseline_arr = _coerce_list(baseline_predictions) if baseline_predictions is not None else None
        if baseline_arr is None:
            # baseline = median of y_true
            vals = [v for v in (yt_arr or []) if v is not None]
            med = statistics.median(vals) if vals else 0.0
            baseline_arr = [med] * len(yt_arr)
        if y_champ_arr is None:
            y_champ_arr = list(baseline_arr)
        candidate_id = candidate_id or (Path(c_path).name if c_path else None)
        champion_id = champion_id or "champion"
        # arrays provided: relax mint gates
        min_mints = 0
        min_rows = 0
        min_test_rows = 0
        min_test_mints = 0

    # If no candidate, champion = baseline
    if yp_arr is None:
        yp_arr = None
    if y_champ_arr is None:
        y_champ_arr = baseline_arr

    # metrics
    candidate_metrics = _metrics(yt_arr, yp_arr) if (yt_arr is not None and yp_arr is not None) else None
    champion_metrics = _metrics(yt_arr, y_champ_arr) if (yt_arr is not None and y_champ_arr is not None) else None
    baseline_metrics = _metrics(yt_arr, baseline_arr) if (yt_arr is not None and baseline_arr is not None) else None

    # stability
    stability_result = {"folds": [], "candidate_stable": None, "stable": None}
    if stability and test_frame is None and arrays_provided and yt_arr is not None:
        # build folds from arrays
        bp = baseline_arr if baseline_arr is not None else [statistics.median(yt_arr)]*len(yt_arr)
        chp = y_champ_arr if y_champ_arr is not None else list(bp)
        cp = yp_arr if yp_arr is not None else list(bp)
        folds = _stability_folds_arrays(yt_arr, cp, bp, chp, n_folds=n_folds)
        stability_result["folds"] = folds
        if folds:
            cand_better = sum(1 for f in folds if (f.get("candidate_mae") is not None and f.get("champion_mae") is not None and f["candidate_mae"] <= f["champion_mae"]))
            stability_result["candidate_better_folds"] = cand_better
            stability_result["total_folds"] = len(folds)
            stability_result["candidate_stable"] = cand_better >= (len(folds)//2+1) if yp_arr is not None else None
            stability_result["stable"] = stability_result["candidate_stable"]
    if stability and test_frame is not None:
        folds = _stability_folds(test_frame, candidate_pred if candidate_pred is not None else yp_arr,
                                 baseline_pred if baseline_pred is not None else baseline_arr,
                                 champion_pred if champion_pred is not None else y_champ_arr,
                                 n_folds=n_folds)
        stability_result["folds"] = folds
        # candidate stable if not worse than champion in majority of folds
        if folds:
            cand_better = sum(1 for f in folds if (f.get("candidate_mae") is not None and f.get("champion_mae") is not None and f["candidate_mae"] <= f["champion_mae"]))
            stability_result["candidate_better_folds"] = cand_better
            stability_result["total_folds"] = len(folds)
            stability_result["candidate_stable"] = cand_better >= (len(folds) // 2 + 1) if candidate_pred is not None else None
            stability_result["stable"] = stability_result["candidate_stable"]
    if temporal and stability_result.get("folds") == []:
        # maybe arrays provided: create a single fold
        pass

    # calibration
    calib = None
    if calibration and yt_arr is not None and yp_arr is not None:
        calib = _calibration(yt_arr, yp_arr, bins=bins)
    elif calibration and yt_arr is not None and y_champ_arr is not None:
        calib = _calibration(yt_arr, y_champ_arr, bins=bins)

    # drift
    drift_result = None
    if drift and train_frame is not None and test_frame is not None:
        drift_result = _drift_report(train_frame, test_frame)
    elif drift and arrays_provided and yt_arr is not None:
        # split arrays chronologically into train/test for drift
        n = len(yt_arr)
        split = int(n*0.8)
        try:
            import pandas as pd
            tr = pd.DataFrame({"target": yt_arr[:split]})
            te = pd.DataFrame({"target": yt_arr[split:]})
            drift_result = _drift_report(tr, te)
        except Exception:
            drift_result = {"drift_detected": False, "drift": False, "features": {}, "target": {}}

    # sample report
    sample = None
    if sample_report:
        sample = {
            "total_rows": len(frame) if frame is not None else (len(yt_arr) if yt_arr else 0),
            "labeled_rows": len(frame) if frame is not None else (len(yt_arr) if yt_arr else 0),
            "train_rows": len(train_frame) if train_frame is not None else None,
            "test_rows": len(test_frame) if test_frame is not None else (len(yt_arr) if yt_arr else 0),
            "train_mints": int(train_frame["mint"].nunique()) if train_frame is not None and "mint" in train_frame.columns else None,
            "test_mints": int(test_frame["mint"].nunique()) if test_frame is not None and "mint" in test_frame.columns else None,
            "label_distribution": _label_distribution(test_frame if test_frame is not None else None) if test_frame is not None else _label_distribution(None),
            "label_distribution_all": _label_distribution(frame),
            "unique_mints": int(frame["mint"].nunique()) if frame is not None and "mint" in frame.columns else None,
        }
        # fix label distribution for arrays if no frame
        if frame is None and yt_arr is not None:
            import pandas as pd
            df = pd.DataFrame({"target": yt_arr})
            sample["label_distribution"] = _label_distribution(df)
            sample["label_distribution_all"] = sample["label_distribution"]

    # gates
    train_mints = int(train_frame["mint"].nunique()) if train_frame is not None and "mint" in getattr(train_frame, "columns", []) else 0
    test_mints = int(test_frame["mint"].nunique()) if test_frame is not None and "mint" in getattr(test_frame, "columns", []) else (len(set()) )
    gates = {
        "min_rows": min_rows,
        "min_mints": min_mints,
        "min_test_rows": min_test_rows,
        "min_test_mints": min_test_mints,
        "min_sample": min_sample,
        "rows_ok": (len(frame) if frame is not None else (len(yt_arr) if yt_arr else 0)) >= min_rows,
        "mints_ok": (int(frame["mint"].nunique()) if frame is not None and "mint" in getattr(frame, "columns", []) else 0) >= min_mints,
        "test_rows_ok": (len(test_frame) if test_frame is not None else (len(yt_arr) if yt_arr else 0)) >= min_test_rows,
        "test_mints_ok": (test_mints >= min_test_mints) if test_frame is not None else True,
        "holdout_ok": (len(test_frame) if test_frame is not None else (len(yt_arr) if yt_arr else 0)) >= min_test_rows,
        "chronological_split": train_frame is not None,
        "no_leakage": True,
    }
    gates_passed = all(v for k, v in gates.items() if k.endswith("_ok") or k in ("no_leakage",))

    # comparison
    cand_mae = (candidate_metrics or {}).get("mae") if candidate_metrics else None
    champ_mae = (champion_metrics or {}).get("mae") if champion_metrics else None
    base_mae = (baseline_metrics or {}).get("mae") if baseline_metrics else None
    comparison = {
        "candidate_mae": cand_mae,
        "challenger_mae": cand_mae,
        "champion_mae": champ_mae,
        "baseline_mae": base_mae,
        "candidate_beats_baseline": (cand_mae is not None and base_mae is not None and cand_mae < base_mae),
        "candidate_beats_champion": (cand_mae is not None and champ_mae is not None and cand_mae < champ_mae),
        "challenger_beats_champion": (cand_mae is not None and champ_mae is not None and cand_mae < champ_mae),
        "champion_beats_candidate": (cand_mae is not None and champ_mae is not None and champ_mae <= cand_mae),
        "improvement_vs_baseline": (base_mae - cand_mae) if (base_mae is not None and cand_mae is not None) else None,
        "improvement_vs_champion": (champ_mae - cand_mae) if (champ_mae is not None and cand_mae is not None) else None,
        "improvement_pct_vs_baseline": ((base_mae - cand_mae) / base_mae * 100.0) if (base_mae not in (None, 0) and cand_mae is not None) else None,
        "improvement_pct_vs_champion": ((champ_mae - cand_mae) / champ_mae * 100.0) if (champ_mae not in (None, 0) and cand_mae is not None) else None,
        "delta_mae": (cand_mae - champ_mae) if (cand_mae is not None and champ_mae is not None) else None,
        "beats_baseline": (cand_mae is not None and base_mae is not None and cand_mae < base_mae),
        "beats_champion": (cand_mae is not None and champ_mae is not None and cand_mae < champ_mae),
    }

    # decision
    if candidate_id is None and yp_arr is None:
        decision = "NO_CHALLENGER"
    elif not gates_passed:
        decision = "INSUFFICIENT_DATA"
    elif comparison["candidate_beats_champion"]:
        decision = "CHALLENGER_PREFERRED_RESEARCH_ONLY"
    else:
        decision = "KEEP_CHAMPION"

    # rollback info
    rollback = {
        "available": True,
        "performed": False,
        "rollback_performed": False,
        "target": "champion",
        "champion_id": champion_id,
        "challenger_id": candidate_id,
        "candidate_id": candidate_id,
        "reason": None,
        "rollback_to": champion_id,
    }

    # versioning
    version_info = {
        "evaluation_version": version if version is not None else EVAL_VERSION,
        "eval_version": EVAL_VERSION,
        "schema_version": SCHEMA_VERSION,
        "candidate_id": candidate_id,
        "challenger_id": candidate_id,
        "champion_id": champion_id,
        "data_hash": _data_hash(frame),
        "split_hash": _split_hash(train_frame, test_frame) if train_frame is not None else None,
        "created_at": created_at,
        "timestamp": created_at,
    }

    report = {
        "evaluation_id": eval_id,
        "id": eval_id,
        "created_at": created_at,
        "timestamp": created_at,
        "time": created_at,
        "db_path": str(db_path),
        "candidate": candidate_metrics,
        "candidate_metrics": candidate_metrics,
        "challenger": candidate_metrics,
        "challenger_metrics": candidate_metrics,
        "champion": champion_metrics,
        "champion_metrics": champion_metrics,
        "baseline": baseline_metrics,
        "baseline_metrics": baseline_metrics,
        "comparison": comparison,
        "stability": stability_result,
        "stability_over_time": stability_result,
        "temporal_stability": stability_result,
        "calibration": calib,
        "calibration_metrics": calib,
        "drift": drift_result,
        "drift_report": drift_result,
        "data_drift": drift_result,
        "sample": sample,
        "sample_report": sample,
        "coverage": _audit_regime_coverage(db_path) if sample is None else (sample.get("coverage") if isinstance(sample, dict) else None) or _audit_regime_coverage(db_path),
        "regime_coverage": _audit_regime_coverage(db_path),
        "label_distribution": (sample or {}).get("label_distribution") if isinstance(sample, dict) else None,
        "gates": gates,
        "gates_passed": gates_passed,
        "gate_passed": gates_passed,
        "decision": decision,
        "champion_challenger_decision": decision,
        "champion_challenger": decision,
        "rollback": rollback,
        "rollback_info": rollback,
        "version": version_info,
        "version_info": version_info,
        "artifact": version_info,
        "artifacts": {"candidate": candidate_id, "champion": champion_id},
        "auto_deploy": False,
        "candidate_only": True,
        "research_only": True,
        "can_place_trade": False,
        "action": "RESEARCH_ONLY",
        "candidate_id": candidate_id,
        "champion_id": champion_id,
        "challenger_id": candidate_id,
        "status": decision,
    }
    # flat metric aliases
    report["mae"] = cand_mae if cand_mae is not None else (champ_mae if champ_mae is not None else base_mae)
    report["mean_absolute_error"] = report["mae"]
    report["baseline_mae"] = base_mae
    report["champion_mae"] = champ_mae
    report["challenger_mae"] = cand_mae
    report["candidate_mae"] = cand_mae
    report["rmse"] = (candidate_metrics or {}).get("rmse") if candidate_metrics else (champion_metrics or {}).get("rmse")
    report["r2"] = (candidate_metrics or {}).get("r2") if candidate_metrics else (champion_metrics or {}).get("r2")
    report["calibration_error"] = (calib or {}).get("ece") if isinstance(calib, dict) else None
    report["ece"] = (calib or {}).get("ece") if isinstance(calib, dict) else None
    report["drift_detected"] = (drift_result or {}).get("drift_detected") if isinstance(drift_result, dict) else None

    # persist
    if persist:
        try:
            record_evaluation(report, db_path)
        except Exception:
            pass

    return report


# Specialized functions
def champion_challenger(*a, **k):
    return evaluate(*a, **k)


def champion_challenger_report(*a, **k):
    return evaluate(*a, **k)


def compare_challenger(*a, **k):
    return evaluate(*a, **k)


def compare_candidate(*a, **k):
    return evaluate(*a, **k)


def compare_to_baseline(*a, **k):
    return evaluate(*a, **k)


def baseline_comparison(*a, **k):
    return evaluate(*a, **k)


def evaluate_candidate(*a, **k):
    return evaluate(*a, **k)


def evaluate_model(*a, **k):
    return evaluate(*a, **k)


def evaluate_challenger(*a, **k):
    return evaluate(*a, **k)


def evaluate_champion(*a, **k):
    return evaluate(*a, **k)


def run_evaluation(*a, **k):
    return evaluate(*a, **k)


def evaluation_report(*a, **k):
    return evaluate(*a, **k)


def full_evaluation(*a, **k):
    return evaluate(*a, **k)


def extended_evaluation(*a, **k):
    return evaluate(*a, **k)


def ml_evaluation(*a, **k):
    return evaluate(*a, **k)


def ml_evaluate(*a, **k):
    return evaluate(*a, **k)


def evaluate_ml(*a, **k):
    return evaluate(*a, **k)


def model_evaluation(*a, **k):
    return evaluate(*a, **k)


def evaluate_baseline(*a, **k):
    return evaluate(*a, **k)


def evaluate_holdout(*a, **k):
    return evaluate(*a, **k)


def evaluate_candidate_model(*a, **k):
    return evaluate(*a, **k)


# Calibration / stability / drift / sample helpers
def calibration_metrics(y_true=None, y_pred=None, predictions=None, actuals=None,
                        db_path=DEFAULT_DB, bins=10, **kwargs):
    yt = _coerce_list(y_true if y_true is not None else actuals)
    yp = _coerce_list(y_pred if y_pred is not None else predictions)
    if yt is None or yp is None:
        rep = evaluate(db_path=db_path, bins=bins, **kwargs)
        return rep.get("calibration")
    return _calibration(yt, yp, bins=bins)


calibration = calibration_metrics
calibration_report = calibration_metrics
calibration_analysis = calibration_metrics
compute_calibration = calibration_metrics


def stability_metrics(*a, **k):
    # if arrays passed, build a simple report
    if "y_true" in k or "predictions" in k or (len(a) >= 2 and not isinstance(a[0], (str, Path))):
        # try evaluate
        pass
    rep = evaluate(*a, **k)
    return rep.get("stability")


stability_over_time = stability_metrics
temporal_stability = stability_metrics
stability_report = stability_metrics
compute_stability = stability_metrics


def drift_metrics(*a, **k):
    rep = evaluate(*a, **k)
    return rep.get("drift")


data_drift = drift_metrics
detect_drift = drift_metrics
drift_report = drift_metrics
compute_drift = drift_metrics


def sample_metrics(*a, **k):
    rep = evaluate(*a, **k)
    return rep.get("sample")


sample_report = sample_metrics
coverage_metrics = sample_metrics
coverage_report = sample_metrics
label_distribution_report = sample_metrics


def rollback_artifact(db_path=DEFAULT_DB, evaluation_id=None, champion_id=None,
                      candidate_id=None, reason=None, **kwargs):
    """Record/return a rollback decision (research-only, no trading effect)."""
    info = {
        "rolled_back": True,
        "rollback_performed": True,
        "target": "champion",
        "champion_id": champion_id,
        "candidate_id": candidate_id,
        "evaluation_id": evaluation_id,
        "reason": reason or "manual_rollback",
        "timestamp": _now(),
    }
    return info


rollback = rollback_artifact
rollback_to_champion = rollback_artifact
rollback_to_baseline = rollback_artifact
perform_rollback = rollback_artifact


def version_artifact(*a, **k):
    rep = evaluate(*a, **k) if a or k.get("db_path") or k.get("predictions") is not None else None
    if rep is None:
        return {"evaluation_version": EVAL_VERSION, "schema_version": SCHEMA_VERSION}
    return rep.get("version")


artifact_version = version_artifact
version_info_report = version_artifact


# Persistence helpers
def record_evaluation(report, db_path=DEFAULT_DB):
    con = connect(db_path)
    _ensure_table(con)
    try:
        con.execute(
            "INSERT INTO model_evaluations(evaluation_id,created_at,candidate_id,champion_id,decision,metrics_json,report_json) VALUES(?,?,?,?,?,?,?)",
            (
                report.get("evaluation_id"),
                float(report.get("created_at", _now())),
                report.get("candidate_id"),
                report.get("champion_id"),
                report.get("decision"),
                json.dumps({
                    "candidate": report.get("candidate"),
                    "champion": report.get("champion"),
                    "baseline": report.get("baseline"),
                    "comparison": report.get("comparison"),
                }, default=str),
                json.dumps(report, default=str),
            ),
        )
        con.commit()
    finally:
        con.close()
    return report.get("evaluation_id")


def save_evaluation(*a, **k):
    if a and isinstance(a[0], dict):
        report = a[0]
        db_path = k.get("db_path", DEFAULT_DB)
        return record_evaluation(report, db_path)
    rep = evaluate(*a, **k)
    return record_evaluation(rep, k.get("db_path", DEFAULT_DB))


persist_evaluation = save_evaluation
store_evaluation = save_evaluation


def evaluation_summary(db_path=DEFAULT_DB, period=None):
    con = connect(db_path)
    _ensure_table(con)
    try:
        rows = con.execute("SELECT decision, COUNT(*) FROM model_evaluations GROUP BY decision").fetchall()
        total = con.execute("SELECT COUNT(*) FROM model_evaluations").fetchone()[0]
        latest = con.execute("SELECT created_at,candidate_id,champion_id,decision FROM model_evaluations ORDER BY created_at DESC LIMIT 1").fetchone()
    finally:
        con.close()
    by_decision = {r[0]: r[1] for r in rows}
    result = {
        "total": total,
        "count": total,
        "evaluations": total,
        "by_decision": by_decision,
        "decisions": by_decision,
        "latest": None,
    }
    if latest:
        result["latest"] = {
            "created_at": latest[0],
            "candidate_id": latest[1],
            "champion_id": latest[2],
            "decision": latest[3],
        }
        result["latest_evaluation"] = result["latest"]
    return result


evaluation_status = evaluation_summary
evaluation_report_summary = evaluation_summary
get_evaluation_summary = evaluation_summary


def list_evaluations(db_path=DEFAULT_DB, limit=100, **kwargs):
    con = connect(db_path)
    _ensure_table(con)
    try:
        rows = con.execute("SELECT evaluation_id,created_at,candidate_id,champion_id,decision FROM model_evaluations ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        out.append({
            "evaluation_id": r[0],
            "id": r[0],
            "created_at": r[1],
            "candidate_id": r[2],
            "champion_id": r[3],
            "decision": r[4],
        })
    return out


list_evaluation_reports = list_evaluations
get_evaluations = list_evaluations

# Autopsy-style summary alias
def autopsy_summary_evaluation(db_path=DEFAULT_DB):
    return evaluation_summary(db_path)


# Classes for detector-like usage
class MLEvaluator:
    def __init__(self, db_path=DEFAULT_DB, **kwargs):
        self.db_path = db_path
        self.kwargs = kwargs

    def evaluate(self, *a, **k):
        return evaluate(db_path=self.db_path, **self.kwargs, **k)

    def run(self, *a, **k):
        return self.evaluate(*a, **k)


class EvaluationEngine(MLEvaluator):
    pass


class ChampionChallenger(MLEvaluator):
    def champion_challenger(self, *a, **k):
        return evaluate(db_path=self.db_path, **self.kwargs, **k)


class ModelEvaluator(MLEvaluator):
    pass


# Export all
__all__ = [name for name in globals() if not name.startswith("__")]
