import math
import tempfile
import unittest
from pathlib import Path

from ml.ml_base.store import connect, label_outcome, record_decision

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
        with tempfile.TemporaryDirectory() as directory:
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
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                record_decision(
                    "mint-C", bad_features,
                    db_path=Path(directory) / "events.sqlite3",
                )


if __name__ == "__main__":
    unittest.main()
