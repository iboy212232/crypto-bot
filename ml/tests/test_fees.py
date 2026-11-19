"""Stage 13 Fee Analysis tests — all offline with fixtures."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ml.ml_base.fees import (
    FEE_VERSION, FEE_TABLE,
    FEE_RISK_LOW, FEE_RISK_MEDIUM, FEE_RISK_HIGH, FEE_RISK_EXTREME,
    FEE_RISK_UNKNOWN,
    DEFAULT_SLIPPAGE_BPS, DEFAULT_MAX_ROUND_TRIP_BPS,
    FeeAnalysis, FeeAnalyzer,
    analyze_fees, is_fee_acceptable, fees_ok_for_paper,
    fetch_fee_analysis, safe_fee_analysis,
    record_fee_analysis, get_fee_analysis, latest_fee_analysis, fee_summary,
    fee_for_decision,
)
from ml.ml_base.onchain import OnchainSource, OnchainClient

MINT = "So11111111111111111111111111111111111111112"


class FakeSource(OnchainSource):
    name = "fake"

    def __init__(self, token=None, pool=None):
        self.token = token
        self.pool = pool

    def fetch_token_intel(self, mint):
        return self.token

    def fetch_pool_intel(self, pool):
        return self.pool


def temp_db():
    return Path(tempfile.mkdtemp()) / "fees.sqlite3"


# ---------------------------------------------------------------------------
# Container
# ---------------------------------------------------------------------------

class FeeAnalysisTests(unittest.TestCase):
    def test_defaults(self):
        a = FeeAnalysis(MINT)
        self.assertEqual(a.mint, MINT)
        self.assertIsNone(a.buy_fee_bps)
        self.assertEqual(a.risk, FEE_RISK_UNKNOWN)
        self.assertTrue(a.advisory)
        self.assertFalse(a.can_place_trade)

    def test_attrs_and_json(self):
        a = FeeAnalysis(MINT, buy_fee_bps=10, total_cost_bps=60,
                         risk=FEE_RISK_LOW)
        self.assertEqual(a["buy_fee_bps"], 10.0)
        self.assertIn("mint", json.loads(a.to_json()))
        self.assertIn("FeeAnalysis", repr(a))

    def test_missing_attr(self):
        with self.assertRaises(AttributeError):
            _ = FeeAnalysis(MINT).nope


# ---------------------------------------------------------------------------
# Pure analysis
# ---------------------------------------------------------------------------

class AnalyzeFeesTests(unittest.TestCase):
    def test_basic_round_trip(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 100,
                          "sell_fee_bps": 100, "transfer_fee_bps": 0,
                          "confidence": "high"}, slippage_bps=50)
        self.assertEqual(a.round_trip_fee_bps, 200.0)
        self.assertEqual(a.total_cost_bps, 250.0)
        self.assertEqual(a.total_cost_pct, 2.5)
        self.assertEqual(a.risk, FEE_RISK_MEDIUM)

    def test_transfer_fee_doubled(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 0,
                          "sell_fee_bps": 0, "transfer_fee_bps": 100},
                         slippage_bps=0)
        self.assertEqual(a.round_trip_fee_bps, 200.0)
        self.assertIn("transfer_fee", a.flags)
        self.assertIn("high_transfer_fee", a.flags)

    def test_zero_fees_low(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 0, "sell_fee_bps": 0,
                          "transfer_fee_bps": 0}, slippage_bps=0)
        self.assertEqual(a.total_cost_bps, 0.0)
        self.assertEqual(a.risk, FEE_RISK_LOW)
        self.assertNotIn("unknown_fees", a.flags)

    def test_unknown_fees(self):
        a = analyze_fees({"mint": MINT}, slippage_bps=50)
        self.assertIsNone(a.round_trip_fee_bps)
        self.assertIsNone(a.total_cost_bps)
        self.assertEqual(a.risk, FEE_RISK_UNKNOWN)
        self.assertIn("unknown_fees", a.flags)
        self.assertEqual(a.confidence, "unknown")

    def test_partial_fee_data_stays_unknown(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 0,
                          "sell_fee_bps": 0}, slippage_bps=0)
        self.assertIsNone(a.total_cost_bps)
        self.assertEqual(a.risk, FEE_RISK_UNKNOWN)
        self.assertFalse(is_fee_acceptable(a))

    def test_negative_fee_is_not_zero_cost(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": -50,
                          "sell_fee_bps": 0, "transfer_fee_bps": 0},
                         slippage_bps=0)
        self.assertEqual(a.risk, FEE_RISK_UNKNOWN)
        self.assertIsNone(a.total_cost_bps)

    def test_high_single_fee_flag(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 150,
                          "sell_fee_bps": 0, "transfer_fee_bps": 0},
                         slippage_bps=0)
        self.assertIn("high_buy_fee", a.flags)
        self.assertEqual(a.risk, FEE_RISK_MEDIUM)

    def test_extreme_total(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 600,
                          "sell_fee_bps": 600, "transfer_fee_bps": 0},
                         slippage_bps=0)
        self.assertEqual(a.risk, FEE_RISK_EXTREME)
        self.assertIn("high_total_cost", a.flags)

    def test_risk_boundaries(self):
        cases = [(0, FEE_RISK_LOW), (100, FEE_RISK_MEDIUM),
                 (300, FEE_RISK_HIGH), (1000, FEE_RISK_EXTREME)]
        for bps, expected in cases:
            a = analyze_fees({"mint": MINT, "buy_fee_bps": bps,
                              "sell_fee_bps": 0, "transfer_fee_bps": 0},
                             slippage_bps=0)
            self.assertEqual(a.risk, expected, bps)

    def test_alias_fields(self):
        a = analyze_fees({"mint": MINT, "buy_tax_bps": 25,
                          "sell_tax_bps": 25, "transfer_fee_bps": 0},
                         slippage_bps=0)
        self.assertEqual(a.buy_fee_bps, 25.0)
        self.assertEqual(a.sell_fee_bps, 25.0)

    def test_bad_input_fail_closed(self):
        a = analyze_fees(None)
        self.assertEqual(a.risk, FEE_RISK_UNKNOWN)
        self.assertEqual(a.mint, "")

    def test_negative_slippage_clamped(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 10}, slippage_bps=-50)
        self.assertEqual(a.slippage_bps, 0.0)


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------

class FeeGateTests(unittest.TestCase):
    def test_acceptable(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 10,
                          "sell_fee_bps": 10, "transfer_fee_bps": 0},
                         slippage_bps=50)
        self.assertTrue(is_fee_acceptable(a))

    def test_not_acceptable(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 500,
                          "sell_fee_bps": 500, "transfer_fee_bps": 0},
                         slippage_bps=50)
        self.assertFalse(is_fee_acceptable(a))

    def test_unknown_not_acceptable(self):
        self.assertFalse(is_fee_acceptable(FeeAnalysis(MINT)))

    def test_custom_limit(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 200,
                          "sell_fee_bps": 200, "transfer_fee_bps": 0},
                         slippage_bps=0)
        self.assertTrue(is_fee_acceptable(a, max_round_trip_bps=500))

    def test_bad_input(self):
        self.assertFalse(is_fee_acceptable(None))

    def test_alias(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 1,
                          "sell_fee_bps": 0, "transfer_fee_bps": 0},
                         slippage_bps=0)
        self.assertTrue(fees_ok_for_paper(a))


# ---------------------------------------------------------------------------
# Fetch
# ---------------------------------------------------------------------------

class FetchTests(unittest.TestCase):
    def test_fetch_uses_source(self):
        src = FakeSource(token={"buy_fee_bps": 10, "sell_fee_bps": 20,
                                "transfer_fee_bps": 0,
                                "confidence": "high"})
        a = fetch_fee_analysis(MINT, sources=[src], client=OnchainClient(),
                               slippage_bps=0)
        self.assertEqual(a.round_trip_fee_bps, 30.0)
        self.assertEqual(a.confidence, "low")

    def test_fetch_no_sources_unknown(self):
        a = fetch_fee_analysis(MINT, sources=[FakeSource()],
                               client=OnchainClient())
        self.assertEqual(a.risk, FEE_RISK_UNKNOWN)

    def test_safe_fetch_never_raises(self):
        class Boom(OnchainSource):
            name = "boom"

            def fetch_token_intel(self, mint):
                raise RuntimeError("boom")

        a = safe_fee_analysis(MINT, sources=[Boom()], client=OnchainClient())
        self.assertEqual(a.risk, FEE_RISK_UNKNOWN)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

class PersistenceTests(unittest.TestCase):
    def test_record_and_get(self):
        db = temp_db()
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 150,
                          "sell_fee_bps": 20, "transfer_fee_bps": 0},
                         slippage_bps=0)
        aid = record_fee_analysis(a, db_path=db)
        row = get_fee_analysis(aid, db_path=db)
        self.assertEqual(row["mint"], MINT)
        self.assertEqual(row["total_cost_bps"], 170.0)
        self.assertIn("high_buy_fee", row["flags"])

    def test_latest(self):
        db = temp_db()
        record_fee_analysis({"mint": MINT, "total_cost_bps": 10,
                             "risk": FEE_RISK_LOW}, db_path=db)
        record_fee_analysis({"mint": MINT, "total_cost_bps": 900,
                             "risk": FEE_RISK_EXTREME}, db_path=db)
        row = latest_fee_analysis(MINT, db_path=db)
        self.assertEqual(row["risk"], FEE_RISK_EXTREME)

    def test_missing_mint_raises(self):
        with self.assertRaises(ValueError):
            record_fee_analysis({"total_cost_bps": 1}, db_path=temp_db())

    def test_bad_type_raises(self):
        with self.assertRaises(ValueError):
            record_fee_analysis(42, db_path=temp_db())

    def test_summary(self):
        db = temp_db()
        record_fee_analysis({"mint": MINT, "total_cost_bps": 50,
                             "risk": FEE_RISK_LOW}, db_path=db)
        record_fee_analysis({"mint": MINT, "total_cost_bps": 500,
                             "risk": FEE_RISK_HIGH}, db_path=db)
        summary = fee_summary(db_path=db)
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["by_risk"][FEE_RISK_HIGH], 1)
        self.assertEqual(summary["high_risk_count"], 1)
        self.assertEqual(summary["avg_total_cost_bps"], 275.0)

    def test_additive(self):
        db = temp_db()
        record_fee_analysis({"mint": MINT, "total_cost_bps": 1}, db_path=db)
        record_fee_analysis({"mint": MINT, "total_cost_bps": 2}, db_path=db)
        self.assertEqual(fee_summary(db_path=db)["total"], 2)


# ---------------------------------------------------------------------------
# OOP wrapper
# ---------------------------------------------------------------------------

class FeeAnalyzerTests(unittest.TestCase):
    def test_analyze_and_record(self):
        db = temp_db()
        analyzer = FeeAnalyzer(db_path=db, slippage_bps=0)
        a = analyzer.analyze({"mint": MINT, "buy_fee_bps": 5})
        aid = analyzer.record(a)
        self.assertEqual(analyzer.latest(MINT)["analysis_id"], aid)

    def test_fetch(self):
        src = FakeSource(token={"buy_fee_bps": 7})
        analyzer = FeeAnalyzer(sources=[src], client=OnchainClient(),
                               slippage_bps=0)
        a = analyzer.fetch(MINT)
        self.assertEqual(a.buy_fee_bps, 7.0)

    def test_safe_fetch(self):
        analyzer = FeeAnalyzer(sources=[], client=OnchainClient())
        self.assertEqual(analyzer.safe_fetch(MINT).risk, FEE_RISK_UNKNOWN)

    def test_summary(self):
        db = temp_db()
        analyzer = FeeAnalyzer(db_path=db)
        analyzer.record({"mint": MINT, "total_cost_bps": 10})
        self.assertEqual(analyzer.summary()["total"], 1)


# ---------------------------------------------------------------------------
# Decision helper
# ---------------------------------------------------------------------------

class DecisionHelperTests(unittest.TestCase):
    def test_advisory_result(self):
        db = temp_db()
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 10,
                          "sell_fee_bps": 0, "transfer_fee_bps": 0},
                         slippage_bps=0)
        with patch("ml.ml_base.fees.safe_fee_analysis", return_value=a):
            out = fee_for_decision(MINT, db_path=db)
        self.assertTrue(out["advisory"])
        self.assertFalse(out["can_place_trade"])
        self.assertTrue(out["acceptable"])
        self.assertEqual(fee_summary(db_path=db)["total"], 1)

    def test_persistence_failure_does_not_raise(self):
        a = analyze_fees({"mint": MINT, "buy_fee_bps": 10})
        with patch("ml.ml_base.fees.safe_fee_analysis", return_value=a), \
                patch("ml.ml_base.fees.record_fee_analysis",
                      side_effect=RuntimeError("db down")):
            out = fee_for_decision(MINT, db_path=temp_db())
        self.assertEqual(out["mint"], MINT)


if __name__ == "__main__":
    unittest.main()
