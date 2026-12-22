import unittest
from unittest.mock import patch

import gmgn
import dex_bot

MINT = "1" * 32
ROW = dict(chain="sol", address=MINT, smart_degen_count="0", renowned_count=3,
           rug_ratio="0.05", bundler_rate=0.42)


class PaperRank(unittest.TestCase):
    def setUp(self):
        for p in (patch.object(gmgn, "_rank_snapshot", (0, {})),
                  patch.object(gmgn, "available", return_value=True),
                  patch.object(dex_bot, "SCAN_SOURCES", ["gmgn"]),
                  patch.object(dex_bot, "LIVE_MODE", "quote")):
            p.start()
            self.addCleanup(p.stop)

    def test_capture(self):
        rows = [dict(ROW, address="2" * 32 + str(i+1)) for i in range(9)]
        rows += [dict(ROW, address="3" * 32), ROW]
        with patch.object(gmgn, "_request", return_value={"data": {"rank": rows}}):
            self.assertEqual(len(gmgn.trending(paper=True)), 10)
        engine = dex_bot.Engine(now=lambda: 123., persist=False)
        with patch.object(dex_bot, "record_decision", return_value="id") as record, \
             patch.object(dex_bot, "record_entry_audit"), \
             patch.object(dex_bot, "TOKEN_INTEL_LOG", False), \
             patch("ml.ml_base.shadow.on_paper_decision"):
            engine._record_ml_decision(dict(mint=MINT, arm="test", name="test"),
                                       dict(_holders=30, _kol=7))
        features = record.call_args.args[1]
        self.assertEqual([features[k] for k in ("smart_money_count", "kol_count",
                         "rug_ratio", "bundler_rate")], [0, 7, .05, .42])
        self.assertEqual(gmgn.paper_features(MINT)["kol_count"], 3)
        self.assertFalse(gmgn.paper_features("other"))
        with patch("gmgn.time.monotonic", return_value=gmgn._rank_snapshot[0]+120):
            self.assertFalse(gmgn.paper_features(MINT))

    def test_invalid(self):
        row = dict(ROW, smart_degen_count=-1, renowned_count=0.3,
                   rug_ratio="nan", bundler_rate=1.5)
        with patch.object(gmgn, "_request", return_value={"rank": [row]}):
            gmgn.trending(paper=True)
        self.assertEqual(list(gmgn.paper_features(MINT).values()), [None]*4)

    def test_live_unchanged(self):
        with patch.object(gmgn, "_request", return_value={"rank": [ROW]}) as request:
            self.assertEqual(gmgn.trending(), [MINT])
            request.assert_called_once_with("market/rank", interval="1h")
        self.assertFalse(gmgn.paper_features(MINT))
