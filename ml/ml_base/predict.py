"""Offline prediction helper. Results are advisory research output only."""

# Table of contents (main elements):
# - latest_candidate
# - predict_candidate


from functools import lru_cache
from pathlib import Path
import time

from .schema import (
    CATEGORICAL_COLUMNS,
    FEATURE_COLUMNS,
    SCHEMA_VERSION,
    validate_features,
)
from .train import DEFAULT_MODEL_DIR


_LATEST = {}      # directory -> (file fingerprint, result); loading all the models takes


def latest_candidate(model_dir=None):
    """Return the newest compatible, baseline-beating research candidate."""
    directory = Path(model_dir or DEFAULT_MODEL_DIR)
    files = tuple(sorted((p.name, p.stat().st_mtime_ns) for p in directory.glob("candidate_*.joblib")))
    if _LATEST.get(directory, (None,))[0] != files:
        _LATEST[directory] = (files, _newest([directory / name for name, _ in files]))
    return _LATEST[directory][1]


def _newest(paths):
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


@lru_cache(maxsize=1)
def _load_cached(path, mtime_ns):
    import joblib
    return joblib.load(path)


def _load(path):
    return _load_cached(str(path), Path(path).stat().st_mtime_ns)


def predict_candidate(model_path, features, regime=None):
    """Estimate a sample outcome without granting the model trading authority."""
    import pandas as pd

    clean = validate_features(features)
    artifact = _load(model_path)
    if artifact.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Candidate uses an incompatible feature schema")
    columns = FEATURE_COLUMNS + CATEGORICAL_COLUMNS
    row = pd.DataFrame([{key: clean[key] for key in columns}])
    model = artifact["model"]

    estimate = float(model.predict(row)[0])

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
