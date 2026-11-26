"""Train and evaluate an offline research candidate; never deploy it."""

# Spis treści (główne elementy):
# - load_frame
# - chronological_split
# - train


import argparse
import json
import time
from pathlib import Path

from .schema import CATEGORICAL_COLUMNS, FEATURE_COLUMNS, SCHEMA_VERSION
from .store import DEFAULT_DB, connect

MIN_ROWS = 100
MIN_MINTS = 50
MIN_TEST_ROWS = 20
MIN_TEST_MINTS = 10
DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[1] / "models"


def load_frame(db_path=DEFAULT_DB):
    """Load only completed decision records; return a stable empty schema."""
    import pandas as pd

    con = connect(db_path)
    try:
        rows = con.execute(
            """SELECT ts,mint,strategy,features_json,net_return_pct
               FROM decisions WHERE labelled_at IS NOT NULL AND schema_version=?
               ORDER BY ts""",
            (SCHEMA_VERSION,),
        ).fetchall()
    finally:
        con.close()
    records = []
    for row in rows:
        features = json.loads(row["features_json"])
        records.append({
            "ts": row["ts"], "mint": row["mint"], "strategy": row["strategy"],
            **features, "target": row["net_return_pct"],
        })
    return pd.DataFrame(records, columns=[
        "ts", "mint", *FEATURE_COLUMNS, *CATEGORICAL_COLUMNS, "target",
    ])


def chronological_split(frame):
    """Split by first-seen mint and time so one token cannot leak across sides."""
    mint_first = frame.groupby("mint")["ts"].min().sort_values(kind="stable")
    split_at = int(len(mint_first) * 0.8)
    if split_at < 1 or split_at >= len(mint_first):
        raise ValueError("Not enough unique mints for a chronological holdout.")
    test_start = float(mint_first.iloc[split_at])
    # Keep every mint first seen at the boundary on the holdout side; this
    # avoids splitting a same-scan timestamp cohort across train and test.
    train_mints = set(mint_first[mint_first < test_start].index)
    test_mints = set(mint_first[mint_first >= test_start].index)
    train = frame[frame.mint.isin(train_mints) & (frame.ts < test_start)]
    test = frame[frame.mint.isin(test_mints)]
    return train, test


def train(db_path=DEFAULT_DB, output_dir=None):
    """Fit a research candidate only when data gates and baseline beat pass."""
    import numpy as np

    frame = load_frame(db_path)
    mint_count = int(frame["mint"].nunique())
    if len(frame) < MIN_ROWS or mint_count < MIN_MINTS:
        raise ValueError(
            f"Not enough independent data: {len(frame)} rows, {mint_count} mints; "
            f"need {MIN_ROWS} rows and {MIN_MINTS} mints."
        )

    train_frame, test_frame = chronological_split(frame)
    test_mints = int(test_frame["mint"].nunique())
    if len(test_frame) < MIN_TEST_ROWS or test_mints < MIN_TEST_MINTS:
        raise ValueError("Holdout too small; collect more independent tokens.")

    # Load optional training dependencies only after data gates pass.
    from sklearn.compose import ColumnTransformer
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.impute import SimpleImputer
    from sklearn.metrics import mean_absolute_error
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder

    columns = FEATURE_COLUMNS + CATEGORICAL_COLUMNS
    x_train, y_train = train_frame[columns], train_frame["target"].astype(float)
    x_test, y_test = test_frame[columns], test_frame["target"].astype(float)
    numeric = Pipeline([("imputer", SimpleImputer(strategy="median", keep_empty_features=True))])
    categorical = Pipeline([
        ("imputer", SimpleImputer(strategy="most_frequent")),
        ("onehot", OneHotEncoder(handle_unknown="ignore")),
    ])
    prep = ColumnTransformer([
        ("numeric", numeric, FEATURE_COLUMNS),
        ("categorical", categorical, CATEGORICAL_COLUMNS),
    ])
    model = Pipeline([
        ("features", prep),
        ("model", RandomForestRegressor(
            n_estimators=300, min_samples_leaf=4, max_features=0.8,
            random_state=42, n_jobs=-1,
        )),
    ])
    model.fit(x_train, y_train)
    predictions = model.predict(x_test)
    mae = float(mean_absolute_error(y_test, predictions))
    baseline = float(mean_absolute_error(
        y_test, np.repeat(y_train.median(), len(y_test))
    ))
    report = {
        "created_at": time.time(), "rows": len(frame), "unique_mints": mint_count,
        "train_rows": len(train_frame), "test_rows": len(test_frame),
        "train_mints": int(train_frame["mint"].nunique()), "test_mints": test_mints,
        "mae": mae, "baseline_mae": baseline,
        "candidate_only": True, "auto_deploy": False,
    }
    if not mae < baseline:
        raise ValueError("Candidate rejected: MAE did not beat baseline. " + json.dumps(report))

    output = Path(output_dir or DEFAULT_MODEL_DIR)
    output.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    import joblib
    joblib.dump({
        "model": model, "features": FEATURE_COLUMNS,
        "categorical": CATEGORICAL_COLUMNS, "schema_version": SCHEMA_VERSION,
        "report": report,
    }, output / f"candidate_{stamp}.joblib")
    (output / f"candidate_{stamp}.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print("Saved research candidate only; it is not loaded by the trading bot.")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--output")
    args = parser.parse_args()
    train(args.db, args.output)

def train_classifier(db_path=DEFAULT_DB, output_dir=None):
    """Train a research-only classifier for P(net_return > 0), gated by data."""
    import json, time
    from pathlib import Path
    import numpy as np

    frame = load_frame(db_path)
    mint_count = int(frame["mint"].nunique())
    if len(frame) < MIN_ROWS or mint_count < MIN_MINTS:
        raise ValueError(
            f"Not enough independent data: {len(frame)} rows, {mint_count} mints; "
            f"need {MIN_ROWS} rows and {MIN_MINTS} mints."
        )
    train_frame, test_frame = chronological_split(frame)
    test_mints = int(test_frame["mint"].nunique())
    if len(test_frame) < MIN_TEST_ROWS or test_mints < MIN_TEST_MINTS:
        raise ValueError("Holdout too small; collect more independent tokens.")

    y_train_cls = (train_frame["target"].astype(float) > 0).astype(int)
    y_test_cls = (test_frame["target"].astype(float) > 0).astype(int)
    if y_train_cls.nunique() < 2 or y_test_cls.nunique() < 2:
        raise ValueError("Only one class present; classifier not trainable.")

    from sklearn.compose import ColumnTransformer
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder
    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

    columns = FEATURE_COLUMNS + CATEGORICAL_COLUMNS
    x_train, x_test = train_frame[columns], test_frame[columns]

    numeric = Pipeline([("imputer", SimpleImputer(strategy="median", keep_empty_features=True))])
    categorical = Pipeline([
        ("imputer", SimpleImputer(strategy="most_frequent")),
        ("onehot", OneHotEncoder(handle_unknown="ignore")),
    ])
    prep = ColumnTransformer([
        ("numeric", numeric, FEATURE_COLUMNS),
        ("categorical", categorical, CATEGORICAL_COLUMNS),
    ])
    base = Pipeline([
        ("features", prep),
        ("model", RandomForestClassifier(
            n_estimators=300, min_samples_leaf=4, max_features=0.8,
            random_state=42, n_jobs=-1,
        )),
    ])
    clf = CalibratedClassifierCV(base, method="isotonic", cv=3)
    clf.fit(x_train, y_train_cls)

    proba = clf.predict_proba(x_test)
    classes = list(clf.classes_)
    pos_idx = classes.index(1) if 1 in classes else None
    if pos_idx is None:
        raise ValueError("Positive class not found in classifier.")
    p_pos = proba[:, pos_idx]
    brier = float(brier_score_loss(y_test_cls, p_pos))
    try:
        auc = float(roc_auc_score(y_test_cls, p_pos))
    except Exception:
        auc = None
    try:
        ll = float(log_loss(y_test_cls, p_pos, labels=[0, 1]))
    except Exception:
        ll = None

    report = {
        "created_at": time.time(), "rows": len(frame), "unique_mints": mint_count,
        "train_rows": len(train_frame), "test_rows": len(test_frame),
        "train_mints": int(train_frame["mint"].nunique()), "test_mints": test_mints,
        "positive_rate_train": float(y_train_cls.mean()),
        "positive_rate_test": float(y_test_cls.mean()),
        "brier_score": brier, "roc_auc": auc, "log_loss": ll,
        "candidate_only": True, "auto_deploy": False,
    }

    output = Path(output_dir or DEFAULT_MODEL_DIR)
    output.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    import joblib
    joblib.dump({
        "model": clf, "features": FEATURE_COLUMNS,
        "categorical": CATEGORICAL_COLUMNS, "schema_version": SCHEMA_VERSION,
        "report": report, "classes": classes,
    }, output / "classifier_{}.joblib".format(stamp))
    (output / "classifier_{}.json".format(stamp)).write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print("Saved research classifier only; it is not loaded by the trading bot.")
    return report

