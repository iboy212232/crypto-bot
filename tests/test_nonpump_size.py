import unittest
from unittest.mock import patch

import dex_bot


def _entry(mint, mult):
    engine = dex_bot.Engine(persist=False)
    pool = dict(mint=mint, name="t", price=1.0, liq=100_000, age=10, pc_m5=1, pc_h1=1,
                buys=10, sells=5, buyers=5, sellers=2)
    with (
        patch("dex_bot.PAPER_ADAPTIVE_MODE", False),
        patch("dex_bot.LIVE_MODE", "quote"),
        patch("dex_bot.PAPER_NONPUMP_SIZE_MULT", mult),
        patch("dex_bot.entry_signal", side_effect=lambda c, _p: c["kind"] == "momentum"),
        patch.object(engine, "_risk_mult", return_value=1.0),
        patch("dex_bot.TRADE_USD", 20.0),
        patch("dex_bot.MAX_POSITION_USD", 100.0),
        patch("dex_bot.memory", None),
        patch.object(engine, "_record_ml_decision"),
    ):
        engine._entries("pool", pool)
    return engine


class NonPumpSizeTests(unittest.TestCase):
    def test_default_keeps_size(self):
        self.assertEqual({p["usd"] for p in _entry("abc", 1.0).pos.values()}, {20.0})

    def test_multiplier_scales_only_non_pump(self):
        self.assertEqual({p["usd"] for p in _entry("abc", 0.5).pos.values()}, {10.0})
        self.assertEqual({p["usd"] for p in _entry("abcpump", 0.5).pos.values()}, {20.0})

    def test_zero_blocks_non_pump_and_marks_done(self):
        e = _entry("abc", 0.0)
        self.assertFalse(e.pos)
        self.assertTrue(e.done)
        self.assertTrue(_entry("abcpump", 0.0).pos)


if __name__ == "__main__":
    unittest.main()
