"""Stage 1: LIVE decisions and failures never create PAPER positions; the mode does not change."""

import unittest
from unittest.mock import MagicMock, patch

import dex_bot
import jupiter_exec
from tests.live_helpers import KEY, POOL, LiveTestCase, live_position

PAPER_KEYS = {"pool", "arm", "name", "mint", "ref", "entry", "qty", "peak", "t0", "liq0",
              "real", "usd", "risk", "sol_target", "mem", "position_id"}


class BlockedDecisionTests(LiveTestCase):
    def assert_no_position(self, status, reason, *, final=True):
        self.assertEqual(self.engine.pos, {})
        self.executor.buy_sol.assert_not_called()
        (record,) = self.decisions()
        self.assertEqual(record["status"], status)
        self.assertTrue(record["reason"].startswith(reason), record["reason"])
        self.assertEqual((record["key"], record["mint"], record["arm"]),
                         (KEY, "mint", "momentum_fast"))
        self.assertEqual(KEY in self.engine.done, final)
        self.ml.assert_not_called()

    def test_closed_gate(self):
        with patch.object(dex_bot.live_gate, "LIVE_ENTRIES_APPROVED", False):
            self.enter()
        self.assert_no_position("BLOCKED", "l0_gate")

    def test_halt(self):
        self.engine.halted = True
        self.enter()
        self.assert_no_position("BLOCKED", "risk_limit_or_halt")

    def test_recovery_required(self):
        self.engine.recovery_required = True
        self.enter()
        self.assert_no_position("BLOCKED", "risk_limit_or_halt")

    def test_unresolved_review(self):
        self.engine.live_review["other|momentum_fast"] = {"status": "needs_review"}
        self.enter()
        self.assert_no_position("BLOCKED", "unresolved_live_review")

    def test_pool_exposure(self):
        with patch.object(dex_bot, "MAX_POOL_EXPOSURE_SOL", 0.001):
            self.enter()
        self.assert_no_position("BLOCKED", "pool_exposure")

    def test_global_exposure_waits(self):
        with patch.object(dex_bot, "MAX_GLOBAL_EXPOSURE_SOL", 0.001):
            self.enter()
        self.assert_no_position("WAIT", "global_exposure", final=False)

    def test_ai_veto(self):
        advisor = MagicMock()
        advisor.allow.return_value = False
        with patch.object(dex_bot, "ai_advisor", advisor):
            self.enter()
        self.assert_no_position("BLOCKED", "ai_veto")

    def test_failed_entry_check(self):
        self.executor.check_entry.return_value = {"ok": False, "why": "roundtrip"}
        self.enter()
        self.assert_no_position("BLOCKED", "jupiter_check_entry")

    def test_missing_executor(self):
        self.engine.executor = None
        self.enter()
        self.assert_no_position("BLOCKED", "no_executor")

    def test_second_arm_on_same_pool_is_blocked_not_paper(self):
        arms = {"momentum_fast": dict(dex_bot.ARMS["momentum_fast"]),
                "momentum_slow": dict(dex_bot.ARMS["momentum_fast"])}
        with patch.object(dex_bot, "ARMS", arms), \
             patch.object(self.engine, "_adaptive_allowed_arms", return_value=set(arms)):
            self.enter()
        self.assertEqual(list(self.engine.pos), [KEY])
        self.assertEqual(self.decisions()[-1]["reason"], "pool_already_live")
        self.executor.buy_sol.assert_called_once()

    def test_max_open_waits(self):
        with patch.object(dex_bot, "LIVE_MAX_OPEN", 0):
            self.enter()
        self.assert_no_position("WAIT", "live_max_open", final=False)

    def test_wait_is_logged_once_and_filled_when_funds_arrive(self):
        self.executor.sol_balance.return_value = 0
        for _ in range(3):
            self.engine._sol_cache = None
            self.enter()
        self.assert_no_position("WAIT", "sol_balance", final=False)
        self.executor.sol_balance.return_value = 10**9
        self.engine._sol_cache = None
        self.enter()
        self.assertTrue(self.engine.pos[KEY]["real"])
        self.assertEqual(self.statuses(), ["WAIT", "PENDING", "FILLED"])

    def test_pre_balance_failure_waits_and_sends_nothing(self):
        self.executor.token_balance.side_effect = RuntimeError("RPC")
        self.enter()
        self.assertEqual(self.engine.pos, {})
        self.assertEqual(self.engine.live_review, {})
        self.executor.buy_sol.assert_not_called()
        self.assertEqual(self.statuses(), ["PENDING", "WAIT"])
        self.assertNotIn(KEY, self.engine.done)

    def test_intent_that_cannot_be_saved_is_never_sent(self):
        with patch.object(self.engine, "_save", return_value=False):
            self.enter()
        self.executor.buy_sol.assert_not_called()
        self.assertEqual((self.engine.pos, self.engine.live_review), ({}, {}))
        self.assertEqual(self.statuses(), ["WAIT"])
        self.assertNotIn(KEY, self.engine.done)


class ExecutionOutcomeTests(LiveTestCase):
    def fail_with(self, error):
        self.executor.buy_sol.side_effect = error
        self.enter()

    def test_filled_buy_creates_live_position_and_persists_it(self):
        self.enter()
        self.assertTrue(self.engine.pos[KEY]["real"])
        self.assertEqual(self.engine.pos[KEY]["live_sig"], "sig-buy")
        self.assertEqual(self.engine.live_review, {})
        self.assertTrue(self.state()["pos"][KEY]["real"])
        self.assertEqual(self.statuses(), ["PENDING", "FILLED"])
        self.ml.assert_not_called()

    def test_intent_is_on_disk_while_buy_is_in_flight(self):
        seen = {}

        def buy(*_args):
            seen.update(self.state())
            return {"out_amount": 1, "in_amount": 1, "sig": "s"}

        self.executor.buy_sol.side_effect = buy
        self.enter()
        self.assertEqual(seen["live_review"][KEY]["status"], "pending")
        self.assertNotIn(KEY, seen["pos"])

    def test_confirmed_failures_are_abandoned(self):
        for error in (jupiter_exec.JupiterNotSent("order"),
                      jupiter_exec.JupiterTxFailed("on-chain")):
            with self.subTest(error=error):
                self.engine.done.clear()
                self.fail_with(error)
                self.assertEqual((self.engine.pos, self.engine.live_review), ({}, {}))
                self.assertEqual(self.statuses()[-1], "ABANDONED")
                self.assertIn(KEY, self.engine.done)
                self.assertEqual(self.engine.ledger.load_open_positions(), [])
                self.assertFalse(self.start().recovery_required)

    def test_buy_that_was_never_sent_leaves_no_open_ledger_row(self):
        self.executor.token_balance.side_effect = RuntimeError("RPC")
        self.enter()
        self.assertEqual(self.engine.ledger.load_open_positions(), [])
        self.executor.token_balance.side_effect = None
        with patch.object(self.engine, "_save", return_value=False):
            self.enter()
        self.executor.buy_sol.assert_not_called()
        self.assertEqual(self.engine.ledger.load_open_positions(), [])
        self.assertFalse(self.start().recovery_required)

    def test_ambiguous_results_need_review_and_block_next_entries(self):
        self.fail_with(jupiter_exec.JupiterError("/execute timeout"))
        self.assertEqual(self.engine.pos, {})
        self.assertEqual(self.engine.live_review[KEY]["status"], "needs_review")
        self.assertEqual(self.state()["live_review"][KEY]["status"], "needs_review")
        self.assertEqual(self.statuses(), ["PENDING", "NEEDS_REVIEW"])
        self.executor.buy_sol.reset_mock()
        self.enter("other")
        self.executor.buy_sol.assert_not_called()
        self.assertEqual(self.engine.pos, {})
        self.assertEqual(self.decisions()[-1]["reason"], "unresolved_live_review")

    def test_unknown_exception_is_ambiguous(self):
        self.fail_with(ValueError("parse"))
        self.assertEqual(self.engine.live_review[KEY]["status"], "needs_review")

    def test_balance_increase_is_evidence_not_a_position(self):
        self.executor.token_balance.side_effect = [100, 600]
        self.fail_with(TimeoutError())
        self.assertEqual(self.engine.pos, {})
        self.assertEqual(self.engine.live_review[KEY]["token_balance_delta"], "500")

    def test_balance_unreadable_after_error_needs_review(self):
        self.executor.token_balance.side_effect = [100, RuntimeError("RPC")]
        self.fail_with(TimeoutError())
        self.assertIsNone(self.engine.live_review[KEY]["token_balance_delta"])

    def test_malformed_success_response_is_ambiguous(self):
        self.executor.buy_sol.return_value = {"sig": "s"}     # no amounts
        self.enter()
        self.assertEqual(self.engine.pos, {})
        self.assertEqual(self.engine.live_review[KEY]["status"], "needs_review")

    def test_process_killed_during_buy_needs_review_after_restart(self):
        self.executor.buy_sol.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.enter()
        restarted = self.start()
        self.assertEqual(restarted.pos, {})
        self.assertEqual(restarted.live_review[KEY]["status"], "needs_review")
        self.assertEqual(restarted.live_review[KEY]["reason"], "interrupted_during_buy")
        self.executor.buy_sol.reset_mock(side_effect=True)
        self.enter("other", restarted)
        self.executor.buy_sol.assert_not_called()


class ModeImmutabilityTests(LiveTestCase):
    def test_paper_stays_paper_through_live_management(self):
        self.engine.pos["p|momentum_fast"] = live_position(pool="p", real=False)
        with patch.object(self.engine, "_manage_live") as manage:
            self.engine.reconcile()
            self.engine.live_tick()
            self.engine._close_all_live("hard-limit")
        manage.assert_not_called()
        self.executor.sell_all.assert_not_called()
        self.assertFalse(self.engine.pos["p|momentum_fast"]["real"])

    def test_live_stays_live_through_failures_restart_and_mode_change(self):
        self.hold()
        self.executor.sell_all.side_effect = TimeoutError()
        self.engine.live_tick()
        self.assertTrue(self.engine.pos[KEY]["real"])
        for mode in ("off", "quote", "live"):
            with self.subTest(mode=mode), patch.object(dex_bot, "LIVE_MODE", mode):
                engine = self.start()
                engine.reconcile()
                engine._manage(KEY, dict(POOL, price=0.0001))
                self.assertTrue(engine.pos[KEY]["real"])
        self.assertFalse((self.dir / "paper.csv").exists())


class PaperUnchangedTests(LiveTestCase):
    def assert_paper_entry(self):
        position = self.engine.pos[KEY]
        self.assertFalse(position["real"])
        self.assertEqual(set(position), PAPER_KEYS)
        self.assertIn(KEY, self.engine.done)
        self.ml.assert_called_once()
        self.executor.buy_sol.assert_not_called()
        self.assertEqual(self.decisions(), [])

    def test_off_mode(self):
        self.engine.executor = None
        with patch.object(dex_bot, "LIVE_MODE", "off"):
            self.enter()
        self.assert_paper_entry()

    def test_quote_mode(self):
        with patch.object(dex_bot, "LIVE_MODE", "quote"):
            self.enter()
        self.assert_paper_entry()

    def test_non_live_arm_in_live_mode_even_with_halt_and_review(self):
        self.engine.halted = True
        self.engine.live_review["x|a"] = {"status": "needs_review"}
        with patch.object(self.engine, "_is_live_arm", return_value=False):
            self.enter()
        self.assert_paper_entry()

    def test_closed_gate_does_not_affect_paper_modes(self):
        with patch.object(dex_bot.live_gate, "LIVE_ENTRIES_APPROVED", False), \
             patch.object(dex_bot, "LIVE_MODE", "off"):
            self.enter()
        self.assert_paper_entry()


if __name__ == "__main__":
    unittest.main()
