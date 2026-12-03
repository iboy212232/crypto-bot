import tempfile
import unittest
from pathlib import Path

from ml.ml_base.autopsy import pool_condition
from ml.ml_base.store import (
    autopsy_summary,
    connect,
    record_decision,
    record_entry_audit,
    record_exit_audit,
)


FEATURES = {
    "liquidity_usd": 20000, "token_age_min": 20, "change_m5_pct": 8,
    "change_h1_pct": 18, "price_usd": 0.01, "buys": 10, "sells": 3,
    "buyers": 8, "sellers": 2, "buy_sell_ratio": 3.33,
    "smart_money_count": None, "kol_count": None, "rug_ratio": None,
    "bundler_rate": None, "holder_count": None, "strategy": "momentum_fast",
    "source": "geckoterminal", "flow_window": "m5",
}


class AutopsyTests(unittest.TestCase):
    def test_pool_condition_uses_only_available_decision_features(self):
        self.assertEqual(pool_condition(FEATURES), "uptrend")
        self.assertEqual(pool_condition({**FEATURES, "change_m5_pct": -8}), "pullback")
        self.assertEqual(pool_condition({**FEATURES, "change_m5_pct": -8,
                                         "change_h1_pct": -18}), "downtrend")
        self.assertEqual(pool_condition({**FEATURES, "change_h1_pct": None}), "unknown")

    def test_entry_and_exit_audits_are_linked_and_write_once(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            decision_id = record_decision("mint-1", FEATURES, db_path=db)
            record_entry_audit(decision_id, {"pool_condition": "uptrend", "risk_mult": 1.5}, db)
            record_exit_audit(decision_id, {"reason": "target", "net_return_pct": 8.2}, db)
            con = connect(db)
            try:
                row = con.execute(
                    "SELECT entry_json,exit_json FROM decision_audits WHERE decision_id=?",
                    (decision_id,),
                ).fetchone()
            finally:
                con.close()
            self.assertIn('"pool_condition": "uptrend"', row["entry_json"])
            self.assertIn('"net_return_pct": 8.2', row["exit_json"])
            summary = autopsy_summary(db)
            self.assertEqual(summary["closed_decisions"], 1)
            self.assertEqual(summary["by_pool_condition"]["uptrend"]["mean_net_return_pct"], 8.2)
            with self.assertRaises(ValueError):
                record_entry_audit(decision_id, {"pool_condition": "other"}, db)
            with self.assertRaises(ValueError):
                record_exit_audit(decision_id, {"reason": "duplicate"}, db)

    def test_audit_rejects_unknown_decisions_and_non_json_values(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            with self.assertRaises(ValueError):
                record_entry_audit("missing", {"value": float("nan")}, db)
            with self.assertRaises(ValueError):
                record_entry_audit("missing", {"value": 1}, db)


if __name__ == "__main__":
    unittest.main()
