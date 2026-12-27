"""Train and evaluate an offline research candidate; never deploy it."""

# Table of contents (main elements):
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
LOSS_WEIGHT, WIN_WEIGHT = 2.0, 1.5  # same penalty/reward as strategy_learner
DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[1] / "models"


def load_frame(db_path=DEFAULT_DB):
    """Load only completed decision records; return a stable empty schema."""
    import pandas as pd

    con = connect(db_path)
    try:
        rows = con.execute(
            """SELECT ts,labelled_at,mint,strategy,features_json,net_return_pct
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
            **features, "labelled_at": row["labelled_at"], "target": row["net_return_pct"],
        })
    return pd.DataFrame(records, columns=[
        "ts", "mint", *FEATURE_COLUMNS, *CATEGORICAL_COLUMNS, "labelled_at", "target",
    ])


def _training_rows_before(frame, mint_first, test_start):
    train_mints = mint_first.index[mint_first < test_start]
    available = frame.mint.isin(train_mints) & (frame.ts < test_start)
    if "labelled_at" in frame.columns:
        available &= frame["labelled_at"] < test_start
    return frame[available]


def chronological_split(frame):
    """Split by first-seen mint and time so one token cannot leak across sides."""
    mint_first = frame.groupby("mint")["ts"].min().sort_values(kind="stable")
    split_at = int(len(mint_first) * 0.8)
    if split_at < 1 or split_at >= len(mint_first):
        raise ValueError("Not enough unique mints for a chronological holdout.")
    test_start = float(mint_first.iloc[split_at])
    # Keep every mint first seen at the boundary on the holdout side; this
    # avoids splitting a same-scan timestamp cohort across train and test.
    test_mints = set(mint_first[mint_first >= test_start].index)
    train = _training_rows_before(frame, mint_first, test_start)
    test = frame[frame.mint.isin(test_mints)]
    return train, test


def grouped_time_folds(frame, folds=5):
    """Create mint-disjoint walk-forward folds from first-seen timestamp cohorts."""
    import numpy as np

    first_seen = frame.groupby("mint")["ts"].min().sort_values(kind="stable")
    chunks = np.array_split(first_seen.unique(), folds + 1)
    for test_times in chunks[1:]:
        if not len(test_times):
            break
        test_mints = first_seen.index[first_seen.isin(test_times)]
        yield (
            _training_rows_before(frame, first_seen, test_times[0]),
            frame[frame.mint.isin(test_mints)],
        )


def _fit_candidate(train_frame, feature_columns):
    """A model fitted to the metric (MAE), without features empty in the training data."""
    from sklearn.compose import ColumnTransformer
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder

    prep = ColumnTransformer([
        ("numeric", Pipeline([("imputer", SimpleImputer(
            strategy="median", keep_empty_features=True))]), feature_columns),
        ("categorical", Pipeline([
            ("imputer", SimpleImputer(strategy="most_frequent")),
            ("onehot", OneHotEncoder(handle_unknown="ignore"))]), CATEGORICAL_COLUMNS),
    ], sparse_threshold=0.0)  # HistGradientBoosting requires a dense matrix also with many strategies.
    model = Pipeline([("features", prep), ("model", HistGradientBoostingRegressor(
        loss="absolute_error", max_iter=200, learning_rate=0.05, min_samples_leaf=20,
        random_state=42))])
    model.fit(train_frame[feature_columns + CATEGORICAL_COLUMNS],
              train_frame["target"].astype(float))
    return model


def _usable_features(frame):
    """Features that have at least one value in the data; an empty column is not a signal."""
    return [c for c in FEATURE_COLUMNS if frame[c].notna().any()]


def positive_prediction_holdout(test_frame, prediction):
    """Matched holdout score on already executed PAPER trades at equal stake."""
    import numpy as np

    target = test_frame["target"].to_numpy(dtype=float)
    selected = np.asarray(prediction) > 0
    count = int(selected.sum())
    selected_mints = int(test_frame.loc[selected, "mint"].nunique())
    baseline = float(target.mean())
    # Skipped opportunities contribute zero, so a filter cannot hide low coverage.
    filtered = float(target[selected].sum() / len(target))
    coverage = count / len(target)
    random_at_same_coverage = baseline * coverage
    return {
        "selected_rows": count,
        "selected_mints": selected_mints,
        "coverage": coverage,
        "baseline_pct_per_opportunity": baseline,
        "random_at_same_coverage_pct_per_opportunity": random_at_same_coverage,
        "delta_vs_same_coverage_pct_per_opportunity": filtered - random_at_same_coverage,
        "filtered_pct_per_opportunity": filtered,
        "delta_pct_per_opportunity": filtered - baseline,
        "selected_mean_net_pct": float(target[selected].mean()) if count else None,
        "sufficient_sample": count >= MIN_TEST_ROWS and selected_mints >= MIN_TEST_MINTS,
    }


def train(db_path=DEFAULT_DB, output_dir=None, *, since_ts=None):
    """Fit a research candidate only when data gates and baseline beat pass."""
    import numpy as np

    frame = load_frame(db_path)
    if since_ts is not None:
        frame = frame[frame["ts"] >= since_ts]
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
    if train_frame.empty:
        raise ValueError("No training outcomes were available before the holdout began.")

    from sklearn.metrics import mean_absolute_error

    features = _usable_features(train_frame)
    model = _fit_candidate(train_frame, features)
    prediction = model.predict(test_frame[features + CATEGORICAL_COLUMNS])
    mae = float(mean_absolute_error(test_frame["target"].astype(float), prediction))
    baseline = float(mean_absolute_error(
        test_frame["target"].astype(float),
        np.repeat(train_frame["target"].median(), len(test_frame))))

    # A second, more stable measure: validation by mint over time (not just one holdout).
    gains = []
    for fold_train, fold_test in grouped_time_folds(frame):
        if len(fold_test) == 0 or len(fold_train) < MIN_ROWS:
            continue
        fold_features = _usable_features(fold_train)
        fold_model = _fit_candidate(fold_train, fold_features)
        fold_mae = mean_absolute_error(
            fold_test["target"].astype(float),
            fold_model.predict(fold_test[fold_features + CATEGORICAL_COLUMNS]))
        fold_base = mean_absolute_error(
            fold_test["target"].astype(float),
            np.repeat(fold_train["target"].median(), len(fold_test)))
        gains.append(float(fold_base - fold_mae))
    folds_won = sum(1 for g in gains if g > 0)
    cv_mean_gain = float(np.mean(gains)) if gains else float("-inf")

    report = {
        "created_at": time.time(), "rows": len(frame), "unique_mints": mint_count,
        "train_rows": len(train_frame), "test_rows": len(test_frame),
        "train_mints": int(train_frame["mint"].nunique()), "test_mints": test_mints,
        "features_used": features, "features_dropped_empty": [
            c for c in FEATURE_COLUMNS if c not in features],
        "mae": mae, "baseline_mae": baseline,
        "since_ts": since_ts,
        "positive_prediction_holdout": positive_prediction_holdout(test_frame, prediction),
        "cv_folds": len(gains), "cv_folds_won": folds_won, "cv_mean_gain": cv_mean_gain,
        "candidate_only": True, "auto_deploy": False,
    }
    if not mae < baseline:
        raise ValueError("Candidate rejected: MAE did not beat baseline. " + json.dumps(report))
    if not (gains and cv_mean_gain > 0 and folds_won * 2 > len(gains)):
        raise ValueError("Candidate rejected: no stable edge across mint-grouped folds. "
                         + json.dumps(report))

    output = Path(output_dir or DEFAULT_MODEL_DIR)
    output.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    import joblib
    joblib.dump({
        "model": model, "features": features,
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
    parser.add_argument("--since-ts", type=float, help="Earliest decision as a Unix timestamp")
    args = parser.parse_args()
    train(args.db, args.output, since_ts=args.since_ts)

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
    # Losses are penalised, wins rewarded: both weigh more than a plain sample.
    clf.fit(x_train, y_train_cls, sample_weight=np.where(y_train_cls == 0, LOSS_WEIGHT, WIN_WEIGHT))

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

