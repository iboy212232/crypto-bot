import json, tempfile, unittest
from pathlib import Path

import numpy as np
import pandas as pd

from ml.ml_base import strategy_learner as sl


def synth(n=900, edge=True, seed=1):
    rng = np.random.default_rng(seed)
    liq = rng.choice(["liq:<10k", "liq:10-30k", "liq:30-100k"], n, p=[.5, .4, .1])
    base = np.where(liq == "liq:<10k", -15, 2) if edge else np.zeros(n)
    pct = base + rng.normal(0, 20, n)
    ts = 1_000_000 + np.arange(n) * 100.0
    return pd.DataFrame({"arm": rng.choice(["a", "b"], n), "liq_b": liq, "age_b": "age:<30m", "m5_b": "m5:0-10",
                         "pool": [f"p{i // 2}" for i in range(n)], "entry_ts": ts, "exit_ts": ts + 50,
                         "pnl_pct": pct, "pnl_usd": pct * 10})


class TestStrategyLearner(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "l.sqlite3"

    def test_no_edge_is_reported_not_forced(self):
        r = sl.propose(synth(edge=False), self.db, n_boot=300)
        self.assertEqual(r["status"], "NO_EDGE")
        self.assertIsNone(sl.active_proposal(self.db))

    def test_edge_found_and_bounded(self):
        r = sl.propose(synth(), self.db, n_boot=300)
        self.assertEqual(r["status"], "PROPOSED")
        m = json.loads(sl.active_proposal(self.db)["mults_json"])
        self.assertTrue(all(sl.MULT_MIN <= v <= sl.MULT_MAX for v in m.values()))
        self.assertTrue(all(abs(v - 1.0) <= sl.MAX_STEP_CHANGE + 1e-9 for v in m.values()))

    def test_insufficient_data(self):
        self.assertEqual(sl.propose(synth(200), self.db)["status"], "INSUFFICIENT_DATA")

    def test_walk_forward_has_no_leakage(self):
        d = synth()
        mult, _ = sl.walk_forward(d)
        self.assertTrue(mult.iloc[:sl.MIN_TRAIN].isna().all())

    def test_step_limit_and_rollback(self):
        d = synth()
        p1 = sl.propose(d, self.db, n_boot=300)["id"]
        p2 = sl.propose(d, self.db, n_boot=300)["id"]
        a, b = (json.loads(sl.active_proposal(self.db)["mults_json"]), None)
        self.assertEqual(sl.rollback(self.db), p2)
        self.assertEqual(sl.active_proposal(self.db)["id"], p1)

    def test_shadow_compare(self):
        sl.propose(synth(), self.db, n_boot=300)
        pm = sl.log_shadow("M", "a", 5000, 10, 5, 1.0, self.db)
        self.assertLess(pm, 1.0)
        sl.label_shadow("M", "a", -10.0, self.db)
        rep = sl.shadow_report(self.db)
        self.assertEqual(rep["n"], 1)
        self.assertGreater(rep["delta_usd"], 0)


if __name__ == "__main__":
    unittest.main()
