"""Helius raw webhook: parser of transactions into before/after wallet snapshots."""

import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import dex_bot
import helius_webhook as hw
from ml.ml_base import copy_trading as ct
from ml.ml_base import wallet

W = "Wallet1111"
W2 = "Wallet2222"
MINT = "MintAaaa"


def bal(owner, mint, ui):
    return {"owner": owner, "mint": mint,
            "uiTokenAmount": {"amount": ui, "decimals": 0, "uiAmountString": ui}}


def tx(pre, post, err=None, sig="S1", ts=1000):
    return {"blockTime": ts, "slot": 5, "transaction": {"signatures": [sig]},
            "meta": {"err": err, "preTokenBalances": pre, "postTokenBalances": post}}


class ParserTests(unittest.TestCase):
    def pairs(self, pre, post, **kw):
        return hw.snapshots(tx(pre, post, **kw), {W})

    def test_buy(self):
        prev, cur = self.pairs([], [bal(W, "M", "7")])[0]
        self.assertEqual(prev["holdings"], [])
        self.assertEqual(cur["holdings"][0]["ui_amount"], "7")
        self.assertEqual((cur["timestamp"], cur["latest_signature"]), (1000, "S1"))

    def test_close_and_partial_sell(self):
        self.assertEqual(self.pairs([bal(W, "M", "7")], [])[0][1]["holdings"], [])
        self.assertEqual(self.pairs([bal(W, "M", "7")], [bal(W, "M", "0")])[0][1]["holdings"], [])
        cur = self.pairs([bal(W, "M", "7")], [bal(W, "M", "2")])[0][1]
        self.assertEqual(float(cur["holdings"][0]["ui_amount"]), 2.0)

    def test_two_accounts_of_one_mint_are_summed(self):
        cur = self.pairs([], [bal(W, "M", "1"), bal(W, "M", "2")])[0][1]
        self.assertEqual(float(cur["holdings"][0]["ui_amount"]), 3.0)
        self.assertEqual(cur["holdings"][0]["amount"], "3")

    def test_signature(self):
        self.assertEqual(hw.signature(tx([], [])), "S1")
        for junk in ({}, {"transaction": {"signatures": []}}, "x", None):
            self.assertIsNone(hw.signature(junk))

    def test_ignored(self):
        self.assertEqual(self.pairs([], [bal("other", "M", "7")]), [])
        self.assertEqual(self.pairs([], [bal(W, "M", "7")], err={"x": 1}), [])
        self.assertEqual(self.pairs([bal(W, "M", "7")], [bal(W, "M", "7")]), [])
        self.assertEqual(self.pairs([], [bal(W, "M", "7")], ts=None), [])
        # a broken "before" entry must not turn into a fake buy
        self.assertEqual(self.pairs([{"owner": W, "mint": "M"}], [bal(W, "M", "7")]), [])
        for junk in ({}, {"meta": None}, "x", None):
            self.assertEqual(hw.snapshots(junk, {W}), [])

class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = os.path.join(tmp.name, "copy.db")
        self.engine = dex_bot.Engine(persist=False)
        self.engine._copy_trader = ct.CopyTrader(db_path=self.db)
        self.engine._copy_trader.add_watch(W)
        self.engine._copy_act = MagicMock()

    def buy(self, age=0, owners=(W,), **kw):
        return tx([], [bal(o, MINT, "7") for o in owners], ts=time.time() - age, **kw)

    def test_buy_makes_one_signal_and_redelivery_does_nothing(self):
        t = self.buy()
        first = self.engine.copy_webhook_tx(t)
        self.assertEqual([s.action for s in first], [ct.ACTION_BUY])
        self.assertEqual(self.engine.copy_webhook_tx(t), [])
        self.engine._copy_act.assert_called_once()
        self.assertIsNone(wallet.latest_wallet_snapshot(W, db_path=self.db))

    def test_old_event_gives_no_signal(self):
        self.assertEqual(self.engine.copy_webhook_tx(self.buy(age=120)), [])

    def test_failed_write_is_retried_on_redelivery_without_repeating_the_rest(self):
        self.engine._copy_trader.add_watch(W2)
        t = self.buy(owners=(W, W2))
        real = self.engine._copy_trader.check_wallet_atomic

        def flaky(current, previous, **kw):
            if current["address"] == W2:
                raise OSError("database is locked")
            return real(current, previous, **kw)

        with patch.object(self.engine._copy_trader, "check_wallet_atomic", flaky), \
                self.assertLogs("dexbot", "WARNING"):
            self.assertEqual([s.address for s in self.engine.copy_webhook_tx(t)], [W])
        self.assertEqual([s.address for s in self.engine.copy_webhook_tx(t)], [W2])
        self.assertEqual(self.engine._copy_act.call_count, 2)

    def test_without_signature_there_is_no_deduplication(self):
        t = self.buy()
        t["transaction"] = {}
        self.engine.copy_webhook_tx(t)
        self.assertTrue(self.engine.copy_webhook_tx(t))

    def test_failed_decision_is_retried_on_redelivery(self):
        del self.engine._copy_act                        # prawdziwa metoda
        self.engine._copy_paper_positions = None         # domyślna baza projektu
        self.engine._copy_paper = None
        decider = self.engine._copy_decider = MagicMock()
        decider.decide_signals.side_effect = [OSError("database is locked"), []]
        t = self.buy()
        with patch.object(self.engine, "_jupiter_adapter"), \
                patch.object(dex_bot, "COPY_DECISION_ENABLED", True):
            with self.assertLogs("dexbot", "WARNING"):
                self.engine.copy_webhook_tx(t)
            self.engine.copy_webhook_tx(t)
            self.assertEqual(self.engine.copy_webhook_tx(t), [])
        self.assertEqual(decider.decide_signals.call_count, 2)
        first, retry = (c.args[0] for c in decider.decide_signals.call_args_list)
        self.assertEqual([s.event_id for s in retry], [s.event_id for s in first])


if __name__ == "__main__":
    unittest.main()
