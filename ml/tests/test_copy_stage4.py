"""Stage 4 — realistic Paper fills and a separate Paper position ledger.

Every test is offline and deterministic. No HTTP request, signature, swap or
wallet mutation occurs. This suite proves that Paper fills come only from
risk-approved decisions plus verified quotes.
"""

import tempfile
import unittest
from pathlib import Path

from ml.ml_base import copy_trading as ct
from ml.ml_base import copy_paper as cp

TOKEN = "Token111111111111111111111111111111111111"
WALLET = "Wallet111111111111111111111111111111111111"
SOL = ct.SOL_MINT
BUY_RAW = 50_000_000
TOKEN_OUT = 1_000_000
SELL_OUT = 60_000_000


def make_decision(event_id, action="BUY", amount_raw=BUY_RAW,
                  out_raw=TOKEN_OUT, *, approved=True, quote_age_ms=100,
                  quote_id="quote-paper", fee_lamports=5000):
    is_buy = action == "BUY"
    sizing = {
        "input_mint": SOL if is_buy else TOKEN,
        "output_mint": TOKEN if is_buy else SOL,
        "amount_raw": int(amount_raw),
        "fraction": 1.0,
    }
    decision = {
        "decision_id": "decision-" + event_id,
        "event_id": event_id,
        "signal_id": "signal-" + event_id,
        "address": WALLET,
        "token": TOKEN,
        "mode": ct.MODE_PAPER,
        "decision": ct.DECISION_COPY_BUY if is_buy else ct.DECISION_COPY_SELL,
        "risk_approved": approved,
        "sizing": sizing,
        "amount_raw": str(int(amount_raw)),
        "quote_id": quote_id,
        "reason_codes": ["BALANCE_DELTA_OK"],
    }
    decision["quote"] = {
        "status": "OK", "acceptable": True, "signable": False,
        "taker_sent": False, "quote_id": quote_id,
        "input_mint": sizing["input_mint"],
        "output_mint": sizing["output_mint"],
        "amount_raw": str(int(amount_raw)),
        "out_amount_raw": str(int(out_raw)),
        "quote_age_ms": quote_age_ms,
        "price_impact_pct": 0.1,
        "fee_bps": 10,
        "signature_fee_lamports": fee_lamports,
        "prioritization_fee_lamports": 0,
        "rent_fee_lamports": 0,
        "platform_fee": {"amount": 0, "mint": SOL},
        "reason_codes": [],
    }
    return decision


class TestPaperExecution(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = str(Path(self.tmp.name) / "paper.sqlite3")
        self.adapter = cp.PaperExecutionAdapter(
            db_path=self.db, detection_latency_sec=2.0,
            execution_latency_sec=1.0, slippage_haircut_bps=50.0,
            now=lambda: 1_700_000_000.0)
        self.positions = cp.PaperPositionManager(db_path=self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def buy(self, event_id="evt-buy", out_raw=TOKEN_OUT, haircut_bps=50.0):
        adapter = cp.PaperExecutionAdapter(
            db_path=self.db, slippage_haircut_bps=haircut_bps,
            now=lambda: 1_700_000_000.0)
        return adapter.execute(make_decision(event_id, "BUY", out_raw=out_raw))

    def test_buy_creates_explicit_simulated_fill_and_position(self):
        fill = self.buy()
        self.assertEqual(fill["status"], cp.FILL_STATUS_FILLED)
        self.assertEqual(fill["provenance"], cp.FILL_PROVENANCE)
        self.assertEqual(fill["side"], "BUY")
        self.assertEqual(fill["qty_raw"], "995000")
        self.assertAlmostEqual(fill["fee_sol"], 0.000005)
        self.assertAlmostEqual(fill["slippage_cost_sol"], 0.00025)
        positions = self.positions.positions(address=WALLET)
        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]["qty_raw"], "995000")
        self.assertAlmostEqual(positions[0]["avg_entry_sol"], 0.05 / 995000)
        self.assertEqual(len(self.positions.ledger()), 1)

    def test_replaying_same_decision_does_not_create_a_second_fill(self):
        first = self.buy()
        second = self.adapter.execute(make_decision("evt-buy", "BUY",
                                                    out_raw=TOKEN_OUT))
        self.assertTrue(second.get("replay"))
        self.assertEqual(first["fill_id"], second["fill_id"])
        self.assertEqual(len(self.positions.fills()), 1)
        self.assertEqual(self.positions.positions()[0]["qty_raw"], "995000")

    def test_full_sell_realizes_net_pnl_after_fees_and_slippage(self):
        self.buy()
        fill = self.adapter.execute(make_decision(
            "evt-sell", "SELL", amount_raw=995_000, out_raw=SELL_OUT))
        self.assertEqual(fill["status"], cp.FILL_STATUS_FILLED)
        self.assertEqual(fill["side"], "SELL")
        self.assertAlmostEqual(fill["gross_pnl_sol"], 0.0097, places=8)
        self.assertAlmostEqual(fill["fee_sol"], 0.000005)
        self.assertAlmostEqual(fill["realized_pnl_sol"], 0.009695, places=8)
        pos = self.positions.positions(include_closed=True)[0]
        self.assertEqual(pos["qty_raw"], "0")
        self.assertEqual(pos["status"], cp.POSITION_CLOSED)

    def test_partial_sell_keeps_remaining_position(self):
        self.buy()
        decision = make_decision("evt-partial", "SELL", amount_raw=497_500,
                                 out_raw=30_000_000)
        decision["decision"] = ct.DECISION_COPY_PARTIAL_SELL
        fill = self.adapter.execute(decision)
        self.assertEqual(fill["status"], cp.FILL_STATUS_FILLED)
        positions = self.positions.positions()
        self.assertEqual(positions[0]["qty_raw"], "497500")
        self.assertEqual(positions[0]["status"], cp.POSITION_PARTIAL)

    def test_stale_quote_never_fills(self):
        decision = make_decision("evt-stale", "BUY", quote_age_ms=60_000)
        fill = self.adapter.execute(decision)
        self.assertEqual(fill["status"], "NO_FILL")
        self.assertIn(cp.R_QUOTE_STALE, fill["reason_codes"])
        self.assertEqual(len(self.positions.fills()), 0)

    def test_quote_for_different_amount_never_fills(self):
        decision = make_decision("evt-mismatch", "BUY")
        decision["quote"]["amount_raw"] = str(BUY_RAW + 1)
        fill = self.adapter.execute(decision)
        self.assertEqual(fill["status"], "NO_FILL")
        self.assertIn(cp.R_QUOTE_MISMATCH, fill["reason_codes"])

    def test_unapproved_decision_never_fills(self):
        decision = make_decision("evt-unapproved", "BUY", approved=False)
        fill = self.adapter.execute(decision)
        self.assertEqual(fill["status"], "NO_FILL")
        self.assertIn(cp.R_NOT_APPROVED, fill["reason_codes"])

    def test_rejected_decision_never_fills(self):
        decision = make_decision("evt-rejected", "BUY")
        decision["decision"] = ct.DECISION_REJECT_RISK
        fill = self.adapter.execute(decision)
        self.assertEqual(fill["status"], "NO_FILL")
        self.assertIn(cp.R_UNSUPPORTED_DECISION, fill["reason_codes"])

    def test_sell_without_position_is_not_fabricated(self):
        fill = self.adapter.execute(make_decision("evt-nopos", "SELL",
                                                  amount_raw=1000,
                                                  out_raw=1_000_000))
        self.assertEqual(fill["status"], "NO_FILL")
        self.assertIn(cp.R_NO_POSITION, fill["reason_codes"])
        self.assertEqual(len(self.positions.fills()), 0)

    def test_sell_more_than_owned_never_fills(self):
        self.buy()
        fill = self.adapter.execute(make_decision("evt-too-much", "SELL",
                                                  amount_raw=995_001,
                                                  out_raw=SELL_OUT))
        self.assertEqual(fill["status"], "NO_FILL")
        self.assertIn(cp.R_INSUFFICIENT_QTY, fill["reason_codes"])

    def test_restart_restores_paper_position_from_sqlite(self):
        self.buy()
        new_manager = cp.PaperPositionManager(db_path=self.db)
        self.assertEqual(new_manager.positions()[0]["qty_raw"], "995000")
        new_adapter = cp.PaperExecutionAdapter(db_path=self.db)
        fill = new_adapter.execute(make_decision("evt-after-restart", "SELL",
                                                 amount_raw=995_000,
                                                 out_raw=SELL_OUT))
        self.assertEqual(fill["status"], cp.FILL_STATUS_FILLED)

    def test_exit_quote_unavailable_marks_position_blocked_not_closed(self):
        self.buy()
        self.assertTrue(self.positions.mark_exit_blocked(WALLET, TOKEN))
        pos = self.positions.positions()[0]
        self.assertEqual(pos["status"], cp.POSITION_EXIT_BLOCKED)
        self.assertEqual(pos["qty_raw"], "995000")

    def test_summary_reports_paper_provenance_only(self):
        self.buy()
        summary = self.positions.summary()
        self.assertEqual(summary["provenance"], cp.FILL_PROVENANCE)
        self.assertEqual(summary["fill_count"], 1)
        self.assertEqual(summary["open_positions"], 1)
        self.assertAlmostEqual(summary["fees_sol"], 0.000005)

    def test_latency_and_haircut_assumptions_are_persisted(self):
        fill = self.buy()
        self.assertEqual(fill["assumptions"]["detection_latency_sec"], 2.0)
        self.assertEqual(fill["assumptions"]["execution_latency_sec"], 1.0)
        self.assertEqual(fill["assumptions"]["slippage_haircut_bps"], 50.0)
        self.assertEqual(fill["assumptions"]["fill_model"], "FULL_QUOTE_FILL")

    def test_module_has_no_signer_or_send_path(self):
        source = Path(cp.__file__).read_text(encoding="utf-8")
        self.assertNotIn("Keypair", source)
        self.assertNotIn("VersionedTransaction", source)
        self.assertNotIn("send_transaction", source)
        self.assertNotIn("/execute", source)
        self.assertNotIn("requests.", source)
        self.assertNotIn("buy_sol", source)
        self.assertNotIn("sell_all", source)


if __name__ == "__main__":
    unittest.main()
