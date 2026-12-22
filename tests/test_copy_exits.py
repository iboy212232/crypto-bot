"""Pauza kopiowania i ponawianie skopiowanych sprzedaży. Bez sieci."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import dex_bot as bot
from ml.ml_base import copy_paper as cp, copy_trading as ct
from ml.tests.test_copy_stage3 import TOKEN, WALLET, make_quote, make_signal


class CopyExitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "copy.sqlite3"
        e = self.engine = bot.Engine(persist=False)
        e._copy_paper_positions = cp.PaperPositionManager(self.db)
        e._copy_paper = cp.PaperExecutionAdapter(db_path=self.db, slippage_haircut_bps=0)
        e._copy_decider = ct.CopyDecisionEngine(risk_authorizer=e.authorize_copy_trade,
                                                db_path=self.db, fixed_sol=0.05)
        self.quotes_ok = True
        e._copy_quote_client = Mock()
        e._copy_quote_client.quote.side_effect = self.quote
        p = patch.multiple(bot, COPY_MAX_OPEN_POSITIONS=5, COPY_MAX_TOTAL_EXPOSURE_SOL=1.0, TRADE_SOL=.05,
                           MAX_RISK_MULT=2, COPY_DECISION_ENABLED=True, COPY_PAPER_EXECUTION_ENABLED=True)
        p.start()
        self.addCleanup(p.stop)

    def quote(self, i, o, n, **_):
        return make_quote(n, input_mint=i, output_mint=o, out_amount_raw=10**7) if self.quotes_ok else None

    def send(self, event, eid, **fields):
        self.engine._copy_act(WALLET, [make_signal(event, event_id=eid, signal_id=eid, **fields)])
        return self.engine._copy_last_decisions[0]["decision"]

    def qty(self):
        return sum(int(p["qty_raw"]) for p in self.engine._copy_paper_positions.positions())

    def test_failed_sell_is_retried_even_when_the_event_is_old(self):
        self.send(ct.EVENT_BUY, "buy")
        self.quotes_ok = False
        self.assertEqual(self.send(ct.EVENT_CLOSE, "close"), "WAIT_FOR_DATA")
        self.engine.copy_retry_exits()
        self.assertEqual(self.qty(), 10**7)
        self.quotes_ok = True
        later = time.time() + 3600
        with patch.object(ct.time, "time", return_value=later):
            self.engine.copy_retry_exits()
        self.assertEqual(self.qty(), 0)
        self.assertEqual(self.engine._copy_paper_positions.missed_exits(), [])
        rows = {r["event_id"]: r["decision"] for r in ct.list_copy_decisions(db_path=self.db)}
        self.assertEqual(rows["close"], "COPY_SELL")

    def test_partial_sell_keeps_its_size_and_runs_once(self):
        self.send(ct.EVENT_BUY, "buy")
        self.quotes_ok = False
        self.send(ct.EVENT_REDUCE, "half")              # 10 z 20 tokenów portfela
        self.quotes_ok = True
        self.engine.copy_retry_exits()
        self.engine.copy_retry_exits()
        self.assertEqual(self.qty(), 5 * 10**6)

    def test_missed_sell_of_a_previous_position_is_not_applied_to_a_new_one(self):
        self.send(ct.EVENT_BUY, "buy")
        self.quotes_ok = False
        self.send(ct.EVENT_REDUCE, "missed")
        self.quotes_ok = True
        self.send(ct.EVENT_CLOSE, "close")
        time.sleep(0.02)
        self.send(ct.EVENT_BUY, "again")
        self.engine.copy_retry_exits()
        self.assertEqual(self.qty(), 10**7)

    def test_pause_and_emergency_stop_buys_but_not_sells(self):
        self.send(ct.EVENT_BUY, "buy")                  # brak wpisu o stanie = działa
        self.assertEqual(self.qty(), 10**7)
        for status in ("PAUSED", "EMERGENCY"):
            ct.set_copy_module_status(status, db_path=self.db)
            self.assertEqual(self.send(ct.EVENT_BUY, status, token="other"), "IGNORE")
        self.assertEqual(self.send(ct.EVENT_CLOSE, "close"), "COPY_SELL")
        self.assertEqual(self.qty(), 0)

    def test_unreadable_module_status_stops_buys(self):
        with patch.object(bot, "get_copy_module_status", side_effect=OSError):
            self.assertEqual(self.send(ct.EVENT_BUY, "buy"), "IGNORE")

    def test_history_pruning_keeps_new_rows_and_open_positions(self):
        self.send(ct.EVENT_BUY, "open")
        with patch.object(cp.PaperExecutionAdapter, "execute", return_value={"status": "NO_FILL"}):
            self.send(ct.EVENT_BUY, "other", token="other")
        now = time.time()
        for i, ts in enumerate((now - 100 * 86400, now)):
            ct.record_copy_signal(make_signal(event_id=f"s{i}", signal_id=f"s{i}", ts=ts), db_path=self.db)
        self.assertEqual(ct.prune_copy_history(30 * 86400, self.db)["copy_signals"], 1)
        self.assertEqual([s["signal_id"] for s in ct.list_copy_signals(db_path=self.db)], ["s1"])
        ct.prune_copy_history(30 * 86400, self.db, batch_size=1, now=now + 31 * 86400)
        self.assertEqual([d["event_id"] for d in ct.list_copy_decisions(db_path=self.db)], ["open"])

    def test_consensus_counts_only_the_window(self):
        now = time.time()
        for i, (wallet, age) in enumerate((("a" * 40, 10), ("b" * 40, 20), ("c" * 40, 9999))):
            sig = make_signal(event_id=str(i), signal_id=str(i), ts=now - age)
            ct.record_copy_signal({**sig, "address": wallet}, db_path=self.db)
        out = ct.consensus_signals(db_path=self.db, now=now)
        self.assertEqual([(c["token"], c["count"]) for c in out], [(TOKEN, 2)])


if __name__ == "__main__":
    unittest.main()
