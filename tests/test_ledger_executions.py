"""LIVE: zamiar przed wysłaniem, jedna nierozstrzygnięta sprzedaż, zamykanie, recovery."""

import sqlite3
import unittest

from ml.ml_base.trade_repository import (
    ExecutionBlocked,
    ExecutionResult,
    InvalidTransition,
    LedgerConflict,
    LedgerValidationError,
    UnknownPosition,
)
from tests.ledger_helpers import (
    LedgerTestCase,
    closed,
    confirmed,
    failed,
    intent,
    live,
    position,
)

HUGE = 2**90 + 12345  # daleko poza int64 i precyzją float


class IntentTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        self.repo.open_position(live())

    def test_intent_is_stored_before_any_trade_exists(self):
        result = self.repo.prepare_execution("L1", intent("e1", sig="s-pre", router="iris"))
        self.assertEqual((result.may_submit, result.status), (True, "prepared"))
        (stored,) = self.restart().executions("L1")
        self.assertEqual(
            (stored.status, stored.request_id, stored.blockhash, stored.sig,
             stored.last_valid_block_height, stored.planned_sol_lamports, stored.trade_id),
            ("prepared", "req-e1", "bh-e1", "s-pre", 500, 50_000_000, None))
        self.assertEqual([e.exec_id for e in self.repo.unresolved_executions()], ["e1"])

    def test_replayed_intent_never_permits_a_second_submission(self):
        self.repo.prepare_execution("L1", intent())
        for status in (None, "submitted", "unknown"):
            if status:
                self.repo.update_execution("e1", ExecutionResult(status))
            replay = self.restart().prepare_execution("L1", intent())
            self.assertFalse(replay.may_submit)
            self.assertEqual(replay.status, status or "prepared")
        self.assertEqual(self.count("trade_executions"), 1)

    def test_same_exec_id_with_other_data_conflicts(self):
        self.repo.prepare_execution("L1", intent())
        with self.assertRaises(LedgerConflict):
            self.repo.prepare_execution("L1", intent(blockhash="other"))

    def test_required_recovery_fields(self):
        for changes in (dict(blockhash=""), dict(request_id=None), dict(planned_sol_lamports=None),
                        dict(planned_sol_lamports=0), dict(planned_sol_lamports=1.5),
                        dict(planned_sol_lamports=-1), dict(planned_sol_lamports=True),
                        dict(planned_sol_lamports="1e9"), dict(slippage_bps=1.5)):
            with self.subTest(changes=changes), self.assertRaises(LedgerValidationError):
                self.repo.prepare_execution("L1", intent(**changes))
        self.assertEqual(self.count("trade_executions"), 0)

    def test_paper_and_unknown_positions_have_no_executions(self):
        self.repo.open_position(position("paper"))
        with self.assertRaises(InvalidTransition):
            self.repo.prepare_execution("paper", intent())
        with self.assertRaises(UnknownPosition):
            self.repo.prepare_execution("ghost", intent())
        with self.assertRaisesRegex(sqlite3.IntegrityError, "LIVE"):
            self.sql("INSERT INTO trade_executions(exec_id,position_id,side,status,request_id,"
                     "blockhash,created_at,updated_at) "
                     "VALUES ('x','paper','BUY','prepared','r','b',1,1)")

    def test_side_requires_matching_position_state(self):
        with self.assertRaises(InvalidTransition):
            self.repo.prepare_execution("L1", intent("s", "SELL"))
        self.repo.mark_closing("L1")
        with self.assertRaises(InvalidTransition):
            self.repo.prepare_execution("L1", intent("b", "BUY"))


class PrecisionTests(LedgerTestCase):
    def test_raw_amounts_are_exact_and_stored_as_text(self):
        self.repo.open_position(live())
        self.repo.prepare_execution("L1", intent(planned_sol_lamports=str(HUGE)))
        self.repo.update_execution("e1", confirmed("e1", token_amount=HUGE,
                                                   sol_lamports=2**63 + 1))
        stored = self.restart().executions("L1")[0]
        self.assertEqual((stored.planned_sol_lamports, stored.token_amount, stored.sol_lamports),
                         (HUGE, HUGE, 2**63 + 1))
        self.assertEqual(
            self.sql("SELECT typeof(token_amount), token_amount FROM trade_executions"),
            [("text", str(HUGE))])

    def test_float_amounts_are_rejected_by_api_and_database(self):
        self.repo.open_position(live())
        self.repo.prepare_execution("L1", intent())
        with self.assertRaises(LedgerValidationError):
            self.repo.update_execution("e1", confirmed("e1", token_amount=float(HUGE)))
        for bad in ("'1.5'", "'1e9'", "''", "'-3'"):
            with self.subTest(bad=bad), self.assertRaises(sqlite3.IntegrityError):
                self.sql(f"UPDATE trade_executions SET token_amount={bad}")


class SingleUnresolvedTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        self.live_with_buy()
        self.prepare_sell(exec_id="s1")

    def test_second_sale_is_blocked_while_first_is_unresolved(self):
        for status in ("prepared", "submitted", "unknown"):
            if status != "prepared":
                self.repo.update_execution("s1", ExecutionResult(status))
            with self.subTest(status=status), self.assertRaises(ExecutionBlocked):
                self.restart().prepare_execution("L1", intent("s2", "SELL"))
        self.assertEqual(self.count("trade_executions"), 2)

    def test_database_index_blocks_even_direct_sql(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("INSERT INTO trade_executions(exec_id,position_id,side,status,request_id,"
                     "blockhash,created_at,updated_at) "
                     "VALUES ('s2','L1','SELL','prepared','r9','b',1,1)")

    def test_new_sale_only_after_proven_failure(self):
        self.repo.update_execution("s1", failed("blockhash_expired"))
        self.assertTrue(self.repo.prepare_execution("L1", intent("s2", "SELL")).may_submit)

    def test_confirmed_sale_can_never_be_repeated(self):
        self.repo.update_execution("s1", confirmed("s1"))
        with self.assertRaises(ExecutionBlocked):
            self.repo.prepare_execution("L1", intent("s2", "SELL"))
        with self.assertRaises(ExecutionBlocked):
            self.repo.reopen_live("L1", {"why": "x"})
        with self.assertRaises(LedgerConflict):
            self.repo.update_execution("s1", failed())

    def test_failure_requires_chain_proof(self):
        for kind in (None, "timeout", "not_submitted"):
            evidence = None if kind is None else {"type": kind}
            with self.subTest(kind=kind), self.assertRaises(LedgerValidationError):
                self.repo.update_execution("s1", ExecutionResult("failed", evidence=evidence))
        self.assertEqual(self.repo.executions("L1")[-1].status, "prepared")
        with self.assertRaises(ExecutionBlocked):
            self.repo.prepare_execution("L1", intent("s2", "SELL"))


class ProgressAndConflictTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        self.repo.open_position(live())
        self.repo.prepare_execution("L1", intent())

    def test_replay_and_late_status_change_nothing(self):
        self.repo.update_execution("e1", ExecutionResult("unknown"))
        self.repo.update_execution("e1", confirmed("e1", token_amount=5))
        version = self.repo.version()
        for late in (ExecutionResult("submitted"), ExecutionResult("unknown"),
                     confirmed("e1", token_amount=5)):
            self.assertEqual(self.repo.update_execution("e1", late), "confirmed")
        self.assertEqual(self.repo.version(), version)

    def test_confirmation_requires_signature(self):
        with self.assertRaises(LedgerValidationError):
            self.repo.update_execution("e1", ExecutionResult("confirmed"))

    def test_contradiction_is_raised_and_durably_recorded(self):
        self.repo.update_execution("e1", confirmed("e1", token_amount=5))
        for result in (confirmed("e1", token_amount=6), failed(),
                       ExecutionResult("confirmed", sig="another")):
            with self.subTest(result=result), self.assertRaises(LedgerConflict):
                self.repo.update_execution("e1", result)
        stored = self.restart().executions("L1")[0]
        self.assertEqual((stored.status, stored.sig, stored.token_amount),
                         ("confirmed", "sig-e1", 5))
        self.assertEqual({c["kind"] for c in self.repo.conflicts()}, {"execution"})
        self.assertEqual(len(self.repo.conflicts()), 3)
        self.assertIn("conflict_recorded", [e["kind"] for e in self.repo.pending_events()])

    def test_signature_cannot_belong_to_two_executions(self):
        self.repo.update_execution("e1", confirmed("e1"))
        self.repo.open_position(live("L2"))
        self.repo.prepare_execution("L2", intent("e2"))
        with self.assertRaises(LedgerConflict):
            self.repo.update_execution("e2", ExecutionResult("confirmed", sig="sig-e1"))
        self.assertEqual(self.repo.executions("L2")[0].status, "prepared")

    def test_unknown_execution_cannot_be_updated(self):
        with self.assertRaises(UnknownPosition):
            self.repo.update_execution("ghost", failed())


class LiveCloseAndRecoveryTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        self.live_with_buy()

    def exit(self, **changes):
        return closed("L1", pnl_usd=None, pnl_sol=-0.01, **changes)

    def test_cannot_close_from_open(self):
        with self.assertRaises(InvalidTransition):
            self.repo.close_position(self.exit(writeoff_evidence={"x": 1}))

    def test_cannot_close_without_confirmed_sale_or_writeoff(self):
        self.repo.mark_closing("L1")
        with self.assertRaises(InvalidTransition):
            self.repo.close_position(self.exit())
        self.assertEqual(self.count("trades"), 0)

    def test_cannot_close_with_unresolved_sale_even_with_writeoff(self):
        self.prepare_sell()
        for changes in ({}, {"writeoff_evidence": {"x": 1}}):
            with self.assertRaises(ExecutionBlocked):
                self.repo.close_position(self.exit(**changes))

    def test_confirmed_sale_closes_and_links_executions(self):
        self.prepare_sell()
        self.repo.update_execution("L1-sell", confirmed("L1-sell"))
        with self.assertRaises(LedgerConflict):
            self.repo.close_position(self.exit(writeoff_evidence={"x": 1}))
        tid = self.repo.close_position(self.exit()).trade_id
        record = self.repo.get(tid)
        self.assertEqual(record.closure,
                         {"type": "confirmed_sale", "exec_id": "L1-sell", "sig": "sig-L1-sell"})
        self.assertEqual({e.trade_id for e in self.repo.executions("L1")}, {tid})
        self.assertFalse(self.repo.close_position(self.exit()).created)
        self.assertEqual(self.repo.check_consistency(), [])
        self.assertEqual(self.repo.live_entry_blockers(), [])

    def test_writeoff_is_explicit_and_recorded(self):
        self.repo.mark_closing("L1")
        tid = self.repo.close_position(
            self.exit(writeoff_evidence={"checked": "portfel"})).trade_id
        self.assertEqual(self.repo.get(tid).closure,
                         {"type": "writeoff", "evidence": {"checked": "portfel"}})
        self.assertEqual(self.repo.check_consistency(), [])

    def test_lost_sale_proof_is_detected(self):
        self.prepare_sell()
        self.repo.update_execution("L1-sell", confirmed("L1-sell"))
        self.repo.close_position(self.exit())
        self.sql("DELETE FROM trade_executions WHERE side='SELL'")
        self.assertTrue(any("bez potwierdzonej" in p for p in self.repo.check_consistency()))

    def test_recovery_never_reopens_live_automatically(self):
        self.repo.open_position(position("paper"))
        self.repo.mark_closing("paper")
        self.repo.mark_closing("L1")                      # bez sprzedaży
        self.live_with_buy("L2")
        self.prepare_sell("L2")                           # nierozstrzygnięta
        self.live_with_buy("L3")
        self.prepare_sell("L3")
        self.repo.update_execution("L3-sell", confirmed("L3-sell"))
        report = self.restart().recover_closing()
        self.assertEqual(
            (report.reopened, sorted(report.needs_review), report.needs_close, report.closed),
            (["paper"], ["L1", "L2"], ["L3"], []))
        states = {e.position.position_id: e.status for e in self.repo.load_open_positions()}
        self.assertEqual(states, {"paper": "OPEN", "L1": "CLOSING", "L2": "CLOSING",
                                  "L3": "CLOSING"})
        self.assertTrue(self.repo.live_entry_blockers())

    def test_reopen_live_needs_evidence_and_no_live_sale(self):
        self.prepare_sell()
        with self.assertRaises(ExecutionBlocked):
            self.repo.reopen_live("L1", {"why": "x"})
        self.repo.update_execution("L1-sell", failed())
        with self.assertRaises(LedgerValidationError):
            self.repo.reopen_live("L1", {})
        self.repo.reopen_live("L1", {"why": "blockhash wygasł"})
        entry = self.repo.load_open_positions()[0]
        self.assertEqual(entry.status, "OPEN")
        self.assertIn("blockhash wygasł",
                      self.sql("SELECT payload_json FROM position_journal")[0][0])
        self.assertTrue(self.prepare_sell(exec_id="retry").may_submit)

    def test_live_position_with_possible_tokens_cannot_be_abandoned(self):
        with self.assertRaises(ExecutionBlocked):
            self.repo.abandon_position("L1", "x")
        self.repo.open_position(live("L2"))
        self.repo.prepare_execution("L2", intent("e2"))
        with self.assertRaises(ExecutionBlocked):
            self.repo.abandon_position("L2", "x")
        self.repo.update_execution("e2", failed("onchain_error"))
        self.repo.abandon_position("L2", "kupno nieudane")
        self.assertEqual([e.position.position_id for e in self.repo.load_open_positions()],
                         ["L1"])

    def test_audit_survives_later_updates(self):
        self.repo.mark_closing("L1")
        self.repo.reopen_live("L1", {"why": "pierwsze"})
        self.repo.update_open_position(live(name="NOWA"))
        payload = self.sql("SELECT payload_json FROM position_journal")[0][0]
        self.assertIn("reopen_live", payload)
        self.assertIn("NOWA", payload)


if __name__ == "__main__":
    unittest.main()
