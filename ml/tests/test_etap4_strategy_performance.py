import tempfile, unittest
from pathlib import Path

from ml.ml_base.adaptive_strategy import (
    compute_adaptive_ranking, record_recommendation, record_switch, switch_allowed,
)
from ml.ml_base.store import connect, record_decision, record_entry_audit, record_exit_audit
from ml.ml_base.strategy_performance import strategy_performance_by_regime, regime_coverage

FEATURES = {
    "liquidity_usd": 50000.0, "token_age_min": 30.0, "change_m5_pct": 5.0,
    "change_h1_pct": 10.0, "price_usd": 0.001, "buys": 100, "sells": 20,
    "buyers": 50, "sellers": 10, "buy_sell_ratio": 5.0, "smart_money_count": 0,
    "kol_count": 0, "rug_ratio": 0.0, "bundler_rate": 0.0, "holder_count": 100,
    "strategy": "momentum_fast", "source": "geckoterminal", "flow_window": "m5",
}


class TestEtap4StrategyPerformance(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "sp.sqlite3"

    def _add(self, strategy, regime, net, mode="PAPER"):
        did = record_decision("mint-1", {**FEATURES, "strategy": strategy}, db_path=self.db)
        record_entry_audit(did, {"strategy": strategy, "regime": regime}, self.db, regime=regime, mode=mode)
        record_exit_audit(did, {"reason": "target", "net_return_pct": net}, self.db)
        return did

    def test_grouping_multi_strategy_multi_regime(self):
        self._add("a", "BULLISH", 5.0)
        self._add("a", "BEARISH", -2.0)
        self._add("b", "BULLISH", 3.0)
        rep = strategy_performance_by_regime(db_path=self.db)
        self.assertIn("a", rep["by_strategy_regime"])
        self.assertIn("BULLISH", rep["by_strategy_regime"]["a"])
        self.assertIn("BEARISH", rep["by_strategy_regime"]["a"])
        # reverse direction
        self.assertIn("BULLISH", rep["by_regime_strategy"])
        self.assertIn("a", rep["by_regime_strategy"]["BULLISH"])

    def test_adaptive_ranking_excludes_regime_totals_even_during_cooldown(self):
        self._add("a", "BULLISH", 5.0)
        self._add("a", "BEARISH", -2.0)
        self._add("b", "BULLISH", 3.0)
        previous = {
            "regime": "BULLISH",
            "timestamp": 100,
            "ranking": ["BULLISH", "a", "b"],
            "baseline_ranking": ["BEARISH", "a", "b"],
        }
        record_recommendation(previous, db_path=self.db)

        result = compute_adaptive_ranking(
            regime="BULLISH", db_path=self.db, now=101, cooldown_sec=60,
            min_trades=1, min_mints=1, min_strategies=1, persist=False,
        )

        self.assertEqual(result["ranking"], ["a", "b"])
        self.assertEqual(result["baseline_ranking"], ["a", "b"])
        self.assertEqual(set(result["input_stats"]["strategies"]), {"a", "b"})

    def test_switch_limit_cannot_restore_an_invalid_ranking(self):
        self._add("a", "BULLISH", 5.0)
        self._add("b", "BULLISH", 3.0)
        for _ in range(3):
            record_switch(db_path=self.db)
        self.assertFalse(switch_allowed(db_path=self.db))

        for previous, expected in ((["BULLISH", "b", "a"], ["a", "b"]),
                                   (["b", "a"], ["b", "a"])):
            with self.subTest(previous=previous):
                record_recommendation({
                    "regime": "BULLISH", "ranking": previous, "baseline_ranking": ["a", "b"],
                }, db_path=self.db)
                result = compute_adaptive_ranking(
                    regime="BULLISH", db_path=self.db, cooldown_sec=0, hysteresis=0,
                    min_trades=1, min_mints=1, min_strategies=1, persist=False,
                )
                self.assertEqual(result["ranking"], expected)

    def test_empty_strategy_report_does_not_restore_the_stored_baseline(self):
        record_recommendation({
            "regime": "BULLISH", "ranking": ["BULLISH", "a"], "baseline_ranking": ["BULLISH", "a"],
        }, db_path=self.db)

        result = compute_adaptive_ranking(regime="BULLISH", db_path=self.db, persist=False)

        self.assertEqual(result["ranking"], [])
        self.assertEqual(result["baseline_ranking"], [])

    def test_metrics_known_values(self):
        self._add("a", "BULLISH", 10.0)
        self._add("a", "BULLISH", -4.0)
        rep = strategy_performance_by_regime(db_path=self.db, min_sample=1)
        m = rep["by_strategy_regime"]["a"]["BULLISH"]
        self.assertEqual(m["trades"], 2)
        self.assertAlmostEqual(m["mean_net_return_pct"], 3.0, places=6)
        self.assertAlmostEqual(m["avg_win_pct"], 10.0, places=6)
        self.assertAlmostEqual(m["avg_loss_pct"], -4.0, places=6)
        self.assertAlmostEqual(m["profit_factor"], 10.0 / 4.0, places=6)
        self.assertIsNotNone(m["expectancy"])

    def test_paper_live_split(self):
        self._add("a", "BULLISH", 5.0, mode="PAPER")
        self._add("a", "BULLISH", 7.0, mode="LIVE")
        rep = strategy_performance_by_regime(db_path=self.db)
        # paper and live separate
        self.assertIn("PAPER", rep["by_mode"])
        self.assertIn("LIVE", rep["by_mode"])
        paper_a = rep["paper"].get("a", {}).get("BULLISH", {})
        live_a = rep["live"].get("a", {}).get("BULLISH", {})
        self.assertEqual(paper_a.get("trades"), 1)
        self.assertEqual(live_a.get("trades"), 1)

    def test_small_sample_flag(self):
        self._add("a", "BULLISH", 5.0)
        rep = strategy_performance_by_regime(db_path=self.db, min_sample=5)
        m = rep["by_strategy_regime"]["a"]["BULLISH"]
        self.assertTrue(m.get("small_sample") or m.get("small_sample_warning"))

    def test_not_recorded_vs_unknown(self):
        # NOT_RECORDED: entry audit without regime
        did = record_decision("mint-1", {**FEATURES, "strategy": "a"}, db_path=self.db)
        record_entry_audit(did, {"strategy": "a", "pool_condition": "uptrend"}, self.db)
        record_exit_audit(did, {"reason": "target", "net_return_pct": 1.0}, self.db)
        # UNKNOWN: explicit regime
        self._add("a", "UNKNOWN", 2.0)
        rep = strategy_performance_by_regime(db_path=self.db)
        regimes = rep["regimes"]
        self.assertIn("NOT_RECORDED", regimes)
        self.assertIn("UNKNOWN", regimes)

    def test_no_results_no_division_by_zero(self):
        rep = strategy_performance_by_regime(db_path=self.db)
        self.assertEqual(rep["total"], 0)
        cov = regime_coverage(db_path=self.db)
        self.assertEqual(cov.get("total_audits", 0), 0)

    def test_coverage(self):
        self._add("a", "BULLISH", 5.0)
        did = record_decision("mint-1", {**FEATURES, "strategy": "a"}, db_path=self.db)
        record_entry_audit(did, {"strategy": "a"}, self.db)
        record_exit_audit(did, {"reason": "target", "net_return_pct": 1.0}, self.db)
        cov = regime_coverage(db_path=self.db)
        self.assertEqual(cov["total_audits"], 2)
        self.assertEqual(cov["with_regime"], 1)
        self.assertEqual(cov["not_recorded_count"], 1)

    def test_unknown_not_converted(self):
        self._add("a", "UNKNOWN", 2.0)
        rep = strategy_performance_by_regime(db_path=self.db)
        self.assertIn("UNKNOWN", rep["regimes"])
        self.assertNotIn("NOT_RECORDED", rep["regimes"])


if __name__ == "__main__":
    unittest.main()
