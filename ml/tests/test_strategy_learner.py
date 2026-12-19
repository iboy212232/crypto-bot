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
        self.assertEqual(sl.rollback(self.db), p2)
        self.assertEqual(sl.active_proposal(self.db)["id"], p1)

    def _mint(self, group):  # find a mint hashing into the wanted group
        for i in range(1000):
            if sl._is_control(f"M{i}", "a") == (group == "control"):
                return f"M{i}"

    def test_modes(self):
        for _ in range(3):  # step limit: 1.0 -> 0.75 -> 0.5 -> 0.25
            sl.propose(synth(), self.db, n_boot=300)
        m = self._mint("active")
        r = sl.decide(m, "a", 5000, 10, 5, 1.0, mode="shadow", db_path=self.db)
        self.assertEqual((r["mult"], r["group"]), (1.0, "shadow"))
        r = sl.decide(m, "a", 5000, 10, 5, 1.0, mode="active", db_path=self.db)
        self.assertEqual(r["group"], "active")
        self.assertLess(r["mult"], 1.0)
        self.assertFalse(r["veto"])
        r = sl.decide(m, "a", 5000, 10, 5, 1.0, mode="active", veto_enabled=True, db_path=self.db)
        self.assertTrue(r["veto"])
        r = sl.decide(m, "a", 5000, 10, 5, 1.0, mode="active", live=True, db_path=self.db)
        self.assertEqual((r["mult"], r["group"]), (1.0, "shadow"))   # never in live
        r = sl.decide(self._mint("control"), "a", 5000, 10, 5, 1.0, mode="active", db_path=self.db)
        self.assertEqual((r["mult"], r["group"]), (1.0, "control"))

    def test_label_and_report(self):
        sl.propose(synth(), self.db, n_boot=300)
        m = self._mint("active")
        sl.decide(m, "a", 5000, 10, 5, 1.0, mode="active", db_path=self.db)
        sl.attach_decision(m, "a", "dec1", self.db)
        sl.label_shadow(m, "a", -10.0, -10.0, self.db)
        rep = sl.shadow_report(self.db)
        self.assertEqual(rep["n"], 1)
        self.assertEqual(rep["groups"]["active"]["n"], 1)

    def test_decision_link_survives_reversed_close_and_rejection(self):
        for i in range(3):
            row = sl.decide("same", "a", 5000, 10, 5, db_path=self.db)
            if i < 2:
                self.assertTrue(sl.attach_decision("same", "a", str(i), self.db,
                                                   shadow_id=row["shadow_id"]))
        for decision in ("1", "0"):
            self.assertTrue(sl.label_shadow("same", "a", int(decision), 1, self.db, decision_id=decision))
            self.assertFalse(sl.label_shadow("same", "a", 999, 1, self.db, decision_id=decision))
        con = sl._con(self.db)
        try:
            self.assertEqual([tuple(r) for r in con.execute(
                "SELECT decision_id,pnl_usd FROM learner_shadow ORDER BY id")],
                [("0", 0), ("1", 1), (None, None)])
        finally:
            con.close()

    def test_neutral_proposal_keeps_base_allocation(self):
        con = sl._con(self.db)
        con.execute("INSERT INTO learner_proposals(status,mults_json) VALUES('PROPOSED','{}')")
        con.commit()
        con.close()
        for i, alloc in enumerate((0.5, 1.5)):
            row = sl.decide("m", "a", 5000, 10, 5, alloc, db_path=self.db)
            sl.attach_decision("m", "a", str(i), self.db, shadow_id=row["shadow_id"])
            sl.label_shadow("m", "a", 12, 1, self.db, decision_id=str(i))
        self.assertEqual(sl.shadow_report(self.db)["proposed_usd"], 24)
        row = sl.decide("m", "a", 5000, 10, 5, 1.5, db_path=self.db)
        sl.attach_decision("m", "a", "cap", self.db, shadow_id=row["shadow_id"],
                           actual_usd=100, proposed_usd=110)
        sl.label_shadow("m", "a", 10, 1, self.db, decision_id="cap")
        self.assertAlmostEqual(sl.shadow_report(self.db)["delta_usd"], 1)

    def test_guard_trips_and_falls_back(self):
        sl.propose(synth(), self.db, n_boot=300)
        for i in range(40):
            for grp, pct in (("active", -20.0), ("control", 0.0)):
                m = self._mint(grp) + str(i)
                con = sl._con(self.db)
                con.execute("INSERT INTO learner_shadow(proposal_id,mint,arm,grp,proposed_mult,applied_mult,pnl_usd,pnl_pct,veto)"
                            " VALUES(1,?,?,?,1.0,1.0,0,?,0)", (m, "a", grp, pct))
                con.commit(); con.close()
        self.assertTrue(sl.guard(self.db)["tripped"])
        self.assertIsNone(sl.active_proposal(self.db))

    def test_losses_are_penalised(self):
        # symmetric +10/-10 outcomes: without a penalty the cell would predict 0
        d = synth(edge=False).assign(pnl_pct=lambda f: np.where(np.arange(len(f)) % 2, 10.0, -10.0))
        self.assertLess(float(sl.predict(sl.fit(d), d.iloc[:1])[0]), -1.0)

    def test_wins_are_rewarded(self):
        d = synth(edge=False).assign(pnl_pct=lambda f: np.where(np.arange(len(f)) % 2, 10.0, -10.0))
        rewarded = float(sl.predict(sl.fit(d), d.iloc[:1])[0])
        old, sl.WIN_WEIGHT = sl.WIN_WEIGHT, 1.0
        try:
            plain = float(sl.predict(sl.fit(d), d.iloc[:1])[0])
        finally:
            sl.WIN_WEIGHT = old
        self.assertGreater(rewarded, plain)


if __name__ == "__main__":
    unittest.main()
