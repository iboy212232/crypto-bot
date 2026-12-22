import unittest
from unittest.mock import patch

import dex_bot


class ExitRuleTests(unittest.TestCase):
    def setUp(self):
        # Bez tego zamknięcia testowe trafiają do prawdziwej pamięci strategii
        # (dex_memory.jsonl i tabele memory_*), której używa bot.
        patcher = patch.object(dex_bot, "memory", None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def paper_position(self):
        return {
            "arm": "momentum_fast", "name": "paper-token", "mint": "mint",
            "pool": "pool", "ref": 1.0, "entry": 1.02,
            "qty": 10 / 1.02, "peak": 1.0, "t0": 100.0,
            "liq0": 20_000, "usd": 10.0, "real": False,
        }

    def test_paper_closes_immediately_when_configured_take_profit_is_reached(self):
        engine = dex_bot.Engine(now=lambda: 160.0, persist=False)
        position = self.paper_position()
        engine.pos["pool|momentum_fast"] = position
        target_price = position["entry"] * (1 + dex_bot.ARMS["momentum_fast"]["tp"])

        engine._manage("pool|momentum_fast", {
            "price": target_price, "liq": 20_000,
        })

        self.assertNotIn("pool|momentum_fast", engine.pos)
        self.assertEqual(engine.trades[-1]["reason"], "target")
        self.assertGreater(engine.trades[-1]["pnl_pct"], 0)

    def test_paper_keeps_trailing_and_does_not_exit_below_take_profit(self):
        engine = dex_bot.Engine(now=lambda: 110.0, persist=False)
        engine.pos["pool|momentum_fast"] = self.paper_position()
        engine._manage("pool|momentum_fast", {"price": 1.05, "liq": 20_000})
        self.assertIn("pool|momentum_fast", engine.pos)
        self.assertEqual(engine.trades, [])

    def test_paper_challenger_waits_for_25_percent_and_keeps_stop_loss(self):
        for price, reason in ((1.28, "target"), (0.89, "stop")):
            with self.subTest(price=price):
                engine = dex_bot.Engine(now=lambda: 160.0, persist=False)
                key = "pool|momentum_fast"
                engine.pos[key] = dict(self.paper_position(), paper_tp=0.25)

                engine._manage(key, {"price": 1.20, "liq": 20_000})
                self.assertIn(key, engine.pos)
                engine._manage(key, {"price": price, "liq": 20_000})

                self.assertNotIn(key, engine.pos)
                self.assertEqual(engine.trades[-1]["reason"], reason)

    def test_temporary_exit_settings_and_15_minute_cap(self):
        expected = {
            "momentum_fast": (0.50, 0.05, 0.10),
            "momentum_slow": (0.50, 0.06, 0.12),
            "dip_after_pump": (0.50, 0.04, 0.10),
            "buy_flow": (0.50, 0.05, 0.10),
        }
        for arm, (tp, trail, sl) in expected.items():
            self.assertEqual(dex_bot.ARMS[arm]["max_min"], 15)
            self.assertEqual(dex_bot.ARMS[arm]["tp"], tp)
            self.assertEqual(dex_bot.ARMS[arm]["trail"], trail)
            self.assertEqual(dex_bot.ARMS[arm]["sl"], sl)

        engine = dex_bot.Engine(now=lambda: 1000.0, persist=False)
        position = self.paper_position()
        position["t0"] = 100.0
        engine.pos["pool|momentum_fast"] = position
        engine._manage("pool|momentum_fast", {"price": 1.0, "liq": 20_000})
        self.assertEqual(engine.trades[-1]["reason"], "czas")

    def test_live_uses_executable_quote_for_configured_take_profit(self):
        class Executor:
            def token_balance(self, mint):
                return 100

            def quote(self, mint, output_mint, amount):
                return {"out_amount": int(1.5e9)}

        engine = dex_bot.Engine(now=lambda: 110.0, persist=False, executor=Executor())
        position = {
            "arm": "momentum_fast", "name": "live-token", "mint": "mint",
            "pool": "pool", "t0": 100.0, "sol_in": 1.0,
            "sol_peak": 1.0, "real_qty": 100, "liq0": 20_000,
        }
        engine.pos["pool|momentum_fast"] = position
        engine.watch["pool"] = {"p": {"liq": 20_000}}
        with patch.object(engine, "_live_sell", return_value=(1.5, 0.5)) as sell, \
             patch.object(engine, "_close_position") as close:
            engine._manage_live("pool|momentum_fast", position)
        sell.assert_called_once_with(position, "target")
        close.assert_called_once()
        self.assertEqual(close.call_args.args[3], "target")


if __name__ == "__main__":
    unittest.main()
