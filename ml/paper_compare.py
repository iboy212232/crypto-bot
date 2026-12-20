"""Chronological PAPER research. Never register or activate a trading model."""
import json
import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
from sklearn.ensemble import ExtraTreesRegressor, RandomForestRegressor
from sklearn.linear_model import QuantileRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ml.ml_base import train as t

VARIANTS = ("current", "shallow", "extra", "forest", "median_linear")


def fit(name, frame):
    features = t._usable_features(frame)
    columns = features + t.CATEGORICAL_COLUMNS
    model = t._fit_candidate(frame, features)
    if name == "current":
        return model, columns
    if name == "shallow":
        model.set_params(model__max_iter=60, model__max_leaf_nodes=5,
                         model__min_samples_leaf=35, model__l2_regularization=3)
    elif name in ("extra", "forest"):
        cls = ExtraTreesRegressor if name == "extra" else RandomForestRegressor
        model.set_params(model=cls(n_estimators=80, criterion="absolute_error",
                                   min_samples_leaf=18, max_features=.7, random_state=42))
    elif name == "median_linear":
        model.set_params(model=make_pipeline(StandardScaler(), QuantileRegressor(alpha=.04)))
    else:
        raise ValueError(name)
    model.fit(frame[columns], frame.target)
    return model, columns


def mae(frame, pred):
    return float(np.mean(np.abs(frame.target.to_numpy() - pred)))


def compare(db, since, out):
    with patch.object(t, "connect", lambda path: sqlite3.connect(
            Path(path).resolve().as_uri() + "?mode=ro", uri=True, factory=ReadOnlyRows)):
        frame = t.load_frame(db)
    frame = frame[frame.ts >= since]
    train, test = t.chronological_split(frame)
    if len(test) < t.MIN_TEST_ROWS or test.mint.nunique() < t.MIN_TEST_MINTS:
        raise ValueError("Insufficient independent test data")
    gains = {key: [] for key in VARIANTS}
    for past, future in t.grouped_time_folds(train):
        if len(past) < t.MIN_ROWS or past.mint.nunique() < t.MIN_MINTS:
            continue
        baseline = mae(future, past.target.median())
        for name in VARIANTS:
            model, cols = fit(name, past)
            gains[name].append(baseline - mae(future, model.predict(future[cols])))
    if len(gains["current"]) < 2:
        raise ValueError("Insufficient validation folds")
    winner = max(gains, key=lambda k: np.mean(gains[k]))
    model, cols = fit(winner, train)
    pred = model.predict(test[cols])
    report = dict(since=since, rows=len(frame), mints=frame.mint.nunique(),
                  train=len(train), test=len(test), test_mints=test.mint.nunique(),
                  cv_gains=gains, winner=winner, mae=mae(test, pred),
                  baseline=mae(test, train.target.median()),
                  paper=t.positive_prediction_holdout(test, pred),
                  features=cols, created=time.time())
    out.write_text(json.dumps(report, indent=2))
    print(out.read_text(), flush=True)
    return fit(winner, frame)


class ReadOnlyRows(sqlite3.Connection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.row_factory = sqlite3.Row


def observe(db, model, columns, log, seconds):
    """Record only new, still unlabelled PAPER predictions for a bounded run."""
    import pandas as pd

    start = time.time()
    seen = set()
    with sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True) as con:
        while time.time() < start + seconds:
            rows = con.execute(
                "SELECT decision_id,ts,features_json FROM decisions "
                "WHERE ts>=? AND labelled_at IS NULL AND schema_version=?",
                (start, t.SCHEMA_VERSION)).fetchall()
            for key, ts, raw in rows:
                if key in seen:
                    continue
                features = json.loads(raw)
                pred = float(model.predict(pd.DataFrame([features], columns=columns))[0])
                now = time.time()
                if not con.execute("SELECT 1 FROM decisions WHERE decision_id=? "
                                   "AND labelled_at IS NULL", (key,)).fetchone():
                    continue
                with log.open("a") as out:
                    print(json.dumps(dict(id=key, ts=ts, predicted_at=now,
                                          prediction=pred)), file=out)
                seen.add(key)
            time.sleep(5)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--observe", type=int, default=0)
    args = parser.parse_args()
    fitted, columns = compare(t.DEFAULT_DB, 1796688000, Path("paper_report.json"))
    if args.observe:
        observe(t.DEFAULT_DB, fitted, columns, Path("paper_forward.jsonl"), args.observe)
