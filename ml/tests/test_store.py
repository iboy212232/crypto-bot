import math
import tempfile
import unittest
from pathlib import Path

from ml.ml_base.store import (
    connect, label_outcome, record_decision, record_shadow_prediction,
    shadow_metrics,
)

FEATURES = {
    "liquidity_usd": 25000, "token_age_min": 12, "change_m5_pct": 18,
    "change_h1_pct": 35, "price_usd": 0.00001, "buys": 40, "sells": 20,
    "buyers": 30, "sellers": 12, "buy_sell_ratio": 2,
    "smart_money_count": None, "kol_count": None, "rug_ratio": None,
    "bundler_rate": None, "holder_count": None,
    "strategy": "momentum_fast", "source": "geckoterminal", "flow_window": "m5",
}


class StoreTests(unittest.TestCase):
    def test_capture_and_label_once(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            decision_id = record_decision("mint-A", FEATURES, ts=100, db_path=db)
            label_outcome(decision_id, -4.5, "stop", labelled_at=200, db_path=db)
            con = connect(db)
            try:
                row = con.execute(
                    "SELECT mint,net_return_pct FROM decisions WHERE decision_id=?",
                    (decision_id,),
                ).fetchone()
            finally:
                con.close()
            self.assertEqual(row["mint"], "mint-A")
            self.assertEqual(row["net_return_pct"], -4.5)
            with self.assertRaises(ValueError):
                label_outcome(decision_id, 2, "target", db_path=db)

    def test_missing_feature_rejected(self):
        with self.assertRaises(ValueError):
            record_decision("mint-B", {"strategy": "momentum_fast"})

    def test_non_finite_feature_rejected(self):
        bad_features = dict(FEATURES, liquidity_usd=math.inf)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            with self.assertRaises(ValueError):
                record_decision(
                    "mint-C", bad_features,
                    db_path=Path(directory) / "events.sqlite3",
                )

    def test_shadow_prediction_is_linked_and_metrics_wait_for_label(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            decision_id = record_decision("mint-A", FEATURES, ts=100, db_path=db)
            record_shadow_prediction(decision_id, "candidate-A", -2.0, db_path=db)
            before = shadow_metrics(db)
            self.assertEqual(before["predictions"], 1)
            self.assertEqual(before["labeled_predictions"], 0)
            self.assertIsNone(before["mae"])
            label_outcome(decision_id, -4.5, "stop", labelled_at=200, db_path=db)
            after = shadow_metrics(db)
            self.assertEqual(after["labeled_predictions"], 1)
            self.assertEqual(after["mae"], 2.5)
            self.assertEqual(after["by_candidate"]["candidate-A"]["mae"], 2.5)

    def test_shadow_prediction_rejects_unknown_duplicate_and_nonfinite(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            decision_id = record_decision("mint-A", FEATURES, db_path=db)
            with self.assertRaisesRegex(ValueError, "Unknown decision"):
                record_shadow_prediction("unknown", "candidate-A", 0, db_path=db)
            with self.assertRaisesRegex(ValueError, "finite"):
                record_shadow_prediction(decision_id, "candidate-A", math.inf, db_path=db)
            record_shadow_prediction(decision_id, "candidate-A", 0, db_path=db)
            with self.assertRaisesRegex(ValueError, "already exists"):
                record_shadow_prediction(decision_id, "candidate-B", 0, db_path=db)


if __name__ == "__main__":
    unittest.main()
