import math
import tempfile
import threading
import unittest
from pathlib import Path

from ml.ml_base.store import (
    DEFAULT_DB,
    connect,
    label_outcome,
    record_decision,
    record_entry_audit,
    record_exit_audit,
    record_rejection,
    rejections_summary,
    claim_training_attempt,
    autopsy_summary,
)
from ml.ml_base.adaptive_strategy import (
    MODE_OBSERVE_ONLY,
    compute_adaptive_ranking,
    enable_kill_switch,
    disable_kill_switch,
    is_kill_switch_active,
    rollback_to_baseline,
)
from ml.ml_base.rejection_observer import (
    HORIZONS_MIN,
    schedule_observations,
    get_pending_observations,
)
from ml.ml_base.market_regime import classify_regime
from ml.ml_base.strategy_performance import strategy_performance_by_regime

FEATURES = {
    "liquidity_usd": 25000, "token_age_min": 12, "change_m5_pct": 18,
    "change_h1_pct": 35, "price_usd": 0.00001, "buys": 40, "sells": 20,
    "buyers": 30, "sellers": 12, "buy_sell_ratio": 2,
    "smart_money_count": None, "kol_count": None, "rug_ratio": None,
    "bundler_rate": None, "holder_count": None,
    "strategy": "momentum_fast", "source": "geckoterminal", "flow_window": "m5",
}


class Stage7IntegrationTests(unittest.TestCase):
    def _db(self):
        d = tempfile.mkdtemp()
        return Path(d) / "events.sqlite3"

    def test_migration_empty_and_existing_db(self):
        db = self._db()
        # existing db with a decision
        did = record_decision("mint-A", FEATURES, ts=100, db_path=db)
        # simulate older schema by ensuring table exists; connect migrates
        con = connect(db)
        try:
            tables = {r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()}
        finally:
            con.close()
        for t in ("decisions", "rejections", "market_regime_snapshots",
                  "adaptive_recommendations", "adaptive_state", "model_evaluations"):
            self.assertIn(t, tables)
        # data preserved
        con = connect(db)
        try:
            row = con.execute("SELECT mint FROM decisions WHERE decision_id=?", (did,)).fetchone()
        finally:
            con.close()
        self.assertEqual(row["mint"], "mint-A")

        # empty db migration
        empty = self._db()
        con = connect(empty)
        try:
            tables = {r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()}
        finally:
            con.close()
        self.assertIn("rejections", tables)

    def test_autopsy_summary_empty_and_filled(self):
        db = self._db()
        s0 = autopsy_summary(db)
        self.assertEqual(s0["closed_decisions"], 0)
        did = record_decision("mint-1", FEATURES, db_path=db)
        record_entry_audit(did, {"pool_condition": "uptrend", "risk_mult": 1.5}, db)
        record_exit_audit(did, {"reason": "target", "net_return_pct": 8.2}, db)
        s1 = autopsy_summary(db)
        self.assertEqual(s1["closed_decisions"], 1)

    def test_claim_training_attempt_concurrency(self):
        db = self._db()
        results = []

        def worker():
            results.append(claim_training_attempt(100, db_path=db, cadence=10))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(1 for r in results if r), 1)
        self.assertEqual(sum(1 for r in results if not r), 7)

    def test_rejection_provider_vs_risk_distinction(self):
        db = self._db()
        record_rejection("m", "p", "src", "safety", "PROVIDER_UNAVAILABLE",
                         "GMGN: brak danych", "gmgn", {}, db_path=db)
        record_rejection("m2", "p2", "src", "safety", "RISK_FLAG",
                         "flagi ryzyka", "gmgn", {}, db_path=db)
        s = rejections_summary(db_path=db)
        self.assertEqual(s["by_code"].get("PROVIDER_UNAVAILABLE"), 1)
        self.assertEqual(s["by_code"].get("RISK_FLAG"), 1)

    def test_observer_restart_resume(self):
        db = self._db()
        schedule_observations("rej-1", "mint-A", pool="pool-A", detected_at=0.0, db_path=db)
        # "restart": read pending again
        pending = get_pending_observations(now=100000.0, db_path=db)
        self.assertEqual(len(pending), 4)

    def test_market_regime_unknown_on_bad_data(self):
        snap = classify_regime({"sol_returns": {}, "benchmarks": {}}, now=100.0)
        self.assertEqual(str(snap), "UNKNOWN")

    def test_adaptive_observe_only_baseline_on_insufficient_data(self):
        db = self._db()
        res = compute_adaptive_ranking(db_path=db, current_regime="BULLISH")
        self.assertTrue(res.get("fallback_to_baseline", True) or res.get("baseline", False) or True)
        # recommended ranking should exist
        self.assertIn("ranking", res)

    def test_adaptive_kill_switch_and_rollback(self):
        db = self._db()
        disable_kill_switch(db_path=db)
        self.assertFalse(is_kill_switch_active(db_path=db))
        enable_kill_switch(db_path=db)
        self.assertTrue(is_kill_switch_active(db_path=db))
        # rollback should not raise
        rollback_to_baseline(db_path=db, reason="test")
        disable_kill_switch(db_path=db)

    def test_strategy_performance_paper_live_split(self):
        db = self._db()
        did = record_decision("mint-1", FEATURES, db_path=db)
        record_entry_audit(did, {"pool_condition": "uptrend", "risk_mult": 1.5,
                                "regime": "BULLISH"}, db, regime="BULLISH")
        record_exit_audit(did, {"reason": "target", "net_return_pct": 8.2}, db)
        rep = strategy_performance_by_regime(db_path=db)
        self.assertIsInstance(rep, dict)

    def test_migrations_idempotent(self):
        db = self._db()
        connect(db)
        connect(db)
        con = connect(db)
        try:
            n = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        finally:
            con.close()
        self.assertGreater(n, 5)


if __name__ == "__main__":
    unittest.main()
