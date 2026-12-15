"""Offline regressions for issues 5–15. No signer, RPC or market requests."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import dex_bot as bot
import settings_admin as settings
from ml.ml_base import copy_paper as cp, copy_trading as ct
from ml.tests.test_copy_stage3 import make_signal, make_quote, TOKEN
from ml.tests.test_copy_stage4 import make_decision
from tests.test_bot_logic import pool
from tools.paper_audit_report import report


class Issues(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.sqlite3"
        self.engine = bot.Engine(persist=False)
        self.engine._copy_paper_positions = cp.PaperPositionManager(self.path)
        self.adapter = cp.PaperExecutionAdapter(db_path=self.path, slippage_haircut_bps=50)
        self.decider = ct.CopyDecisionEngine(risk_authorizer=self.engine.authorize_copy_trade,
                                            db_path=self.path, fixed_sol=0.05)

    def test_retention_persists(self):
        with patch.dict(os.environ, TRADE_RETENTION_DAYS="0"):
            settings.update({"TRADE_RETENTION_DAYS": "90"}, "test", self.path)
            settings.apply_to_environ(self.path)
            self.assertEqual(os.getenv("TRADE_RETENTION_DAYS"), "90")
            with self.assertRaises(settings.SettingsError):
                settings.validate("TRADE_RETENTION_DAYS", -1)

    def test_same_mint_two_signals_and_second_pool(self):
        e = self.engine
        with (patch.multiple(bot, LIVE_MODE="quote", PAPER_SINGLE_PER_MINT=True,
                             PAPER_MIN_LIQUIDITY_USD=0, memory=None, ai_advisor=None,
                             ML_LEARNER_SHADOW=False, PAPER_ADAPTIVE_MODE=False),
              patch.object(e, "_risk_mult", return_value=1),
              patch.object(e, "_record_ml_decision"), patch.object(bot, "entry_signal", return_value=True)):
            e._entries("one", pool(pool="one"))
            e._entries("two", pool(pool="two"))
            self.assertEqual(len(e.pos), 1)

    def test_pairs_count_unique_later_trades(self):
        con = sqlite3.connect(self.path)
        con.execute("CREATE TABLE trades(mode,seq,arm,pool,mint,entry_price,exit_price,entry_ts,trade_id,pnl_usd)")
        for i in range(3):
            con.execute("INSERT INTO trades VALUES('PAPER',?,?,'p','m',1,2,?,?,1)", (i,str(i),i,i))
        con.commit()
        con.close()
        result = report(self.path)
        self.assertEqual((result["pairs"], result["later_trades"], result["same_arm"]), (3,2,0))

    def test_cost_conservation_and_legacy(self):
        self.adapter.execute(make_decision("b"))
        for i in range(2):
            self.adapter.execute(make_decision(f"s{i}", "SELL", amount_raw=497500, out_raw=30000000))
        manager = self.engine._copy_paper_positions
        self.assertEqual(manager.positions(), [])
        expected = 0.06 * .995 - .05 - 3 * .000005
        self.assertAlmostEqual(manager.summary()["realized_net_pnl_sol"], expected)
        self.assertAlmostEqual(sum(r["sol_delta"] for r in manager.ledger()), expected)
        con = sqlite3.connect(self.path)
        con.execute("UPDATE copy_paper_ledger SET schema_version=1,realized_pnl_sol=realized_pnl_sol-.00025 WHERE action='BUY'")
        con.commit()
        con.close()
        self.assertAlmostEqual(manager.summary()["realized_net_pnl_sol"], expected)
        self.assertAlmostEqual(manager.summary()["legacy_adjustment_sol"], .00025)

    def test_sell_units_and_reduction_when_cap_reached(self):
        with patch.multiple(bot, COPY_MAX_OPEN_POSITIONS=0, COPY_MAX_TOTAL_EXPOSURE_SOL=0.001):
            for event, units in ((ct.EVENT_CLOSE, 10**7), (ct.EVENT_CLOSE, 10**10), (ct.EVENT_REDUCE, 10**8)):
                sig = make_signal(event, event_id=str(units), signal_id=str(units))
                pos = {"qty_raw": units}
                q = make_quote(self.decider.plan(sig, position=pos)["amount_raw"],
                               input_mint=TOKEN, output_mint=ct.SOL_MINT, out_amount_raw=50000000)
                decision = self.decider.decide(sig, quote=q, position=pos)
                self.assertTrue(decision["risk_approved"], decision)
                self.assertEqual(decision["risk_result"]["limits"]["amount_sol"], .05)

    def test_batch_and_other_wallet(self):
        e = self.engine
        e._copy_paper = self.adapter
        e._copy_decider = self.decider
        e._copy_quote_client = Mock()
        e._copy_quote_client.quote.side_effect = lambda i,o,n,**kw: make_quote(n,token=o,out_amount_raw=1000000)
        sigs = [make_signal(token=t, signal_id=t, event_id=t) for t in ("a","b")]
        with patch.multiple(bot, COPY_MAX_OPEN_POSITIONS=1, COPY_MAX_TOTAL_EXPOSURE_SOL=.06,
                            TRADE_SOL=.05, MAX_RISK_MULT=2, COPY_PAPER_EXECUTION_ENABLED=True):
            e._process_copy_batch(sigs[0]["address"], sigs, {})
            self.assertEqual([d["decision"] for d in e._copy_last_decisions], ["COPY_BUY","REJECT_RISK"])
            other = make_signal(token="c", signal_id="c", event_id="c")
            other["address"] = "other"
            e._process_copy_batch("other", [other], {})
            self.assertIn("MAX_OPEN_COPY_POSITIONS", e._copy_last_decisions[0]["reason_codes"])
            self.assertEqual(len(e._copy_paper_positions.positions()),1)

    def test_stale_before_and_after_quote(self):
        client = Mock()
        sig = make_signal(observed_at=1)
        d = self.decider.decide_signals([sig],quote_client=client)[0]
        self.assertEqual(d["decision"], "REJECT_STALE")
        client.quote.assert_not_called()
        sig = make_signal(observed_at=100,signal_id="new",event_id="new")
        with patch.object(ct.time, "time", side_effect=[100, 100000, *([100000]*30)]):
            client.quote.return_value = make_quote(50000000)
            d = self.decider.decide_signals([sig],quote_client=client)[0]
        self.assertEqual(d["decision"], "REJECT_STALE")
        client.quote.assert_called_once()

    def test_reported_zero_is_not_missing(self):
        self.assertTrue(bot.parse_ds_pair({"liquidity": {"usd": 0}})["liq_reported"])
        self.assertTrue(bot.parse_pool({"attributes": {"reserve_in_usd": "0"}})["liq_reported"])
        self.assertNotIn("liq_reported", bot.parse_ds_pair({}))
        self.assertNotIn("liq_reported", bot.parse_pool({"attributes": {"reserve_in_usd": "?"}}))

    def test_fees_cannot_consume_reserved_cash(self):
        decision = make_decision("fee")
        decision["risk_result"] = {"limits": dict(max_open=2, max_exposure_sol=.05,
                                                 initial_cash_sol=.07, reserve_sol=.02)}
        fill = self.adapter.execute(decision)
        self.assertIn("MIN_SOL_RESERVE", fill["reason_codes"])
        self.assertEqual(self.engine._copy_paper_positions.positions(), [])

    def test_exit_quality_and_timeout(self):
        for liq,source in ((1,"exit"),(0,"entry")):
            e=self.engine
            key="p|momentum_fast"
            e.pos[key]=dict(arm="momentum_fast",pool="p",name="t",mint="m",ref=1,entry=1,
                            peak=1,qty=10,usd=10,liq0=10000,t0=100,decision_id="d")
            with (patch.object(e, "now", return_value=1100),patch.object(bot,"memory",None),
                  patch.object(bot,"ML_LEARNER_SHADOW",False),patch.object(bot,"label_outcome"),
                  patch.object(bot,"record_exit_audit") as audit,patch("ml.ml_base.shadow.on_paper_outcome")):
                e._manage(key, None)
                self.assertTrue(e.pos[key]["awaiting_price"])
                e._manage(key, pool(liq=liq,price=1))
                data=audit.call_args.args[1]
                self.assertEqual(data["liquidity_source"],source)
                self.assertAlmostEqual(data["exit_delay_sec"],100)
                if liq:
                    self.assertEqual(data["modeled_slippage_pct"],99)
                    self.assertGreater(data["raw_slippage_pct"],99)
                else:
                    self.assertAlmostEqual(data["liquidity_age_sec"],1000)
