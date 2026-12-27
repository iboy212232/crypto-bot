import unittest
from unittest.mock import MagicMock, patch

import dex_bot


class EntrySlippageTests(unittest.TestCase):
    def setUp(self):
        # The local adaptive profile (database) narrows the arms; the test should be independent of it.
        p = patch("dex_bot.PAPER_ADAPTIVE_MODE", False)
        p.start()
        self.addCleanup(p.stop)

    def test_quote_liquidity_floor_defers_entry_until_pool_is_liquid(self):
        engine = dex_bot.Engine(persist=False)
        with (
            patch("dex_bot.LIVE_MODE", "quote"),
            patch("dex_bot.PAPER_MIN_LIQUIDITY_USD", 10_000),
            patch.object(engine, "_record_buffered_scan_event") as record,
            patch.object(engine, "_adaptive_allowed_arms", return_value=set()) as arms,
        ):
            engine._entries("pool", {"liq": 9_999})
            arms.assert_not_called()
            self.assertEqual(list(engine.done), [])
            record.assert_called_once()
            engine._entries("pool", {"liq": 10_000})
            arms.assert_called_once()

    def test_shrinks_entry_in_thin_pool_to_fit_slippage_limit(self):
        engine = dex_bot.Engine(persist=False)
        pool = {
            "mint": "mint",
            "name": "thin pool",
            "price": 1.0,
            "liq": 1000.0,
            "age": 10,
            "pc_m5": 1,
            "pc_h1": 1,
            "buys": 10,
            "sells": 5,
            "buyers": 5,
            "sellers": 2,
        }

        with (
            patch("dex_bot.entry_signal", return_value=True),
            patch.object(engine, "_risk_mult", return_value=1.0),
            patch("dex_bot.TRADE_USD", 100.0),
            patch("dex_bot.MAX_POSITION_USD", 100.0),
            patch("dex_bot.MAX_ENTRY_SLIPPAGE_PCT", 10.0),
            patch("dex_bot.memory", None),
            patch.object(engine, "_record_ml_decision"),
        ):
            engine._entries("pool", pool)

        # 100 USD in a pool for 1000 USD would give 21% slippage; the position shrinks to 45 USD (10%).
        self.assertTrue(engine.pos)
        for pos in engine.pos.values():
            self.assertAlmostEqual(pos["usd"], 45.0)
            self.assertLessEqual(pos["entry"] / pos["ref"] - 1, 0.10 + 1e-9)

    def test_allows_entry_at_or_below_slippage_limit(self):
        engine = dex_bot.Engine(persist=False)
        pool = {
            "mint": "mint",
            "name": "deep pool",
            "price": 1.0,
            "liq": 10000.0,
            "age": 10,
            "pc_m5": 1,
            "pc_h1": 1,
            "buys": 10,
            "sells": 5,
            "buyers": 5,
            "sellers": 2,
        }

        with (
            patch("dex_bot.LIVE_MODE", "quote"),
            patch("dex_bot.PAPER_TAKE_PROFIT_PCT", 25),
            patch("dex_bot.PAPER_SINGLE_PER_MINT", False),
            patch("dex_bot.entry_signal", side_effect=lambda _c, _p: _c["kind"] == "momentum"),
            patch.object(engine, "_risk_mult", return_value=1.0),
            patch("dex_bot.TRADE_USD", 100.0),
            patch("dex_bot.MAX_POSITION_USD", 100.0),
            patch("dex_bot.MAX_ENTRY_SLIPPAGE_PCT", 10.0),
            patch("dex_bot.memory", None),
            patch.object(engine, "_record_ml_decision"),
        ):
            engine._entries("pool", pool)

        self.assertEqual(
            {pos["arm"] for pos in engine.pos.values()},
            {"momentum_fast", "momentum_slow"},
        )
        self.assertTrue(all(pos["paper_tp"] == 0.25 for pos in engine.pos.values()))

    def test_paper_size_after_all_limits(self):
        pool = dict(mint="mint", name="pool", price=1.0, liq=100_000, age=10, pc_m5=1,
                    pc_h1=1, buys=10, sells=5, buyers=5, sellers=2)
        for cap, slippage, expected in ((3, 10, [3]), (0, 10, [20]), (100, 1, []), (0.50, 10, [])):
            with self.subTest(cap=cap, slippage=slippage):
                executor = MagicMock()
                executor.check_entry.return_value = {"ok": True}
                eng = dex_bot.Engine(persist=False, executor=executor)
                with (
                    patch.multiple(dex_bot, LIVE_MODE="quote", TRADE_USD=10, TRADE_SOL=.05,
                                   MAX_POSITION_USD=cap, MAX_ENTRY_SLIPPAGE_PCT=slippage,
                                   BASE_SLIP=.01, MAX_RISK_MULT=2,
                                   PAPER_MIN_LIQUIDITY_USD=0, memory=None, ai_advisor=None),
                    patch.object(dex_bot, "entry_signal", return_value=True),
                    patch.object(eng, "_adaptive_allowed_arms", return_value={"momentum_fast"}),
                    patch.object(eng, "_adaptive_allocation_for_arm", return_value=3),
                    patch.object(eng, "_risk_mult", return_value=1),
                    patch.object(eng, "_record_ml_decision"),
                ):
                    eng._entries("pool", pool)
                self.assertEqual([pos["usd"] for pos in eng.pos.values()], expected)
                if expected:
                    executor.check_entry.assert_called_once()
                    self.assertAlmostEqual(executor.check_entry.call_args.args[1], .05 * expected[0] / 10)
                else:
                    executor.check_entry.assert_not_called()

    def test_jupiter_unavailability_retries_after_delay(self):
        executor = MagicMock()
        executor.check_entry.side_effect = [{"ok": False, "retryable": True}, {"ok": True}]
        now = MagicMock(return_value=1000)
        eng = dex_bot.Engine(now=now, persist=False, executor=executor)
        pool = dict(mint="mint", name="pool", price=1.0, liq=100_000, age=10, pc_m5=1,
                    pc_h1=1, buys=10, sells=5, buyers=5, sellers=2)
        eng.watch["pool"] = {"p": pool, "safe": (True, "ok")}
        with (
            patch.multiple(dex_bot, LIVE_MODE="quote", PAPER_MIN_LIQUIDITY_USD=0,
                           memory=None, ai_advisor=None),
            patch.object(dex_bot, "entry_signal", return_value=True),
            patch.object(eng, "_adaptive_allowed_arms", return_value={"momentum_fast"}),
            patch.object(eng, "_record_ml_decision"),
        ):
            eng._entries("pool", pool)
            eng._entries("pool", pool)
            executor.check_entry.assert_called_once()
            self.assertEqual(eng.pos, {})
            self.assertEqual(list(eng.done), [])
            now.return_value += 30
            eng._entries("pool", pool)
        self.assertIn("pool|momentum_fast", eng.pos)

    def test_pool_live_exposure_cap_blocks_live_order(self):
        executor = MagicMock()
        executor.check_entry.return_value = {"ok": True}
        engine = dex_bot.Engine(persist=False, executor=executor)
        pool = {
            "mint": "mint",
            "name": "same pool",
            "price": 1.0,
            "liq": 10000.0,
            "age": 10,
            "pc_m5": 1,
            "pc_h1": 1,
            "buys": 10,
            "sells": 5,
            "buyers": 5,
            "sellers": 2,
        }

        with (
            patch("dex_bot.entry_signal", side_effect=lambda _c, _p: _c["kind"] == "momentum"),
            patch.object(engine, "_risk_mult", return_value=1.0),
            patch("dex_bot.TRADE_USD", 100.0),
            patch("dex_bot.MAX_POSITION_USD", 100.0),
            patch("dex_bot.TRADE_SOL", 0.05),
            patch("dex_bot.MAX_POOL_EXPOSURE_SOL", 0.01),
            patch("dex_bot.LIVE_MODE", "live"),
            patch("dex_bot.MAX_ENTRY_SLIPPAGE_PCT", 10.0),
            patch("dex_bot.memory", None),
            patch.object(engine, "_is_live_arm", return_value=True),
            patch.object(engine, "_sol_ok", return_value=True),
            patch.object(engine, "_live_buy") as live_buy,
            patch.object(engine, "_live_audit") as audit,
            patch.object(dex_bot.live_gate, "LIVE_ENTRIES_APPROVED", True),
            patch("dex_bot.ai_advisor", None),
            patch.object(engine, "_record_ml_decision"),
        ):
            engine._entries("pool", pool)

        live_buy.assert_not_called()
        # A blocked LIVE entry does not create a PAPER position.
        self.assertEqual(engine.pos, {})
        self.assertTrue(audit.call_args_list)
        self.assertTrue(all(c.args[3].startswith("pool_exposure")
                            for c in audit.call_args_list), audit.call_args_list)


if __name__ == "__main__":
    unittest.main()
