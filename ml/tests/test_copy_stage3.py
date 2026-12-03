"""Stage 3 — copy decisions, sizing and the central Risk Engine gate.

All tests are offline and deterministic. No signing, swaps, HTTP or wallet
balance changes occur here.
"""

import os
import tempfile
import time
import unittest
from pathlib import Path

from ml.ml_base import copy_trading as ct
from ml.ml_base import jupiter_quote as jq
from ml.ml_base.wallet import DATA_QUALITY_OK, FINALITY_CONFIRMED

try:
    import dex_bot
except Exception:  # pragma: no cover - Engine tests are skipped if import fails
    dex_bot = None

TOKEN = "Token111111111111111111111111111111111111"
WALLET = "Wallet111111111111111111111111111111111111"


def make_signal(event_type=ct.EVENT_BUY, token=TOKEN, **fields):
    now = time.time()
    base = {
        "signal_id": "sig-" + str(len(fields) + 1),
        "event_id": "evt-" + str(len(fields) + 2),
        "address": WALLET,
        "token": token,
        "action": ct.ACTION_BUY if event_type == ct.EVENT_BUY else ct.ACTION_SELL,
        "event_type": event_type,
        "data_quality": DATA_QUALITY_OK,
        "finality_status": FINALITY_CONFIRMED,
        "observed_at": now,
        "ts": now,
        "signature": "sig1",
        "token_amount": 10.0,
        "source_balance_before": 0.0 if event_type == ct.EVENT_BUY else 20.0,
        "source_balance_after": 10.0 if event_type == ct.EVENT_BUY else 10.0,
        "confidence": "low",
    }
    base.update(fields)
    return ct.CopySignal(
        address=base.pop("address"), token=base.pop("token"),
        action=base.pop("action"), **base)


def make_quote(amount_raw, token=TOKEN, **fields):
    base = {
        "status": jq.STATUS_OK,
        "acceptable": True,
        "amount_raw": int(amount_raw),
        "input_mint": ct.SOL_MINT,
        "output_mint": token,
        "price_impact_pct": 0.1,
        "quote_age_ms": 100,
        "quote_id": "quote-1",
        "reason_codes": [],
    }
    base.update(fields)
    return jq.QuoteResult(**base)


class TestDecisionBasics(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = str(Path(self.tmp.name) / "copy.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_authorizer_is_rejected_and_persisted(self):
        engine = ct.CopyDecisionEngine(db_path=self.db)
        sig = make_signal()
        plan = engine.plan(sig)
        decision = engine.decide(sig, quote=make_quote(plan["amount_raw"]),
                                 plan=plan)
        self.assertEqual(decision["decision"], ct.DECISION_REJECT_RISK)
        self.assertIn(ct.REASON_NO_RISK_AUTHORIZER,
                      decision["reason_codes"])
        saved = ct.list_copy_decisions(db_path=self.db)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["decision"], ct.DECISION_REJECT_RISK)
        self.assertEqual(saved[0]["risk_approved"], 0)

    def test_approved_buy_uses_exact_quote_and_is_auditable(self):
        approved = lambda proposal, mode=None: {
            "approved": True, "reason_codes": [], "mode": mode}
        engine = ct.CopyDecisionEngine(
            risk_authorizer=approved, db_path=self.db, fixed_sol=0.05)
        sig = make_signal()
        plan = engine.plan(sig)
        self.assertEqual(plan["amount_raw"], 50_000_000)
        decision = engine.decide(sig, quote=make_quote(plan["amount_raw"]),
                                 plan=plan)
        self.assertEqual(decision["decision"], ct.DECISION_COPY_BUY)
        self.assertTrue(decision["risk_approved"])
        self.assertEqual(decision["amount_raw"], "50000000")
        self.assertEqual(decision["quote_id"], "quote-1")
        self.assertEqual(decision["event_id"], sig["event_id"])
        self.assertIn("COPY_DECISION", [
            r["action"] for r in self._audit_rows()])

    def _audit_rows(self):
        from ml.ml_base.store import connect
        con = connect(self.db)
        try:
            return [dict(r) for r in con.execute(
                "SELECT action FROM copy_audit_events")]
        finally:
            con.close()

    def test_risk_rejection_propagates_reason_codes(self):
        rejected = lambda proposal, mode=None: {
            "approved": False, "reason_codes": ["MAX_EXPOSURE"]}
        engine = ct.CopyDecisionEngine(risk_authorizer=rejected, db_path=self.db)
        sig = make_signal()
        plan = engine.plan(sig)
        decision = engine.decide(sig, quote=make_quote(plan["amount_raw"]),
                                 plan=plan)
        self.assertEqual(decision["decision"], ct.DECISION_REJECT_RISK)
        self.assertIn("MAX_EXPOSURE", decision["reason_codes"])
        self.assertFalse(decision["risk_approved"])

    def test_paused_wallet_ignore(self):
        engine = ct.CopyDecisionEngine(
            risk_authorizer=lambda p, mode=None: {"approved": True},
            db_path=self.db)
        decision = engine.decide(make_signal(), context={"wallet_status": "PAUSED"})
        self.assertEqual(decision["decision"], ct.DECISION_IGNORE)
        self.assertIn(ct.REASON_WALLET_PAUSED, decision["reason_codes"])

    def test_live_mode_is_always_rejected(self):
        engine = ct.CopyDecisionEngine(
            risk_authorizer=lambda p, mode=None: {"approved": True},
            db_path=self.db, mode="LIVE")
        decision = engine.decide(make_signal())
        self.assertEqual(decision["decision"], ct.DECISION_REJECT_RISK)
        self.assertEqual(decision["reason_codes"], [ct.REASON_LIVE_DISABLED])

    def test_stale_and_unsupported_events_are_not_copied(self):
        engine = ct.CopyDecisionEngine(
            risk_authorizer=lambda p, mode=None: {"approved": True},
            db_path=self.db)
        stale = make_signal(observed_at=time.time() - 500, ts=time.time() - 500)
        self.assertEqual(engine.decide(stale)["decision"],
                         ct.DECISION_REJECT_STALE)
        transfer = make_signal(event_type=ct.EVENT_TRANSFER,
                               action=ct.ACTION_TRANSFER)
        transfer["token"] = None
        self.assertEqual(engine.decide(transfer)["decision"],
                         ct.DECISION_REJECT_UNSUPPORTED_EVENT)

    def test_quote_quality_gates(self):
        engine = ct.CopyDecisionEngine(
            risk_authorizer=lambda p, mode=None: {"approved": True},
            db_path=self.db)
        sig = make_signal()
        plan = engine.plan(sig)
        cases = [
            (None, ct.REASON_NO_QUOTE),
            (make_quote(plan["amount_raw"], status=jq.STATUS_NO_ROUTE,
                        acceptable=False), ct.REASON_NO_QUOTE),
            (make_quote(plan["amount_raw"], quote_age_ms=60000),
             ct.REASON_QUOTE_STALE),
            (make_quote(plan["amount_raw"] + 1), ct.REASON_QUOTE_MISMATCH),
            (make_quote(plan["amount_raw"], output_mint="Other"),
             ct.REASON_QUOTE_MISMATCH),
            (make_quote(plan["amount_raw"], price_impact_pct=25),
             ct.REASON_PRICE_IMPACT),
        ]
        for quote, reason in cases:
            with self.subTest(reason=reason):
                decision = engine.decide(sig, quote=quote, plan=plan)
                self.assertEqual(decision["decision"], ct.DECISION_WAIT_FOR_DATA)
                self.assertIn(reason, decision["reason_codes"])

    def test_decision_replay_is_idempotent(self):
        engine = ct.CopyDecisionEngine(
            risk_authorizer=lambda p, mode=None: {"approved": True},
            db_path=self.db)
        sig = make_signal()
        plan = engine.plan(sig)
        first = engine.decide(sig, quote=make_quote(plan["amount_raw"]), plan=plan)
        second = engine.decide(sig, quote=make_quote(plan["amount_raw"]), plan=plan)
        ct.record_copy_decision(first, db_path=self.db)
        ct.record_copy_decision(second, db_path=self.db)
        rows = ct.list_copy_decisions(db_path=self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["decision_id"], ct.record_copy_decision(
            second, db_path=self.db))


class TestSizing(unittest.TestCase):
    def test_all_policies(self):
        sig = make_signal(amount_usd=40.0)
        ctx = {"sol_usd": 200.0, "copy_capital_sol": 1.0,
               "risk_budget_usd": 5.0}
        cases = [
            (ct.SIZING_FIXED_AMOUNT, 0.05),
            (ct.SIZING_SOURCE_RATIO, 40 * 0.1 / 200),
            (ct.SIZING_PORTFOLIO_PERCENT, 1.0 * 0.05),
            (ct.SIZING_RISK_BASED, 5.0 / 200),
        ]
        for policy, expected in cases:
            with self.subTest(policy=policy):
                plan = ct.plan_copy_size(sig, policy=policy, context=ctx)
                self.assertAlmostEqual(
                    plan["amount_raw"] / ct.LAMPORTS_PER_SOL, expected, places=6)
                self.assertEqual(plan["input_mint"], ct.SOL_MINT)
                self.assertEqual(plan["output_mint"], TOKEN)

    def test_missing_context_is_wait_not_guess(self):
        sig = make_signal()
        for policy in (ct.SIZING_SOURCE_RATIO, ct.SIZING_PORTFOLIO_PERCENT):
            plan = ct.plan_copy_size(sig, policy=policy, context={})
            self.assertEqual(plan["error"], ct.REASON_NO_SIZING_DATA)

    def test_partial_and_full_sell_use_real_copy_position(self):
        partial = make_signal(event_type=ct.EVENT_REDUCE)
        plan = ct.plan_copy_size(partial, position={"qty_raw": 1000})
        self.assertEqual(plan["amount_raw"], 500)
        self.assertEqual(plan["decision"], ct.DECISION_COPY_PARTIAL_SELL)
        self.assertEqual(plan["input_mint"], TOKEN)
        self.assertEqual(plan["output_mint"], ct.SOL_MINT)
        full = make_signal(event_type=ct.EVENT_CLOSE)
        plan = ct.plan_copy_size(full, position={"qty_raw": 1000})
        self.assertEqual(plan["amount_raw"], 1000)
        self.assertEqual(plan["decision"], ct.DECISION_COPY_SELL)

    def test_sell_without_position_or_ratio_waits(self):
        reduce = make_signal(event_type=ct.EVENT_REDUCE)
        self.assertEqual(ct.plan_copy_size(reduce)["error"],
                         ct.REASON_NO_POSITION)
        unknown_ratio = make_signal(
            event_type=ct.EVENT_REDUCE, source_balance_before=None)
        self.assertEqual(
            ct.plan_copy_size(unknown_ratio, position={"qty_raw": 1000})["error"],
            ct.REASON_NO_SIZING_DATA)


class TestEngineRiskAuthority(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = str(Path(self.tmp.name) / "copy.sqlite3")
        self.engine = None
        if dex_bot is not None:
            self.engine = dex_bot.Engine(persist=False, executor=None)

    def tearDown(self):
        self.tmp.cleanup()

    def valid_proposal(self, **overrides):
        proposal = {
            "signal": {}, "event_id": "e", "address": WALLET, "token": TOKEN,
            "amount_raw": 50_000_000, "amount_sol": 0.05,
            "input_mint": ct.SOL_MINT, "output_mint": TOKEN,
            "fraction": None, "price_impact_pct": 0.1, "quote_age_ms": 100,
        }
        proposal.update(overrides)
        return proposal

    @unittest.skipIf(dex_bot is None, "dex_bot import unavailable")
    def test_engine_approves_valid_paper_proposal(self):
        result = self.engine.authorize_copy_trade(self.valid_proposal(),
                                                  mode="PAPER")
        self.assertTrue(result["approved"])
        self.assertEqual(result["reason_codes"], [])

    @unittest.skipIf(dex_bot is None, "dex_bot import unavailable")
    def test_engine_rejects_live_and_halted(self):
        self.assertFalse(self.engine.authorize_copy_trade(
            self.valid_proposal(), mode="LIVE")["approved"])
        halted = dex_bot.Engine(persist=False, executor=None)
        halted.halted = True
        halted.halt_reasons = {"net"}
        result = halted.authorize_copy_trade(self.valid_proposal(), mode="PAPER")
        self.assertFalse(result["approved"])
        self.assertIn("net", result["reason_codes"])

    @unittest.skipIf(dex_bot is None, "dex_bot import unavailable")
    def test_engine_enforces_exposure_impact_and_quote_age(self):
        cases = [
            ({"amount_sol": 1.0}, "MAX_ORDER_SIZE"),
            ({"price_impact_pct": 25}, "MAX_PRICE_IMPACT"),
            ({"quote_age_ms": 60000}, "MAX_QUOTE_AGE"),
            ({"amount_sol": 0.0}, "INVALID_AMOUNT"),
        ]
        for override, reason in cases:
            with self.subTest(reason=reason):
                result = self.engine.authorize_copy_trade(
                    self.valid_proposal(**override), mode="PAPER")
                self.assertFalse(result["approved"])
                self.assertIn(reason, result["reason_codes"])

    @unittest.skipIf(dex_bot is None, "dex_bot import unavailable")
    def test_engine_wired_decider_uses_no_signer(self):
        self.assertIsNotNone(self.engine._copy_decider)
        self.assertIs(self.engine._copy_decider.risk_authorizer.__self__,
                      self.engine)
        source = Path(ct.__file__).read_text(encoding="utf-8")
        for forbidden in ("Keypair", "VersionedTransaction", "send_transaction",
                          "buy_sol", "sell_all"):
            self.assertNotIn(forbidden, source)

    def test_decide_signals_persists_every_result(self):
        engine = ct.CopyDecisionEngine(
            risk_authorizer=self.engine.authorize_copy_trade if self.engine
            else lambda p, mode=None: {"approved": True},
            db_path=self.db)
        sig = make_signal()
        decisions = engine.decide_signals([sig], context={},
                                          quote_client=None)
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["decision"], ct.DECISION_WAIT_FOR_DATA)
        rows = ct.list_copy_decisions(db_path=self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["decision"], ct.DECISION_WAIT_FOR_DATA)


if __name__ == "__main__":
    unittest.main()
