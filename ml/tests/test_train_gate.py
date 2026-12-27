"""The training gate: the model passes only with a real edge over the median."""

import tempfile
import unittest
from importlib.util import find_spec
from unittest.mock import patch

try:
    import numpy as np
    import pandas as pd
    import sklearn  # noqa: F401
except ImportError:  # the production image has no ML dependencies
    np = pd = None

from ml.ml_base import train as T
from ml.ml_base.schema import CATEGORICAL_COLUMNS, FEATURE_COLUMNS

ML_DEPS = np is not None
requires_estimator = unittest.skipUnless(
    find_spec("sklearn") and find_spec("joblib"), "requires scikit-learn and joblib (ml/requirements-ml.txt)"
)


def frame(n_mints=80, per_mint=4, signal=True, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for m in range(n_mints):
        for k in range(per_mint):
            x = rng.normal()
            target = (3.0 * x if signal else 0.0) + rng.normal(scale=0.5)
            rec = {c: np.nan for c in FEATURE_COLUMNS}
            rec.update(liquidity_usd=float(x), token_age_min=float(k), price_usd=1.0)
            rec.update(strategy="momentum_fast", source="geckoterminal", flow_window="m5")
            rec.update(ts=float(m * 100 + k), mint=f"mint{m}", target=float(target))
            rows.append(rec)
    return pd.DataFrame(rows)


@unittest.skipUnless(ML_DEPS, "requires numpy and pandas (requirements-ml.txt)")
class TrainGateTests(unittest.TestCase):
    def run_train(self, data):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        with patch.object(T, "load_frame", return_value=data), \
             patch.object(T, "MIN_ROWS", 50), patch.object(T, "MIN_MINTS", 20):
            return T.train(db_path="unused", output_dir=directory.name)

    @requires_estimator
    def test_many_strategies_and_unseen_category_at_prediction(self):
        data = frame(n_mints=20)
        data["strategy"] = [f"arm-{i % 24}" for i in range(len(data))]
        columns = ["liquidity_usd"]
        model = T._fit_candidate(data, columns)
        sample = data.loc[:1, columns + CATEGORICAL_COLUMNS].copy()
        sample.loc[1, "strategy"] = "new-arm"
        predictions = model.predict(sample)
        self.assertEqual(predictions.shape, (2,))
        self.assertTrue(np.isfinite(predictions).all())

    @requires_estimator
    def test_real_signal_is_accepted_with_cv_evidence(self):
        report = self.run_train(frame(signal=True))
        self.assertLess(report["mae"], report["baseline_mae"])
        self.assertGreater(report["cv_mean_gain"], 0)
        self.assertGreater(report["cv_folds_won"] * 2, report["cv_folds"])
        self.assertFalse(report["auto_deploy"])

    @requires_estimator
    def test_pure_noise_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "did not beat baseline|no stable edge"):
            self.run_train(frame(signal=False, seed=3))

    @requires_estimator
    def test_empty_and_holdout_only_features_are_dropped_and_reported(self):
        data = frame()
        data.loc[data.ts >= 6400, "kol_count"] = 1.0
        report = self.run_train(data)
        self.assertNotIn("kol_count", report["features_used"])
        self.assertIn("kol_count", report["features_dropped_empty"])
        self.assertIn("liquidity_usd", report["features_used"])

    def test_train_requires_outcomes_available_before_holdout(self):
        data = frame()
        data["labelled_at"] = 9000
        with self.assertRaisesRegex(ValueError, "No training outcomes were available"):
            self.run_train(data)

    def test_grouped_folds_never_share_a_mint(self):
        data = frame()
        data.loc[len(data)] = data.iloc[0].to_dict() | {"ts": 8000}
        for fold_train, fold_test in T.grouped_time_folds(data, folds=4):
            self.assertFalse(set(fold_train.mint) & set(fold_test.mint))
            self.assertTrue(len(fold_test) > 0)
            self.assertLess(fold_train.ts.max(), fold_test.ts.min())

    def test_grouped_folds_respect_decision_label_and_cohort_boundaries(self):
        data = pd.DataFrame([
            ("a", 0, 1),
            ("b", 1, 4),
            ("a", 1, 2),  # Label exactly at the first test boundary.
            ("c", 2, 3),
            ("d", 2, 3),
            ("e", 2, 3),
            ("f", 3, 5),
            ("g", 4, 5),
            ("a", 6, 7),  # Follow-up decision for an early mint.
        ], columns=["mint", "ts", "labelled_at"])

        splits = list(T.grouped_time_folds(data, folds=2))

        self.assertEqual(len(splits), 2)
        self.assertEqual(list(splits[0][0].index), [0])
        self.assertTrue({"c", "d", "e"}.issubset(set(splits[0][1].mint)))
        for train_rows, test_rows in splits:
            self.assertFalse(set(train_rows.mint) & set(test_rows.mint))
            self.assertLess(train_rows.ts.max(), test_rows.ts.min())
            self.assertLess(train_rows.labelled_at.max(), test_rows.ts.min())


if __name__ == "__main__":
    unittest.main()
