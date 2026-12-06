import unittest
from unittest.mock import patch

from jupiter_exec import Jupiter


class JupiterImpactTests(unittest.TestCase):
    def make_executor(self):
        executor = object.__new__(Jupiter)
        executor._cache = {}
        return executor

    def test_rejects_round_trip_with_excessive_price_impact(self):
        executor = self.make_executor()
        with (
            patch.object(executor, "quote", side_effect=[
                {"out_amount": 100_000_000, "impact_pct": 0.11, "router": "metis", "fee_bps": 10},
                {"out_amount": 990_000_000, "impact_pct": 0.0, "router": "metis", "fee_bps": 10},
            ]),
            patch("jupiter_exec.MAX_JUPITER_IMPACT_PCT", 10.0),
        ):
            result = executor.check_entry("mint", 1.0)

        self.assertFalse(result["ok"])
        self.assertIn("price impact", result["reason"])

    def test_unavailable_quote_is_retryable(self):
        executor = self.make_executor()
        with patch.object(executor, "quote", side_effect=RuntimeError("provider unavailable")):
            result = executor.check_entry("mint", 1.0)
        self.assertFalse(result["ok"])
        self.assertTrue(result["retryable"])

    def test_rejects_quote_without_price_impact(self):
        executor = self.make_executor()
        with (
            patch.object(executor, "quote", side_effect=[
                {"out_amount": 100_000_000, "impact_pct": None, "router": "metis", "fee_bps": 10},
                {"out_amount": 990_000_000, "impact_pct": 0.0, "router": "metis", "fee_bps": 10},
            ]),
            patch("jupiter_exec.MAX_JUPITER_IMPACT_PCT", 10.0),
        ):
            result = executor.check_entry("mint", 1.0)

        self.assertFalse(result["ok"])
        self.assertIn("brak price impact", result["reason"])


if __name__ == "__main__":
    unittest.main()
