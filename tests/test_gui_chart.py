"""The position chart in the dashboard: exit levels, the OHLCV cache limit and the chart library file."""
import unittest
from unittest.mock import patch

from gui import app as gui_app

ARMS = {"momentum_fast": dict(tp=0.10, trail=0.05, sl=0.10)}


class ExitLevelsTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(gui_app, "_ARM_PARAMS", ARMS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_tp_and_sl_from_ref_trailing_inactive_below_tp(self):
        lv = gui_app.exit_levels("momentum_fast", 2.0, peak=2.1)
        self.assertAlmostEqual(lv["tp"], 2.2)
        self.assertAlmostEqual(lv["sl"], 1.8)
        self.assertIsNone(lv["trail_stop"])

    def test_trailing_stop_follows_peak_once_tp_reached(self):
        lv = gui_app.exit_levels("momentum_fast", 2.0, peak=2.5)
        self.assertAlmostEqual(lv["trail_stop"], 2.375)

    def test_unknown_arm_or_bad_ref_gives_none(self):
        self.assertIsNone(gui_app.exit_levels("nope", 2.0))
        self.assertIsNone(gui_app.exit_levels("momentum_fast", 0))
        self.assertIsNone(gui_app.exit_levels("momentum_fast", "x"))

    def test_experimental_target_uses_the_stored_override(self):
        levels = gui_app.exit_levels("momentum_fast", 2.0, peak=2.4, take_profit=0.25)
        self.assertAlmostEqual(levels["tp"], 2.5)
        self.assertAlmostEqual(levels["sl"], 1.8)
        self.assertIsNone(levels["trail_stop"])

    def test_levels_match_bot_arms(self):
        # The same parameters as the bot: the GUI keeps no copy of thresholds of its own.
        import dex_bot
        with patch.object(gui_app, "_ARM_PARAMS", None):
            for arm, c in dex_bot.ARMS.items():
                lv = gui_app.exit_levels(arm, 1.0)
                self.assertAlmostEqual(lv["tp"], 1 + c["tp"])
                self.assertAlmostEqual(lv["sl"], 1 - c["sl"])


class TradeChartLevelsTests(unittest.TestCase):
    def test_closed_trade_payload_has_approx_levels(self):
        row = dict(trade_id="t1", ts=200, entry_ts=100, mint="m", pool="", arm="momentum_fast",
                   name="n", entry_price=1.0, exit_price=1.1, usd=10, pnl_usd=1, pnl_pct=10,
                   reason="target", hold_min=2)
        with (patch.object(gui_app, "_ARM_PARAMS", ARMS),
              patch.object(gui_app, "read_paper_rows", return_value=([row], [])),
              patch.object(gui_app, "fetch_ohlcv", return_value={"candles": [[60, 1, 1, 1, 1, 0]],
                                                                  "stale": False, "error": None})):
            out = gui_app._trade_chart_payload(trade_id="t1")
        self.assertTrue(out["levels"]["approx"])
        self.assertAlmostEqual(out["levels"]["tp"], 1.1)
        self.assertAlmostEqual(out["levels"]["sl"], 0.9)


class OhlcvCacheBoundTests(unittest.TestCase):
    def test_oldest_entries_are_evicted(self):
        cache = {}
        for i in range(10):
            gui_app._cache_put_bounded(cache, i, {"ts": i}, 4)
        self.assertEqual(sorted(cache), [6, 7, 8, 9])

    def test_fetch_ohlcv_cache_never_exceeds_limit(self):
        ok = (200, {"data": {"attributes": {"ohlcv_list": [[1, 1.0, 1.0, 1.0, 1.0, 1.0]]}}}, None)
        pool = "A5TiE5sZA8ZvYxEpxr9EEUTLUijxLKoPdiEcVt11iFVG"
        with (patch.object(gui_app, "_OHLCV_CACHE", {}),
              patch.object(gui_app, "OHLCV_CACHE_MAX", 5),
              patch.object(gui_app, "_ohlcv_rate_ok", return_value=(True, None)),
              patch.object(gui_app, "_geckoterminal_get", return_value=ok)):
            for before in range(20):
                gui_app.fetch_ohlcv(pool=pool, before=1000 + before)
            self.assertLessEqual(len(gui_app._OHLCV_CACHE), 5)


class VendorAssetTests(unittest.TestCase):
    def test_chart_library_is_served_from_repo(self):
        body = gui_app.vendor_asset("/vendor/lightweight-charts.js")
        self.assertIsNotNone(body)
        self.assertIn("Lightweight Charts", body[:300])

    def test_only_listed_files(self):
        self.assertIsNone(gui_app.vendor_asset("/vendor/../app.py"))
        self.assertIsNone(gui_app.vendor_asset("/vendor/LICENSE-lightweight-charts"))

    def test_page_loads_local_library_not_cdn(self):
        self.assertIn('<script src="/vendor/lightweight-charts.js"></script>', gui_app.HTML)
        self.assertNotIn("unpkg.com", gui_app.HTML)
        self.assertNotIn("cdn.jsdelivr", gui_app.HTML)


if __name__ == "__main__":
    unittest.main()
