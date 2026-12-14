import json
import os
import tempfile
import unittest
from unittest import mock

import android_wallet

ADDRESS = "So11111111111111111111111111111111111111112"


class LedgerTest(unittest.TestCase):
    def test_curve_counts_deposits_and_realized_pnl(self):
        trades = [{"trade_id": 1, "name": "AAA", "entry_ts": 100, "ts": 200, "usd": 10, "pnl_usd": 2}]
        positions = [{"id": "p|a", "name": "BBB", "t0": 250, "usd": 10, "pnl_pct": 50}]
        ops, curve = android_wallet.ledger(1000, 50, trades, positions, [(150, 100, "x")])
        self.assertEqual(curve, [[50, 1000], [150, 1100], [200, 1102]])
        self.assertEqual([o["title"] for o in ops], ["Kupno BBB", "Sprzedaż AAA", "Dopłata: x", "Kupno AAA", "Wpłata startowa"])
        self.assertEqual(android_wallet.open_value(positions), 15)


class WatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def test_holdings_are_priced_and_snapshots_are_reused(self):
        token = {"account": {"data": {"parsed": {"info": {"mint": "MintAAAAAAAA", "tokenAmount": {"uiAmountString": "4"}}}}}}

        def rpc(url, method, params):
            if method == "getBalance":
                return {"value": 2_000_000_000}
            return {"value": [token] if params[1]["programId"].startswith("Tokenkeg") else []}

        def get(url, **params):
            if url == android_wallet.PRICE_URL:
                return {android_wallet.SOL_MINT: {"usdPrice": 100}, "MintAAAAAAAA": {"usdPrice": 5}}
            return {"pairs": [{"baseToken": {"address": "MintAAAAAAAA", "symbol": "AAA"}}]}

        android_wallet.add(self.dir, ADDRESS, "  Mój  ")
        with mock.patch.object(android_wallet, "rpc_post", rpc), mock.patch.object(android_wallet, "get_json", get):
            entry = android_wallet.refresh(self.dir, "http://rpc", ADDRESS)
        self.assertEqual([(h["name"], h["usd"]) for h in entry["holdings"]], [("SOL", 200), ("AAA", 20)])
        self.assertEqual(entry["snaps"][-1][1], 220)
        with mock.patch.object(android_wallet, "rpc_post", side_effect=AssertionError("sieć")):
            self.assertEqual(len(android_wallet.refresh(self.dir, "http://rpc", ADDRESS)["snaps"]), 1)
        android_wallet.remove(self.dir, ADDRESS)
        self.assertEqual(android_wallet.watched(self.dir), {})


if __name__ == "__main__":
    unittest.main()
