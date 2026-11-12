"""Offline prediction helper. Results are advisory research output only."""
import joblib
import pandas as pd

from .schema import (
    CATEGORICAL_COLUMNS,
    FEATURE_COLUMNS,
    SCHEMA_VERSION,
    validate_features,
)


def predict_candidate(model_path, features):
    """Estimate a sample outcome without granting the model trading authority."""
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
        "action": "RESEARCH_ONLY",
        "can_place_trade": False,
    }
