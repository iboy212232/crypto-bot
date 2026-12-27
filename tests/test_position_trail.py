import unittest

from gui import app as gui_app


class TrailCandlesTests(unittest.TestCase):
    def test_buckets_ticks_into_minute_candles_and_skips_garbage(self):
        trail = [[120, 1.0], [150, 1.5], [170, 0.8], [185, 0.9], ["x", 1], [200, -1], [210, float("nan")], None]
        self.assertEqual(gui_app.trail_candles(trail),
                         [[120, 1.0, 1.5, 0.8, 0.8, 0.0], [180, 0.9, 0.9, 0.9, 0.9, 0.0]])

    def test_empty(self):
        self.assertEqual(gui_app.trail_candles(None), [])


if __name__ == "__main__":
    unittest.main()


class ClosedTradeFallbackTests(unittest.TestCase):
    def test_closed_trade_chart_uses_saved_trail_when_upstream_fails(self):
        import os, tempfile
        from unittest.mock import patch
        import price_trail
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            f = os.path.join(d, "t.jsonl")
            price_trail.save_trail(f, "p1", [[60, 1.0], [90, 1.2], [130, 0.9]])
            price_trail.save_trail(f, "", [[1, 1]])          # without position_id: skipped
            row = dict(trade_id="t1", position_id="p1", ts=140, entry_ts=60, mint="m", pool="",
                       arm="a", name="n", entry_price=1.0, exit_price=0.9, usd=10,
                       pnl_usd=-1, pnl_pct=-10, reason="sl", hold_min=1)
            with (patch.dict(os.environ, {"DEX_TRAILS_FILE": f}),
                  patch.object(gui_app, "read_paper_rows", return_value=([row], [])),
                  patch.object(gui_app, "fetch_ohlcv", return_value={"candles": [], "error": "HTTP 429"})):
                out = gui_app._trade_chart_payload(trade_id="t1")
                row2 = dict(row, trade_id="t2", position_id="unknown")
            self.assertEqual(out["chart"]["source"], "bot")
            self.assertIsNone(out["chart"]["error"])
            self.assertEqual(len(out["chart"]["candles"]), 2)
            with (patch.dict(os.environ, {"DEX_TRAILS_FILE": f}),
                  patch.object(gui_app, "read_paper_rows", return_value=([row2], [])),
                  patch.object(gui_app, "fetch_ohlcv", return_value={"candles": [], "error": "HTTP 429"})):
                out2 = gui_app._trade_chart_payload(trade_id="t2")
            self.assertEqual(out2["chart"]["error"], "HTTP 429")   # no trace: the error stays
