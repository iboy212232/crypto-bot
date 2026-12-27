import os
import tempfile
import unittest
from unittest.mock import patch

import dex_bot
import paper_wallet

POOL = dict(mint="m", name="deep", price=1.0, liq=1e6, age=10, pc_m5=1, pc_h1=1,
            buys=10, sells=5, buyers=5, sellers=2)


class WalletFileTests(unittest.TestCase):
    def test_deposits_accumulate_and_reject_bad_amounts(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            f = os.path.join(d, "w.jsonl")
            self.assertEqual(paper_wallet.deposits_total(f), 0.0)
            self.assertTrue(paper_wallet.add_deposit(f, 50)[0])
            self.assertTrue(paper_wallet.add_deposit(f, "25.5")[0])
            for bad in (0, -5, "x", None, float("inf"), float("nan")):
                self.assertFalse(paper_wallet.add_deposit(f, bad)[0])
            self.assertAlmostEqual(paper_wallet.deposits_total(f), 75.5)


class EntryCashTests(unittest.TestCase):
    def _run(self, start, deposit=0.0, n_pools=3):
        d = tempfile.mkdtemp()
        wf = os.path.join(d, "w.jsonl")
        if deposit:
            paper_wallet.add_deposit(wf, deposit)
        engine = dex_bot.Engine(persist=False)
        with (
            patch("dex_bot.PAPER_ADAPTIVE_MODE", False),
            patch("dex_bot.ARMS", {"a": dex_bot.ARMS["momentum_fast"]}),
            patch("dex_bot.entry_signal", return_value=True),
            patch.object(engine, "_risk_mult", return_value=1.0),
            patch("dex_bot.TRADE_USD", 100.0),
            patch("dex_bot.MAX_POSITION_USD", 100.0),
            patch("dex_bot.DEMO_START_USD", start),
            patch("dex_bot.WALLET_FILE", wf),
            patch("dex_bot.memory", None),
            patch.object(engine, "_record_ml_decision"),
        ):
            for i in range(n_pools):
                engine._entries(f"pool{i}", dict(POOL, mint=f"m{i}", name=f"t{i}"))
        return engine

    def test_never_spends_more_than_wallet(self):
        engine = self._run(start=250.0)
        spent = sum(p["usd"] for p in engine.pos.values())
        self.assertAlmostEqual(spent, 250.0)          # 100 + 100 + 50, the third entry trimmed
        self.assertEqual(len(engine.pos), 3)

    def test_no_entry_when_empty_and_deposit_unlocks(self):
        engine = self._run(start=0.5)
        self.assertEqual(engine.pos, {})
        engine = self._run(start=0.5, deposit=100.0, n_pools=1)
        self.assertEqual(len(engine.pos), 1)


if __name__ == "__main__":
    unittest.main()
