"""L0: nowe wejścia LIVE zablokowane, istniejące pozycje nadal obsługiwane.

Żaden test nie używa sieci ani prawdziwego portfela.
"""

import os
import unittest
from unittest.mock import MagicMock, patch

import dex_bot
import jupiter_exec
import live_check
import live_gate

POOL = {"mint": "mint", "name": "token", "price": 1.0, "liq": 100000.0, "age": 10,
        "pc_m5": 1, "pc_h1": 1, "buys": 10, "sells": 5, "buyers": 5, "sellers": 2}


def live_position(**changes):
    pos = dict(pool="pool", arm="momentum_fast", name="token", mint="mint", ref=1.0,
               entry=1.0, qty=10.0, peak=1.0, t0=0.0, liq0=1000.0, real=True, usd=10.0,
               real_qty=1000, sol_in=0.05, sol_value=0.05, sol_peak=0.05)
    pos.update(changes)
    return pos


class GateTests(unittest.TestCase):
    def test_blocked_by_default_and_not_overridable_by_environment(self):
        env = {"LIVE_ENTRIES_APPROVED": "1", "LIVE_MODE": "live", "LIVE_CONFIRM": "YES"}
        with patch.dict(os.environ, env):
            self.assertIs(live_gate.LIVE_ENTRIES_APPROVED, False)
            self.assertFalse(live_gate.live_entries_allowed())

    def test_only_a_real_boolean_true_opens_the_gate(self):
        for value in ("True", 1, "yes", None):
            with self.subTest(value=value), patch.object(live_gate, "LIVE_ENTRIES_APPROVED", value):
                self.assertFalse(live_gate.live_entries_allowed())


class NewEntryTests(unittest.TestCase):
    def setUp(self):
        # Lokalny profil adaptacyjny (baza) zawęża ramiona; test ma być niezależny od niego.
        p = patch("dex_bot.PAPER_ADAPTIVE_MODE", False)
        p.start()
        self.addCleanup(p.stop)

    def test_live_buy_does_not_touch_executor(self):
        executor = MagicMock()
        engine = dex_bot.Engine(persist=False, executor=executor)
        candidate = live_position(real=False)
        status, _ = engine._live_buy(candidate, POOL)
        self.assertEqual(status, "BLOCKED")
        self.assertEqual(executor.method_calls, [])
        self.assertFalse(candidate["real"])
        self.assertEqual(engine.pos, {})

    def test_blocked_live_entry_creates_no_position(self):
        executor = MagicMock()
        executor.check_entry.return_value = {"ok": True}
        engine = dex_bot.Engine(persist=False, executor=executor)
        arm = {"momentum_fast": dex_bot.ARMS["momentum_fast"]}
        with patch.object(dex_bot, "ARMS", arm), \
             patch.object(dex_bot, "entry_signal", return_value=True), \
             patch.object(dex_bot, "memory", None), \
             patch.object(dex_bot, "ai_advisor", None), \
             patch.object(engine, "_risk_mult", return_value=1.0), \
             patch.object(engine, "_record_ml_decision"), \
             patch.object(engine, "_is_live_arm", return_value=True), \
             patch.object(engine, "_live_risk_ok", return_value=True), \
             patch.object(engine, "_sol_ok", return_value=True), \
             patch.object(dex_bot, "LIVE_MODE", "live"), \
             patch.object(dex_bot, "TRADE_USD", 10.0), \
             patch.object(dex_bot, "TRADE_SOL", 0.01), \
             patch.object(dex_bot, "MAX_POSITION_USD", 0), \
             patch.object(dex_bot, "MAX_POOL_EXPOSURE_SOL", 10.0), \
             patch.object(dex_bot, "MAX_GLOBAL_EXPOSURE_SOL", 10.0), \
             patch.object(dex_bot, "MAX_ENTRY_SLIPPAGE_PCT", 100.0), \
             self.assertLogs(dex_bot.log, level="WARNING") as logs:
            engine._entries("pool", POOL)
        self.assertEqual(engine.pos, {})
        self.assertIn("pool|momentum_fast", engine.done)
        executor.buy_sol.assert_not_called()
        executor.swap.assert_not_called()
        self.assertTrue(any("BLOCKED" in line and "l0_gate" in line for line in logs.output),
                        logs.output)

    def executor_without_network(self):
        executor = jupiter_exec.Jupiter(None)
        executor.kp = MagicMock()
        for name in ("order", "_request", "_rpc", "_jito_submit"):
            patcher = patch.object(executor, name, side_effect=AssertionError("network used"))
            patcher.start()
            self.addCleanup(patcher.stop)
        return executor

    def test_swap_from_sol_is_blocked_before_any_network_call(self):
        executor = self.executor_without_network()
        for call in (lambda: executor.swap(jupiter_exec.SOL, "mint", 100),
                     lambda: executor.buy_sol("mint", 0.01)):
            with self.assertRaisesRegex(jupiter_exec.JupiterError, "zablokowane"):
                call()
        executor.order.assert_not_called()
        executor._request.assert_not_called()

    def test_sell_direction_passes_the_gate(self):
        executor = self.executor_without_network()
        # Dociera do /order (atrapa rzuca), a błąd przed wysłaniem to "not_sent".
        with self.assertRaisesRegex(jupiter_exec.JupiterNotSent, "network used"):
            executor.swap("mint", jupiter_exec.SOL, 100)
        executor.order.assert_called_once()

    def test_live_check_trade_sends_nothing(self):
        executor = MagicMock()
        executor.pub = "pub"
        with patch.object(live_check, "fails", []), patch("builtins.print"):
            live_check.check_trade(executor, 0.005)
            self.assertEqual(len(live_check.fails), 1)
        self.assertEqual(executor.method_calls, [])


class ExistingPositionTests(unittest.TestCase):
    def setUp(self):
        self.executor = MagicMock()
        self.executor.token_balance.return_value = 1000
        self.executor.sol_balance.return_value = 10**9
        self.executor.quote.return_value = {"out_amount": 1_000_000}  # wartość pod stopem
        self.engine = dex_bot.Engine(persist=False, executor=self.executor)
        self.key = "pool|momentum_fast"
        self.engine.pos[self.key] = live_position()

    def test_reconcile_keeps_position_live(self):
        with patch.object(dex_bot, "LIVE_MODE", "live"), patch.object(dex_bot, "memory", None):
            self.engine.reconcile()
        self.assertTrue(self.engine.pos[self.key]["real"])
        self.executor.token_balance.assert_called_with("mint")

    def test_live_tick_still_attempts_to_exit(self):
        with patch.object(dex_bot, "LIVE_MODE", "live"), patch.object(dex_bot, "memory", None), \
             patch.object(self.engine, "now", return_value=60.0), \
             patch.object(self.engine, "_live_sell", return_value=None) as sell:
            self.engine.live_tick()
        sell.assert_called_once()
        self.assertEqual(sell.call_args.args[1], "stop")
        self.assertTrue(self.engine.pos[self.key]["real"])

    def test_hard_limit_close_all_still_attempts_to_exit(self):
        with patch.object(dex_bot, "memory", None), \
             patch.object(self.engine, "_live_sell", return_value=None) as sell:
            self.engine._close_all_live("hard-limit")
        sell.assert_called_once()


if __name__ == "__main__":
    unittest.main()
