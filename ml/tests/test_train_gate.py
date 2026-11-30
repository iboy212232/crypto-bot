"""Bramka treningu: model przechodzi tylko przy realnej przewadze nad medianą."""

import unittest
from unittest.mock import patch

try:
    import numpy as np
    import pandas as pd
except ImportError:  # obraz produkcyjny nie ma zależności ML
    np = pd = None

from ml.ml_base import train as T
from ml.ml_base.schema import CATEGORICAL_COLUMNS, FEATURE_COLUMNS

ML_DEPS = np is not None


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


@unittest.skipUnless(ML_DEPS, "wymaga numpy i pandas (requirements-ml.txt)")
class TrainGateTests(unittest.TestCase):
    def run_train(self, data):
        import tempfile
        with patch.object(T, "load_frame", return_value=data), \
             patch.object(T, "MIN_ROWS", 50), patch.object(T, "MIN_MINTS", 20):
            return T.train(db_path="unused", output_dir=tempfile.mkdtemp())

    def test_real_signal_is_accepted_with_cv_evidence(self):
        report = self.run_train(frame(signal=True))
        self.assertLess(report["mae"], report["baseline_mae"])
        self.assertGreater(report["cv_mean_gain"], 0)
        self.assertGreater(report["cv_folds_won"] * 2, report["cv_folds"])
        self.assertFalse(report["auto_deploy"])

    def test_pure_noise_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "did not beat baseline|no stable edge"):
            self.run_train(frame(signal=False, seed=3))

    def test_empty_features_are_dropped_and_reported(self):
        data = frame()
        report = self.run_train(data)
        self.assertNotIn("kol_count", report["features_used"])
        self.assertIn("kol_count", report["features_dropped_empty"])
        self.assertIn("liquidity_usd", report["features_used"])

    def test_grouped_folds_never_share_a_mint(self):
        data = frame()
        for fold_train, fold_test in T.grouped_time_folds(data, folds=4):
            self.assertFalse(set(fold_train.mint) & set(fold_test.mint))
            self.assertTrue(len(fold_test) > 0)


if __name__ == "__main__":
    unittest.main()
