import tempfile, unittest
from pathlib import Path

from ml.ml_base.parameter_optimizer import (
    validate_params, propose_candidate, get_active_config, promote_candidate,
    rollback_config, grid_search,
)


class TestParameterOptimizer(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "opt.sqlite3"

    def test_validate_params_range(self):
        specs = [{"name": "tp", "min": 0.01, "max": 1.0, "step": 0.01}]
        ok, errs = validate_params(specs, {"tp": 0.10})
        self.assertTrue(ok, errs)
        ok, errs = validate_params(specs, {"tp": 2.0})
        self.assertFalse(ok)
        ok, errs = validate_params(specs, {"tp": 0.0})
        self.assertFalse(ok)
        ok, errs = validate_params(specs, {"foo": 1.0})
        self.assertFalse(ok)
        ok, errs = validate_params(specs, {})
        self.assertFalse(ok)

    def test_candidate_lifecycle(self):
        vid = propose_candidate("arm1", {"tp": 0.12}, db_path=self.db, reason="test")
        self.assertTrue(vid)
        # not active yet
        self.assertIsNone(get_active_config("arm1", db_path=self.db))
        # promote
        ok = promote_candidate(vid, db_path=self.db)
        self.assertTrue(ok)
        active = get_active_config("arm1", db_path=self.db)
        self.assertIsNotNone(active)
        self.assertEqual(active["params"], {"tp": 0.12})
        # propose + promote second
        vid2 = propose_candidate("arm1", {"tp": 0.15}, db_path=self.db, parent_version_id=vid)
        promote_candidate(vid2, db_path=self.db)
        active2 = get_active_config("arm1", db_path=self.db)
        self.assertEqual(active2["params"], {"tp": 0.15})
        # rollback
        rb = rollback_config("arm1", db_path=self.db)
        self.assertIsNotNone(rb)
        self.assertEqual(rb["params"], {"tp": 0.12})

    def test_promote_rejected_candidate_fails(self):
        # unknown version
        ok = promote_candidate("nope", db_path=self.db)
        self.assertFalse(ok)

    def test_grid_search(self):
        space = {"tp": (0.1, 0.3, 0.1), "sl": [0.05, 0.10]}
        res = grid_search(space, score_fn=lambda p: p["tp"] - p["sl"], max_candidates=100)
        self.assertGreater(len(res), 0)
        # sorted desc by score
        scores = [s for _, s in res if s is not None]
        self.assertEqual(scores, sorted(scores, reverse=True))
        # best has highest tp
        self.assertAlmostEqual(res[0][0]["tp"], 0.3, places=6)


if __name__ == "__main__":
    unittest.main()
