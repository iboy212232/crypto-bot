import unittest
from unittest.mock import patch

import dex_bot


class HolderFeatureTests(unittest.TestCase):
    def setUp(self):
        self.engine = dex_bot.Engine(persist=False, now=lambda: 1000.0)

    def test_holders_come_from_rugcheck_total_and_are_cached(self):
        with patch.object(dex_bot, "get_json", return_value={"totalHolders": 556}) as get:
            self.assertEqual(self.engine._holders_for("mintA"), 556)
            self.assertEqual(self.engine._holders_for("mintA"), 556)
        self.assertEqual(get.call_count, 1)

    def test_missing_or_bad_answer_is_none_not_zero(self):
        for answer in (None, {}, {"totalHolders": "x"}, {"totalHolders": -3}):
            with self.subTest(answer=answer), patch.object(dex_bot, "get_json", return_value=answer):
                self.assertIsNone(self.engine._holders_for("mint-" + str(answer)))

    def test_no_mint_means_no_request(self):
        with patch.object(dex_bot, "get_json") as get:
            self.assertIsNone(self.engine._holders_for(None))
        get.assert_not_called()

    def test_decision_features_carry_holder_count(self):
        pos = {"arm": "momentum_fast", "mint": "mintB"}
        pool = {"mint": "mintB", "liq": 20000, "age": 15, "pc_m5": 3, "pc_h1": 4,
                "price": 0.1, "buys": 5, "sells": 2, "buyers": 4, "sellers": 2,
                "_source": "geckoterminal", "_flow_window": "m5"}
        with patch.object(dex_bot, "get_json", return_value={"totalHolders": 321}), \
             patch.object(dex_bot, "record_decision", return_value="d1") as rec, \
             patch.object(dex_bot, "record_entry_audit"), \
             patch("ml.ml_base.shadow.on_paper_decision"), \
             patch.object(dex_bot, "record_strategy_signal"),              patch.object(dex_bot.token_intel, "record_intel") as intel:
            self.engine._record_ml_decision(pos, pool)
        self.assertEqual(rec.call_args.args[1]["holder_count"], 321)
        self.assertEqual(intel.call_args.args[2]["holders"], 321)


if __name__ == "__main__":
    unittest.main()
