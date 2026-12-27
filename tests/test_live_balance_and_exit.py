"""Stage 2 and sale safety: balance, fees, restart, ambiguous results."""

import os
import sqlite3
import unittest
from unittest.mock import MagicMock, patch

import dex_bot
import jupiter_exec
from tests.live_helpers import KEY, SELL_OK, LiveTestCase, live_position


class StartupTests(LiveTestCase):
    def readiness(self):
        with self.assertLogs(dex_bot.log, level="WARNING") as logs:
            dex_bot._log_live_readiness(self.executor)
        return "\n".join(logs.output)

    def test_sufficient_balance(self):
        self.assertNotIn("too little", self.readiness())

    def test_balance_below_entry_minimum(self):
        self.executor.sol_balance.return_value = int(0.01e9)
        text = self.readiness()
        self.assertIn("not enough SOL for new entries", text)
        self.assertNotIn("sale fees", text)

    def test_balance_below_fees(self):
        self.executor.sol_balance.return_value = int(0.001e9)
        self.assertIn("sell fees", self.readiness())

    def test_unreadable_balance(self):
        self.executor.sol_balance.side_effect = RuntimeError("RPC")
        self.assertIn("I cannot read the balance", self.readiness())

    def run_main(self, executor):
        engine = MagicMock()
        engine.scan.return_value = None
        engine.report.side_effect = KeyboardInterrupt      # ends after one pass
        with patch.object(jupiter_exec, "load_keypair", return_value=object()), \
             patch.object(jupiter_exec, "Jupiter", return_value=executor), \
             patch.object(dex_bot, "Engine", return_value=engine), \
             patch.object(dex_bot, "LiveSource"), \
             patch.object(dex_bot, "_start_rejection_observer"), \
             patch.dict("os.environ", {"LIVE_CONFIRM": "YES"}):
            with self.assertRaises(KeyboardInterrupt):
                dex_bot.main()
        return engine

    def test_main_manages_positions_with_low_or_unreadable_balance(self):
        low = MagicMock(pub="p")
        low.sol_balance.return_value = 0
        broken = MagicMock(pub="p")
        broken.sol_balance.side_effect = RuntimeError("RPC")
        for executor in (low, broken):
            with self.subTest(executor=executor):
                engine = self.run_main(executor)
                engine.reconcile.assert_called_once()
                engine.pulse.assert_called_once()

    def test_main_still_requires_explicit_consent(self):
        with patch.object(jupiter_exec, "load_keypair"), \
             patch.object(jupiter_exec, "Jupiter"), \
             patch.dict("os.environ", {"LIVE_CONFIRM": ""}):
            with self.assertRaisesRegex(SystemExit, "LIVE_CONFIRM"):
                dex_bot.main()

    def test_entry_safeguard_is_kept(self):
        self.executor.sol_balance.return_value = int(0.0299e9)   # < 0.01 + 0.02
        self.enter()
        self.executor.buy_sol.assert_not_called()
        self.assertEqual(self.statuses(), ["WAIT"])


class FeeBalanceTests(LiveTestCase):
    def test_entry_minimum_does_not_block_exit(self):
        self.hold()
        self.executor.sol_balance.return_value = int(0.01e9)     # not enough for the entry
        self.engine.live_tick()
        self.executor.sell_all.assert_called_once()
        self.assertNotIn(KEY, self.engine.pos)

    def test_no_fee_money_no_sell_no_escalation_and_still_monitored(self):
        position = self.hold()
        self.executor.sol_balance.return_value = 0
        for _ in range(20):
            self.clock += 5
            self.engine.live_tick()
        self.executor.sell_all.assert_not_called()
        self.assertNotIn("sell_tries", position)
        self.assertNotIn("sell_unresolved", position)
        self.assertEqual(position["sol_value"], 0.001)           # quoting works
        self.assertEqual(position["exit_blocked"]["reason"], "insufficient_fee_balance")
        self.assertEqual(self.statuses(), ["EXIT_BLOCKED"])      # one entry, no spam
        self.assertLessEqual(self.executor.sol_balance.call_count, 3)  # once per 60 s

    def test_resumes_after_top_up(self):
        position = self.hold()
        self.executor.sol_balance.return_value = 0
        self.engine.live_tick()
        self.executor.sol_balance.return_value = 10**9
        self.engine.live_tick()                                   # before the deadline
        self.executor.sell_all.assert_not_called()
        self.clock += 61
        self.engine.live_tick()
        self.executor.sell_all.assert_called_once()
        self.assertEqual(self.statuses(), ["EXIT_BLOCKED", "EXIT_UNBLOCKED"])
        self.assertNotIn("exit_blocked", position)

    def test_unreadable_balance_postpones_sale(self):
        position = self.hold()
        self.executor.sol_balance.side_effect = RuntimeError("RPC")
        self.engine.live_tick()
        self.executor.sell_all.assert_not_called()
        self.assertEqual(position["exit_blocked"]["reason"], "balance_unreadable")

    def test_hard_limit_close_all_respects_fees(self):
        self.hold()
        self.executor.sol_balance.return_value = 0
        self.engine._close_all_live("hard-limit")
        self.executor.sell_all.assert_not_called()
        self.assertIn(KEY, self.engine.pos)

    def test_restart_with_existing_position_and_low_balance(self):
        self.hold()
        self.executor.sol_balance.return_value = 0
        restarted = self.start()
        restarted.reconcile()
        restarted.live_tick()
        self.assertTrue(restarted.pos[KEY]["real"])
        self.executor.token_balance.assert_called_with("mint")
        self.executor.quote.assert_called()
        self.executor.sell_all.assert_not_called()


class SaleOutcomeTests(LiveTestCase):
    def ticks(self, engine=None, count=5):
        for _ in range(count):
            self.clock += 5
            (engine or self.engine).live_tick()

    def assert_not_booked(self, engine=None):
        engine = engine or self.engine
        self.assertEqual((engine.live_net, engine.day_loss), (0.0, 0.0))
        self.assertFalse((self.dir / "live.csv").exists())
        self.assertIn(KEY, engine.pos)

    def test_ambiguous_sale_is_sent_exactly_once(self):
        position = self.hold()
        self.executor.sell_all.side_effect = jupiter_exec.JupiterError("timeout")
        self.ticks()
        self.executor.sell_all.assert_called_once()
        self.assertEqual(position["sell_tries"], 1)
        self.assertEqual(position["sell_unresolved"]["status"], "needs_review")
        self.assertEqual(self.state()["pos"][KEY]["sell_unresolved"]["status"], "needs_review")
        self.assertEqual(self.statuses(), ["NEEDS_REVIEW"])
        self.engine._close_all_live("hard-limit")
        self.executor.sell_all.assert_called_once()
        self.assert_not_booked()

    def test_tokens_gone_after_ambiguous_sale_is_not_booked_as_loss(self):
        self.hold()
        self.executor.sell_all.side_effect = TimeoutError()
        self.executor.token_balance.side_effect = [1000, 1000, 0, 0, 0, 0, 0, 0, 0, 0]
        self.ticks()
        restarted = self.start()
        self.executor.token_balance.side_effect = None
        self.executor.token_balance.return_value = 0
        restarted.reconcile()
        self.ticks(restarted)
        restarted._close_all_live("hard-limit")
        self.executor.sell_all.assert_called_once()
        self.assert_not_booked(restarted)

    def test_proven_not_sent_may_be_retried(self):
        position = self.hold()
        self.executor.sell_all.side_effect = jupiter_exec.JupiterNotSent("order")
        self.ticks(count=3)
        self.assertEqual(self.executor.sell_all.call_count, 3)
        self.assertNotIn("sell_unresolved", position)

    def test_onchain_failure_may_be_retried(self):
        self.hold()
        self.executor.sell_all.side_effect = [jupiter_exec.JupiterTxFailed("x"), dict(SELL_OK)]
        self.ticks(count=2)
        self.assertEqual(self.executor.sell_all.call_count, 2)
        self.assertNotIn(KEY, self.engine.pos)

    def test_successful_sale_clears_intent_and_books_once(self):
        self.hold()
        self.ticks(count=3)
        self.executor.sell_all.assert_called_once()
        self.assertNotIn(KEY, self.state()["pos"])

    def test_intent_is_on_disk_while_sale_is_in_flight(self):
        self.hold()
        seen = {}

        def sell(*_args, **_kwargs):
            seen.update(self.state()["pos"][KEY]["sell_unresolved"])
            return dict(SELL_OK)

        self.executor.sell_all.side_effect = sell
        self.ticks(count=1)
        self.assertEqual((seen["status"], seen["qty"]), ("pending", "1000"))

    def test_sale_is_not_sent_if_intent_cannot_be_saved(self):
        position = self.hold()
        with patch.object(self.engine, "_save", return_value=False):
            self.ticks(count=1)
        self.executor.sell_all.assert_not_called()
        self.assertNotIn("sell_unresolved", position)

    def test_process_killed_during_sale(self):
        self.hold()
        self.executor.sell_all.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.ticks(count=1)
        self.executor.sell_all.reset_mock(side_effect=True)
        self.executor.token_balance.return_value = 0     # the sale went through after all
        restarted = self.start()
        self.assertEqual(restarted.pos[KEY]["sell_unresolved"]["status"], "needs_review")
        restarted.reconcile()
        self.ticks(restarted)
        self.executor.sell_all.assert_not_called()
        self.assert_not_booked(restarted)

    def test_unresolved_sale_blocks_new_buys(self):
        self.hold(sell_unresolved={"status": "needs_review"})
        self.enter("other")
        self.executor.buy_sol.assert_not_called()
        self.assertEqual(self.decisions()[-1]["reason"], "unresolved_live_sell")

    def test_failure_before_sending_is_not_marked_unresolved(self):
        position = self.hold()
        self.executor.token_balance.side_effect = [1000, RuntimeError("RPC"),
                                                   RuntimeError("RPC")]
        self.ticks(count=1)
        self.executor.sell_all.assert_not_called()
        self.assertNotIn("sell_unresolved", position)


class RealExecutorSaleTests(LiveTestCase):
    """Regression B0: with the real Jupiter class a sale reaches the swap exactly once."""

    def test_real_executor_sale_reaches_swap_once(self):
        executor = jupiter_exec.Jupiter(None)
        values = (("token_balance", 1000), ("sol_balance", 10**9),
                  ("quote", {"out_amount": 1_000_000}),
                  ("swap", {"out_amount": 1_000_000, "sig": "s", "router": "r"}))
        for name, value in values:
            patcher = patch.object(executor, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.executor = executor
        engine = self.start()
        engine.pos[KEY] = self.hold_for(engine)
        for _ in range(3):
            self.clock += 5
            engine.live_tick()
        executor.swap.assert_called_once()
        self.assertEqual(executor.swap.call_args.args[:2], ("mint", jupiter_exec.SOL))
        self.assertNotIn("sell_unresolved", engine.pos.get(KEY, {}))

    def hold_for(self, engine):
        engine.pos[KEY] = live_position()
        engine._save()
        return engine.pos[KEY]


class UnreadableStateTests(LiveTestCase):
    def test_corrupt_state_is_preserved_and_blocks_entries(self):
        path = self.dir / "state.json"
        path.write_text("{ corrupted", encoding="utf-8")
        engine = self.start()
        self.assertTrue(engine.halted and engine.recovery_required)
        self.assertFalse(engine._save())
        self.enter(engine=engine)
        self.executor.buy_sol.assert_not_called()
        self.assertEqual(path.read_text(encoding="utf-8"), "{ corrupted")

    def test_old_state_without_new_fields_loads(self):
        (self.dir / "state.json").write_text(
            '{"pos": {}, "done": ["a"], "live_net": 0.5}', encoding="utf-8")
        engine = self.start()
        self.assertEqual((engine.live_review, engine.live_net), ({}, 0.5))
        self.assertTrue(engine._save())


if __name__ == "__main__":
    unittest.main()


class LedgerRetryTests(LiveTestCase):
    """A position with a real ledger entry (hold() skips it and hid the error)."""

    def ticks(self, count):
        for _ in range(count):
            self.clock += 5
            self.engine.live_tick()

    def ledger_executions(self, side):
        con = sqlite3.connect(os.environ["DEX_LEDGER_DB"])
        try:
            return [r[0] for r in con.execute(
                "SELECT status FROM trade_executions WHERE side = ? ORDER BY created_at",
                (side,))]
        finally:
            con.close()

    def test_failed_sale_can_be_retried_after_proven_failure(self):
        for error in (jupiter_exec.JupiterTxFailed("x"), jupiter_exec.JupiterNotSent("x")):
            with self.subTest(error=type(error).__name__):
                self.setUp()
                self.retry_after(error)

    def retry_after(self, error):
        self.enter()
        self.assertIn(KEY, self.engine.pos)
        self.executor.sell_all.side_effect = [error, dict(SELL_OK)]
        self.ticks(4)
        # the second attempt must reach the exchange and the position must be closed
        self.assertEqual(self.executor.sell_all.call_count, 2)
        self.assertNotIn(KEY, self.engine.pos)
        self.assertEqual(self.ledger_executions("SELL"), ["failed", "confirmed"])

    def ledger_trades(self):
        con = sqlite3.connect(os.environ["DEX_LEDGER_DB"])
        try:
            return con.execute("SELECT mode, pnl_sol FROM trades").fetchall()
        finally:
            con.close()

    def test_missing_tokens_close_the_ledger_position(self):
        self.enter()
        self.executor.token_balance.return_value = 0
        self.ticks(2)
        self.assertNotIn(KEY, self.engine.pos)
        self.assertEqual(self.ledger_trades(), [("LIVE", -0.01)])

    def test_missing_tokens_with_failing_ledger_need_review_not_silent_loss(self):
        self.enter()
        self.executor.token_balance.return_value = 0
        with patch.object(self.engine.ledger, "close_position",
                          side_effect=RuntimeError("disk")):
            self.ticks(2)
        self.assertIn(KEY, self.engine.pos)
        self.assertEqual(self.engine.pos[KEY]["sell_unresolved"]["status"], "needs_review")
        self.assertEqual(self.engine.live_net, 0.0)

    def test_confirmed_sale_with_failing_ledger_close_raises_needs_review(self):
        self.enter()
        with patch.object(self.engine.ledger, "close_position", side_effect=RuntimeError("disk")),                 patch.object(self.engine, "_live_audit") as audit:
            self.executor.sell_all.return_value = dict(SELL_OK)
            self.ticks(4)
        self.assertEqual(self.executor.sell_all.call_count, 1)    # the sale is neither undone nor repeated
        self.assertIn("NEEDS_REVIEW", [c.args[0] for c in audit.call_args_list])
        self.assertNotEqual(self.engine.live_net, 0.0)            # the sale booked despite a ledger error

    def test_balance_reconciled_sale_without_signature_needs_review(self):
        self.enter()
        sol = [int(1e9)]

        def sell(*args, **kwargs):          # the sale went through, the client got a timeout
            self.executor.token_balance.return_value = 0
            sol[0] = int(1.009e9)
            raise jupiter_exec.JupiterError("timeout")
        self.executor.sell_all.side_effect = sell
        self.executor.sol_balance.side_effect = lambda: sol[0]
        self.ticks(1)
        # the ledger will not accept a sale without a signature: zero entries and zero booked PnL
        self.assertEqual(self.engine.pos[KEY]["sell_unresolved"]["status"], "needs_review")
        self.assertEqual(self.ledger_trades(), [])
        self.assertEqual(self.engine.live_net, 0.0)
