"""Offline prediction helper. Results are advisory research output only."""

# Spis treści (główne elementy):
# - latest_candidate
# - predict_candidate


from pathlib import Path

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


def predict_candidate(model_path, features):
    """Estimate a sample outcome without granting the model trading authority."""
    import joblib
    import pandas as pd

    clean = validate_features(features)
    artifact = joblib.load(model_path)
    if artifact.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Candidate uses an incompatible feature schema")
    columns = FEATURE_COLUMNS + CATEGORICAL_COLUMNS
    row = pd.DataFrame([{key: clean[key] for key in columns}])
    estimate = float(artifact["model"].predict(row)[0])
    return {
        "estimated_net_return_pct": estimate,
        "model_report": artifact.get("report", {}),
        "candidate_id": Path(model_path).name,
        "action": "RESEARCH_ONLY",
        "can_place_trade": False,
    }
