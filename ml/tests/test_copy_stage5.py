"""Stage 5 — Live adapter contract tests. OFFLINE / MOCK ONLY.

No test signs bytes, reads a key, contacts Jupiter/RPC or submits a real
transaction. The only execution path tested uses injected doubles.
"""

import os
import tempfile
import unittest

from ml.ml_base import copy_live as cl


SOL = "So11111111111111111111111111111111111111112"
TOKEN = "Token111111111111111111111111111111111111111"


class Stage5Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = os.path.join(self.tmp.name, "live.sqlite3")
        self.now = 1_700_000_000.0

    def tearDown(self):
        self.tmp.cleanup()

    def decision(self, **overrides):
        d = {
            "decision_id": "decision-1",
            "event_id": "event-1",
            "signal_id": "signal-1",
            "address": "wallet-1",
            "token": TOKEN,
            "decision": "COPY_BUY",
            "mode": cl.MODE_LIVE_ARMED,
            "risk_approved": True,
            "amount_raw": "50000000",
            "sizing": {
                "input_mint": SOL, "output_mint": TOKEN,
                "amount_raw": "50000000", "fraction": 1.0,
            },
            "quote": self.quote(),
        }
        d.update(overrides)
        return d

    def quote(self, **overrides):
        q = {
            "status": "OK", "acceptable": True, "signable": False,
            "taker_sent": False, "quote_id": "quote-1",
            "input_mint": SOL, "output_mint": TOKEN,
            "amount_raw": "50000000", "out_amount_raw": "1000000",
            "price_impact_pct": 0.4, "quote_age_ms": 1000,
            "route": [{"via": "test"}],
        }
        q.update(overrides)
        return q

    def adapter(self, **kwargs):
        kwargs.setdefault("db_path", self.db)
        return cl.LiveExecutionAdapter(**kwargs)

    def active_adapter(self, **kwargs):
        kwargs.setdefault("db_path", self.db)
        kwargs["enabled"] = True
        signer = kwargs.setdefault("signer", cl.MockSigner("sig-1"))
        kwargs.setdefault("order_provider", cl.MockOrderProvider())
        kwargs.setdefault("submitter", cl.MockSubmitter({
            "status": "Success", "code": 0, "signature": "sig-1",
            "confirmed": True, "out_amount_raw": "999000"}))
        return self.adapter(**kwargs), signer

    def test_default_health_is_blocked(self):
        a = self.adapter()
        h = a.health()
        self.assertFalse(h["live_ready"])
        self.assertEqual(h["key_status"], cl.KEY_STATUS_BLOCKED)
        self.assertIn(cl.R_DISABLED, h["reasons"])
        self.assertIn(cl.R_NO_SIGNER, h["reasons"])

    def test_jupiter_exec_has_live_wrappers(self):
        import jupiter_exec
        self.assertTrue(callable(getattr(jupiter_exec.Jupiter, "buy_sol", None)))
        self.assertTrue(callable(getattr(jupiter_exec.Jupiter, "sell_all", None)))

    def test_buy_sol_delegates_to_swap_with_lamports(self):
        import jupiter_exec

        class Fake:
            def swap(self, inp, out, amount, slippage_bps=None):
                self.args = (inp, out, amount, slippage_bps)
                return {"ok": True}

        f = Fake()
        res = jupiter_exec.Jupiter.buy_sol(f, TOKEN, 0.05)
        self.assertTrue(res["ok"])
        self.assertEqual(f.args, (jupiter_exec.SOL, TOKEN, 50_000_000, None))

    def test_sell_all_rejects_empty_balance(self):
        import jupiter_exec

        class Fake:
            def token_balance(self, mint):
                return 0

        with self.assertRaises(jupiter_exec.JupiterError):
            jupiter_exec.Jupiter.sell_all(Fake(), TOKEN)

    def test_default_execute_never_signs_or_submits(self):
        a = self.adapter()
        r = a.execute(self.decision(), now=self.now)
        self.assertEqual(r["status"], cl.S_BLOCKED)
        self.assertFalse(r["signed"])
        self.assertFalse(r["submitted"])
        self.assertIn(cl.R_DISABLED, r["reason_codes"])
        self.assertEqual(a.list_orders(), [])

    def test_prepare_requires_risk_approval(self):
        a, signer = self.active_adapter()
        r = a.prepare_intent(self.decision(risk_approved=False), now=self.now)
        self.assertFalse(r["approved"])
        self.assertIn(cl.R_NOT_APPROVED, r["reason_codes"])
        self.assertEqual(signer.calls, [])

    def test_live_disabled_mode_is_rejected(self):
        a, _ = self.active_adapter()
        r = a.prepare_intent(self.decision(mode=cl.MODE_LIVE_DISABLED), now=self.now)
        self.assertFalse(r["approved"])
        self.assertIn(cl.R_MODE, r["reason_codes"])

    def test_stale_quote_rejected(self):
        a, _ = self.active_adapter()
        d = self.decision(quote=self.quote(quote_age_ms=60_000))
        r = a.prepare_intent(d, now=self.now)
        self.assertFalse(r["approved"])
        self.assertIn(cl.R_STALE_QUOTE, r["reason_codes"])

    def test_quote_mismatch_rejected(self):
        a, _ = self.active_adapter()
        d = self.decision(quote=self.quote(output_mint=SOL))
        r = a.prepare_intent(d, now=self.now)
        self.assertFalse(r["approved"])
        self.assertIn(cl.R_QUOTE_MISMATCH, r["reason_codes"])

    def test_intent_idempotent_across_restart(self):
        a, signer = self.active_adapter()
        d = self.decision()
        first = a.execute(d, now=self.now)
        self.assertEqual(first["status"], cl.S_CONFIRMED)
        self.assertEqual(len(signer.calls), 1)
        a2, signer2 = self.active_adapter(signer=cl.MockSigner("sig-2"))
        second = a2.execute(d, now=self.now + 1)
        self.assertIn(cl.R_IDEMPOTENT, second["reason_codes"])
        self.assertEqual(signer2.calls, [])

    def test_kill_switch_blocks_new_entries(self):
        a, signer = self.active_adapter()
        a.kill_switch.activate("hard-limit", "risk_engine", now=self.now)
        r = a.execute(self.decision(), now=self.now + 1)
        self.assertEqual(r["status"], cl.S_BLOCKED)
        self.assertIn(cl.R_KILL_SWITCH, r["reason_codes"])
        self.assertEqual(signer.calls, [])
        a2, _ = self.active_adapter()
        self.assertTrue(a2.kill_switch.is_active())
        a2.kill_switch.clear("authorized", "manual", now=self.now + 2)
        self.assertFalse(self.adapter().kill_switch.is_active())

    def test_mock_execution_reaches_confirmed_and_persists_fill(self):
        a, signer = self.active_adapter()
        r = a.execute(self.decision(), now=self.now)
        self.assertEqual(r["status"], cl.S_CONFIRMED)
        self.assertEqual(r["signature"], "sig-1")
        self.assertEqual(len(signer.calls), 1)
        self.assertEqual(a.list_orders()[0]["status"], cl.S_CONFIRMED)
        self.assertEqual(len(a.list_reconciliations()), 0)

    def test_submit_timeout_requires_reconciliation_no_retry(self):
        class Boom:
            def submit(self, signed, intent):
                raise TimeoutError("timeout")

        a, signer = self.active_adapter(submitter=Boom())
        r = a.execute(self.decision(), now=self.now)
        self.assertEqual(r["status"], cl.S_RECON_REQUIRED)
        self.assertIn(cl.R_RECON_REQUIRED, r["reason_codes"])
        self.assertEqual(len(signer.calls), 1)
        r2 = a.execute(self.decision(), now=self.now + 1)
        self.assertIn(cl.R_IDEMPOTENT, r2["reason_codes"])

    def test_failed_submit_gives_no_fill(self):
        submitter = cl.MockSubmitter({"status": "Failed", "code": 1,
                                      "confirmed": False})
        a, signer = self.active_adapter(submitter=submitter)
        r = a.execute(self.decision(), now=self.now)
        self.assertEqual(r["status"], cl.S_FAILED)
        self.assertIn(cl.R_UNCONFIRMED, r["reason_codes"])

    def test_reconciliation_mismatch_and_match(self):
        a, _ = self.active_adapter()
        a.execute(self.decision(), now=self.now)
        iid = a.list_orders()[0]["intent_id"]
        bad = a.reconcile(iid, 0, 500, expected_qty_raw=1000, now=self.now + 1)
        self.assertEqual(bad["status"], cl.S_RECON_REQUIRED)
        self.assertIn(cl.R_MISMATCH, bad["reason_codes"])
        good = a.reconcile(iid, 0, 1000, expected_qty_raw=1000, now=self.now + 2)
        self.assertEqual(good["status"], cl.S_FINALIZED)
        self.assertEqual(len(a.list_reconciliations()), 2)

    def test_reconcile_unknown_balance_is_fail_closed(self):
        a, _ = self.active_adapter()
        a.execute(self.decision(), now=self.now)
        iid = a.list_orders()[0]["intent_id"]
        r = a.reconcile(iid, None, "bad", expected_qty_raw=1000, now=self.now + 1)
        self.assertEqual(r["status"], cl.S_UNKNOWN)
        self.assertIn(cl.R_RECON_REQUIRED, r["reason_codes"])

    def test_decision_engine_rejects_live_mode(self):
        from ml.ml_base.copy_trading import CopyDecisionEngine, MODE_LIVE
        seen = []

        def risk(proposal, mode="PAPER"):
            seen.append(mode)
            return {"approved": True, "reason_codes": []}

        e = CopyDecisionEngine(risk_authorizer=risk, db_path=self.db,
                               mode=MODE_LIVE)
        d = self.decision()
        d["data_quality"] = "OK"
        d["finality_status"] = "confirmed"
        d["observed_at"] = self.now
        d["event_type"] = "BUY"
        r = e.decide(d, quote=self.quote(), now=self.now)
        self.assertEqual(r["decision"], "REJECT_RISK")
        self.assertIn("LIVE_DISABLED", r["reason_codes"])
        self.assertEqual(seen, [])

    def test_module_has_no_real_signer_or_execute_path(self):
        with open(cl.__file__, encoding="utf-8") as fh:
            src = fh.read()
        forbidden = ("Keypair", "VersionedTransaction", "load_keypair",
                     "requests.post", "/execute", "WALLET_PRIVATE_KEY")
        for token in forbidden:
            self.assertNotIn(token, src, token)
        self.assertEqual(len([n for n in dir(cl.LiveExecutionAdapter)
                              if n in ("buy_sol", "sell_all", "sign_transaction")]), 0)


if __name__ == "__main__":
    unittest.main()
