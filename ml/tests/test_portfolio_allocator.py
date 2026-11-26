import unittest

from ml.ml_base.portfolio_allocator import allocate


class TestPortfolioAllocator(unittest.TestCase):
    def test_wait_on_empty_selection(self):
        w, r, status = allocate([])
        self.assertEqual(status, "WAIT")
        self.assertEqual(w, {})

    def test_basic_allocation_sums_to_budget(self):
        perf = {"by_strategy": {
            "a": {"trades": 10, "mean_net_return_pct": 5.0, "std": 2.0},
            "b": {"trades": 8, "mean_net_return_pct": 2.0, "std": 1.0},
        }}
        w, r, status = allocate(["a", "b"], performance=perf, budget=1.0)
        self.assertEqual(status, "OK")
        self.assertAlmostEqual(sum(w.values()), 1.0, places=6)
        self.assertGreater(w["a"], w["b"])

    def test_min_max_constraints(self):
        perf = {"by_strategy": {
            "a": {"trades": 10, "mean_net_return_pct": 100.0, "std": 1.0},
            "b": {"trades": 10, "mean_net_return_pct": 1.0, "std": 1.0},
        }}
        w, r, status = allocate(["a", "b"], performance=perf, budget=1.0,
                                min_weight=0.1, max_weight=0.9)
        for s, val in w.items():
            self.assertGreaterEqual(val, 0.1 - 1e-9)
            self.assertLessEqual(val, 0.9 + 1e-9)
        self.assertAlmostEqual(sum(w.values()), 1.0, places=6)

    def test_high_correlation_reduces(self):
        perf = {"by_strategy": {
            "a": {"trades": 10, "mean_net_return_pct": 5.0, "std": 1.0},
            "b": {"trades": 10, "mean_net_return_pct": 5.0, "std": 1.0},
        }}
        corr = {"a": {"b": 0.95}}
        w1, _, _ = allocate(["a", "b"], performance=perf, budget=1.0)
        w2, _, _ = allocate(["a", "b"], performance=perf, budget=1.0, correlation=corr)
        # with correlation, weights should differ (one reduced)
        self.assertNotEqual(w1, w2)

    def test_no_data_fails_closed(self):
        w, r, status = allocate(["a", "b"], performance={}, budget=1.0)
        self.assertEqual(status, "WAIT")
        self.assertEqual(w, {})

    def test_hard_max_cap_is_never_broken(self):
        perf = {"by_strategy": {
            "a": {"trades": 20, "mean_net_return_pct": 20.0, "std": 1.0},
            "b": {"trades": 20, "mean_net_return_pct": 1.0, "std": 1.0},
        }}
        weights, _, status = allocate(["a", "b"], performance=perf,
                                      budget=1.0, min_weight=0.0, max_weight=0.6)
        self.assertEqual(status, "OK")
        self.assertLessEqual(weights["a"], 0.6 + 1e-9)
        self.assertAlmostEqual(sum(weights.values()), 1.0, places=6)

    def test_single_strategy_keeps_unused_budget_in_cash(self):
        perf = {"by_strategy": {"a": {"trades": 20, "mean_net_return_pct": 5.0, "std": 1.0}}}
        weights, _, status = allocate(["a"], performance=perf, budget=1.0,
                                      min_weight=0.0, max_weight=0.6)
        self.assertEqual(status, "OK")
        self.assertAlmostEqual(weights["a"], 0.6, places=6)


if __name__ == "__main__":
    unittest.main()
