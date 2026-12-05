import unittest

from tools.paper_liquidity_report import evaluate


class PaperLiquidityReportTests(unittest.TestCase):
    def test_selects_on_past_resolved_positions_and_scores_fresh_mints(self):
        def trade(index, liquidity, pnl, **overrides):
            return dict(entry_ts=index, exit_ts=index + 0.1, mint=f"mint{index}",
                        arm="a", reason="stop", liquidity_usd=liquidity, pnl_usd=pnl,
                        **overrides)

        rows = [trade(i, 3_000 if i % 2 else 16_000, -10 if i % 2 else 2)
                for i in range(80)]
        rows[1]["exit_ts"] = 90
        rows[60]["mint"] = rows[0]["mint"]
        result = evaluate(rows)
        self.assertEqual(result["split_ts"], 56)
        self.assertEqual(result["selection_trades"], 55)
        self.assertEqual(result["holdout_trades"], 23)
        self.assertEqual(result["candidate_floor_usd"], 5_000)
        self.assertEqual(result["holdout"]["candidate"]["delta_vs_all_usd"], 120)
        self.assertFalse(result["holdout"]["sufficient_mints"])
