import unittest

from ml.ml_base.features import features_from_pool


class FeatureTests(unittest.TestCase):
    def test_uses_available_decision_time_values_only(self):
        pool = {
            "liq": 12500, "age": 14, "pc_m5": 7.5, "pc_h1": 12,
            "price": 0.00001, "buys": 8, "sells": 4,
            "buyers": 7, "sellers": 3, "_source": "geckoterminal",
            "_flow_window": "m5", "_smart": None, "_kol": None,
            "_rug": None, "_bundler": None, "_holders": None,
        }
        result = features_from_pool("momentum_fast", pool)
        self.assertEqual(result["liquidity_usd"], 12500)
        self.assertEqual(result["buy_sell_ratio"], 2)
        self.assertEqual(result["source"], "geckoterminal")
        self.assertIsNone(result["smart_money_count"])
        self.assertNotIn("exit_reason", result)

    def test_does_not_infer_missing_24h_flow_as_zero_or_ratio(self):
        pool = {
            "liq": 9000, "age": 20, "pc_m5": 3, "pc_h1": 0,
            "price": 0.00002, "buys": 18, "sells": 0,
            "buyers": 11, "sellers": 0, "_source": "gmgn",
            "_flow_window": "24h", "_smart": 2, "_kol": 1,
            "_rug": 0.1, "_bundler": 0.2, "_holders": 43,
        }
        result = features_from_pool("buy_flow", pool)
        self.assertEqual(result["flow_window"], "24h")
        self.assertIsNone(result["buy_sell_ratio"])
        self.assertIsNone(result["change_h1_pct"])


if __name__ == "__main__":
    unittest.main()
