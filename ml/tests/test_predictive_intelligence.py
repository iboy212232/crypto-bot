import tempfile, unittest
from pathlib import Path

from ml.ml_base.predict import predict_candidate, latest_candidate, latest_classifier
from ml.ml_base.shadow import on_paper_decision
from ml.ml_base.store import record_decision, record_shadow_prediction, shadow_metrics, connect


class TestPredictiveIntelligence(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "pi.sqlite3"
        self.model_dir = Path(tempfile.mkdtemp()) / "models"
        self.model_dir.mkdir()

    def test_predict_output_contract(self):
        # No model -> latest_candidate None
        self.assertIsNone(latest_candidate(self.model_dir))

    def test_shadow_prediction_lineage_requires_model(self):
        # Without a model, on_paper_decision returns None and records nothing
        did = record_decision("mint-1", {
            "liquidity_usd": 1.0, "token_age_min": 1.0, "change_m5_pct": 1.0,
            "change_h1_pct": 1.0, "price_usd": 1.0, "buys": 1, "sells": 1,
            "buyers": 1, "sellers": 1, "buy_sell_ratio": 1.0,
            "smart_money_count": 0, "kol_count": 0, "rug_ratio": 0.0,
            "bundler_rate": 0.0, "holder_count": 1, "strategy": "a",
            "source": "g", "flow_window": "m5",
        }, db_path=self.db)
        res = on_paper_decision(did, {
            "liquidity_usd": 1.0, "token_age_min": 1.0, "change_m5_pct": 1.0,
            "change_h1_pct": 1.0, "price_usd": 1.0, "buys": 1, "sells": 1,
            "buyers": 1, "sellers": 1, "buy_sell_ratio": 1.0,
            "smart_money_count": 0, "kol_count": 0, "rug_ratio": 0.0,
            "bundler_rate": 0.0, "holder_count": 1, "strategy": "a",
            "source": "g", "flow_window": "m5",
        }, db_path=self.db, model_dir=self.model_dir)
        self.assertIsNone(res)
        con = connect(self.db)
        try:
            n = con.execute("SELECT COUNT(*) FROM shadow_predictions").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(n, 0)

    def test_shadow_metrics_empty(self):
        m = shadow_metrics(self.db)
        self.assertIn("predictions", m)
        self.assertEqual(m["predictions"], 0)

    def test_latest_classifier_none(self):
        self.assertIsNone(latest_classifier(self.model_dir))


if __name__ == "__main__":
    unittest.main()
