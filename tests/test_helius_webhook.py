"""Helius raw webhook: parser of transactions into before/after wallet snapshots."""

import unittest

import helius_webhook as hw

W = "Wallet1111"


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


if __name__ == "__main__":
    unittest.main()
