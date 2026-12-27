import unittest

from tools import ai_shadow_report as r


def v(mint, action, ts=100.0):
    return dict(ts=ts, mint=mint, latency_s=1.0, verdict=dict(action=action))


def t(mint, pct, entry_ts=200.0):
    return dict(mint=mint, entry_ts=entry_ts, pnl_pct=pct, pnl_usd=pct)


class ReportTest(unittest.TestCase):
    def test_groups_by_first_verdict_and_ignores_trades_before_it(self):
        verdicts = [v("A", "allow"), v("B", "deny"), dict(ts=1, mint="C", latency_s=2, verdict=None, error="429")]
        trades = [t("A", 10), t("B", -20), t("B", -10), t("A", 99, entry_ts=50.0), t("Z", 5)]
        s = r.build(verdicts, trades)
        self.assertEqual((s["allow"]["n"], s["deny"]["n"]), (1, 2))
        self.assertAlmostEqual(s["deny"]["mean_pct"], -15)
        self.assertEqual(s["errors"], 1)

    def test_small_sample_is_not_a_verdict(self):
        s = r.build([v("A", "allow")], [t("A", 5)])
        self.assertIn("TOO LITTLE DATA", r.verdict_text(s))

    def test_empty(self):
        s = r.build([], [])
        self.assertIsNone(s["allow"]["mean_pct"])


if __name__ == "__main__":
    unittest.main()
