import tempfile, unittest
from pathlib import Path

from ml.ml_base.store import connect, record_decision, record_entry_audit, record_exit_audit
from ml.ml_base.adaptive_strategy import compute_adaptive_ranking
from ml.ml_base.portfolio_allocator import allocate
from ml.ml_base.strategy_contract import default_manifests, load_default_manifests


FEATURES = {
    "liquidity_usd": 50000.0,
    "token_age_min": 30.0,
    "change_m5_pct": 5.0,
    "change_h1_pct": 10.0,
    "price_usd": 0.001,
    "buys": 100,
    "sells": 20,
    "buyers": 50,
    "sellers": 10,
    "buy_sell_ratio": 5.0,
    "smart_money_count": 0,
    "kol_count": 0,
    "rug_ratio": 0.0,
    "bundler_rate": 0.0,
    "holder_count": 100,
    "strategy": "momentum_fast",
    "source": "geckoterminal",
    "flow_window": "m5",
}


class TestIntegrationFlow(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "flow.sqlite3"

    def test_manifests_registered(self):
        load_default_manifests(register=True)
        from ml.ml_base.strategy_contract import list_manifests
        self.assertGreaterEqual(len(list_manifests()), 1)

    def test_full_paper_flow_record_and_performance(self):
        db = self.db
        # record a decision + audits
        did = record_decision("mint-1", FEATURES, db_path=db)
        record_entry_audit(did, {"strategy": "momentum_fast", "pool_condition": "uptrend",
                                "regime": "BULLISH", "risk_mult": 1.5}, db, regime="BULLISH")
        record_exit_audit(did, {"reason": "target", "net_return_pct": 8.2}, db)
        # adaptive ranking should run without error
        rec = compute_adaptive_ranking(db_path=db, regime="BULLISH", mode="PAPER_ADVISORY")
        self.assertIn("decision_type", rec)
        # allocator should handle empty gracefully
        w, r, status = allocate(rec.get("selected_strategies", []), performance=None)
        self.assertIn(status, ("OK", "WAIT", "NO_VALID"))

    def test_wait_does_not_allocate(self):
        w, r, status = allocate([])
        self.assertEqual(status, "WAIT")
        self.assertEqual(w, {})


if __name__ == "__main__":
    unittest.main()
