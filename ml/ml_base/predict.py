"""Offline prediction helper. Results are advisory research output only."""

# Spis treści (główne elementy):
# - latest_candidate
# - latest_classifier
# - predict_candidate


from pathlib import Path
import time

from .schema import (
    CATEGORICAL_COLUMNS,
    FEATURE_COLUMNS,
    SCHEMA_VERSION,
    validate_features,
)
from .train import DEFAULT_MODEL_DIR


def latest_candidate(model_dir=None):
    """Return the newest compatible, baseline-beating research candidate."""
    directory = Path(model_dir or DEFAULT_MODEL_DIR)
    paths = list(directory.glob("candidate_*.joblib"))
    if not paths:
        return None
    import joblib
    candidates = []
    for path in paths:
        try:
            artifact = joblib.load(path)
            report = artifact.get("report", {})
            if (artifact.get("schema_version") != SCHEMA_VERSION or
                    report.get("candidate_only") is not True or
                    report.get("auto_deploy") is not False or
                    not float(report["mae"]) < float(report["baseline_mae"])):
                continue
            created = float(report.get("created_at", path.stat().st_mtime))
            candidates.append((created, path))
        except (OSError, ValueError, TypeError, KeyError, EOFError):
            continue
    if not candidates:
        return None
    path = max(candidates, key=lambda candidate: (candidate[0], candidate[1].name))[1]
    return path, path.name


def latest_classifier(model_dir=None):
    """Return newest classifier artifact if available."""
    directory = Path(model_dir or DEFAULT_MODEL_DIR)
    paths = list(directory.glob("classifier_*.joblib"))
    if not paths:
        return None
    import joblib
    cands = []
    for p in paths:
        try:
            art = joblib.load(p)
            if art.get("schema_version") != SCHEMA_VERSION:
                continue
            cands.append((float(art.get("report", {}).get("created_at", p.stat().st_mtime)), p))
        except Exception:
            continue
    if not cands:
        return None
    return max(cands, key=lambda x: (x[0], x[1].name))[1]


def predict_candidate(model_path, features, regime=None):
    """Estimate a sample outcome without granting the model trading authority."""
    import joblib
    import numpy as np
    import pandas as pd

    clean = validate_features(features)
    artifact = joblib.load(model_path)
    if artifact.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Candidate uses an incompatible feature schema")
    columns = FEATURE_COLUMNS + CATEGORICAL_COLUMNS
    row = pd.DataFrame([{key: clean[key] for key in columns}])
    model = artifact["model"]

    # Point estimate
    estimate = float(model.predict(row)[0])

    # Uncertainty: spread across RF trees (experimental, not calibrated CI)
    uncertainty = None
    tree_preds = None
    try:
        rf = model.named_steps.get("model") if hasattr(model, "named_steps") else None
        prep = model.named_steps.get("features") if hasattr(model, "named_steps") else None
        if rf is not None and prep is not None:
            transformed = prep.transform(row)
            preds = np.array([t.predict(transformed)[0] for t in rf.estimators_])
            tree_preds = preds
            if len(preds) > 1:
                uncertainty = float(np.std(preds))
    except Exception:
        uncertainty = None

    # Prediction interval (experimental)
    prediction_interval = None
    if tree_preds is not None and len(tree_preds) > 1:
        lo = float(np.percentile(tree_preds, 10))
        hi = float(np.percentile(tree_preds, 90))
        prediction_interval = [lo, hi]

    # Expected downside: 10th percentile of tree predictions (or None)
    expected_downside = None
    if tree_preds is not None and len(tree_preds) > 1:
        expected_downside = float(np.percentile(tree_preds, 10))

    # Probability positive: use classifier artifact if available
    probability_positive = None
    probability_negative = None
    try:
        clf_path = latest_classifier()
        if clf_path is not None:
            clf_art = joblib.load(clf_path)
            if clf_art.get("schema_version") == SCHEMA_VERSION:
                clf_model = clf_art["model"]
                proba = clf_model.predict_proba(row)
                # find index of positive class (1)
                classes = list(clf_model.classes_) if hasattr(clf_model, "classes_") else [0, 1]
                if 1 in classes:
                    idx = classes.index(1)
                    probability_positive = float(proba[0][idx])
                    probability_negative = float(1.0 - probability_positive)
    except Exception:
        probability_positive = None
        probability_negative = None

    report = artifact.get("report", {})
    candidate_id = Path(model_path).name
    sample_support = None
    try:
        rows = report.get("rows")
        test_rows = report.get("test_rows")
        if rows is not None:
            sample_support = {"rows": rows, "test_rows": test_rows, "unique_mints": report.get("unique_mints")}
    except Exception:
        sample_support = None

    return {
        "estimated_net_return_pct": estimate,
        "probability_positive": probability_positive,
        "probability_negative": probability_negative,
        "expected_downside_pct": expected_downside,
        "prediction_interval": prediction_interval,
        "uncertainty": uncertainty,
        "uncertainty_method": "rf_tree_spread" if uncertainty is not None else None,
        "model_id": candidate_id,
        "candidate_id": candidate_id,
        "model_version": report.get("created_at"),
        "schema_version": SCHEMA_VERSION,
        "prediction_timestamp": time.time(),
        "regime": None if regime is None else str(regime),
        "sample_support": sample_support,
        "model_report": report,
        "action": "RESEARCH_ONLY",
        "can_place_trade": False,
    }
