"""Stage 14 Token Risk / Marketcap Depth tests — all offline with fixtures."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ml.ml_base.token_risk import (
    RISK_VERSION, RISK_TABLE,
    RISK_LOW, RISK_MEDIUM, RISK_HIGH, RISK_EXTREME, RISK_UNKNOWN,
    DEFAULT_MAX_RISK_SCORE, WEIGHTS,
    TokenRisk, TokenRiskAnalyzer,
    analyze_token_risk, is_risk_acceptable, risk_ok_for_paper,
    fetch_token_risk, safe_token_risk,
    record_token_risk, get_token_risk, latest_token_risk, risk_summary,
    risk_for_decision,
)
from ml.ml_base.onchain import OnchainSource, OnchainClient

MINT = "So11111111111111111111111111111111111111112"


class FakeSource(OnchainSource):
    name = "fake"

    def __init__(self, token=None):
        self.token = token

    def fetch_token_intel(self, mint):
        return self.token


def temp_db():
    return Path(tempfile.mkdtemp()) / "risk.sqlite3"


def healthy(**overrides):
    data = {
        "mint": MINT,
        "marketcap_usd": 10_000_000,
        "fdv_usd": 10_000_000,
        "liquidity_usd": 1_000_000,
        "volume_24h_usd": 500_000,
        "holder_count": 5_000,
        "top_holder_pct": 5,
        "bundle_rate": 0.01,
        "rug_ratio": 0.01,
        "confidence": "high",
    }
    data.update(overrides)
    return data


def dangerous(**overrides):
    data = {
        "mint": MINT,
        "marketcap_usd": 100_000,
        "fdv_usd": 1_000_000,
        "liquidity_usd": 1_000,
        "volume_24h_usd": 10,
        "holder_count": 20,
        "top_holder_pct": 80,
        "bundle_rate": 0.8,
        "rug_ratio": 0.9,
        "confidence": "high",
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# Container
# ---------------------------------------------------------------------------

class TokenRiskTests(unittest.TestCase):
    def test_defaults(self):
        r = TokenRisk(MINT)
        self.assertEqual(r.mint, MINT)
        self.assertIsNone(r.risk_score)
        self.assertEqual(r.risk, RISK_UNKNOWN)
        self.assertTrue(r.advisory)
        self.assertFalse(r.can_place_trade)

    def test_attrs_and_json(self):
        r = TokenRisk(MINT, risk_score=42, risk=RISK_HIGH, flags=["x"])
        self.assertEqual(r["risk_score"], 42.0)
        self.assertIn("mint", json.loads(r.to_json()))
        self.assertIn("TokenRisk", repr(r))

    def test_missing_attr(self):
        with self.assertRaises(AttributeError):
            _ = TokenRisk(MINT).nope


# ---------------------------------------------------------------------------
# Pure analysis
# ---------------------------------------------------------------------------

class AnalyzeRiskTests(unittest.TestCase):
    def test_no_data_unknown(self):
        r = analyze_token_risk({"mint": MINT})
        self.assertEqual(r.risk, RISK_UNKNOWN)
        self.assertIsNone(r.risk_score)
        self.assertIn("no_data", r.flags)
        self.assertEqual(r.available_fields, 0)

    def test_negative_measurements_are_not_low_risk(self):
        r = analyze_token_risk({
            "mint": MINT,
            "marketcap_usd": -1,
            "fdv_usd": -1,
            "liquidity_usd": -1,
            "volume_24h_usd": -1,
            "holder_count": -1,
        })
        self.assertEqual(r.risk, RISK_UNKNOWN)
        self.assertIsNone(r.risk_score)

    def test_healthy_low(self):
        r = analyze_token_risk(healthy())
        self.assertEqual(r.risk, RISK_LOW)
        self.assertEqual(r.risk_score, 0.0)
        self.assertEqual(r.flags, [])
        self.assertEqual(r.fdv_mcap_ratio, 1.0)
        self.assertEqual(r.mcap_liq_ratio, 10.0)

    def test_dangerous_extreme(self):
        r = analyze_token_risk(dangerous())
        self.assertEqual(r.risk, RISK_EXTREME)
        self.assertEqual(r.risk_score, 100.0)
        for flag in ("extreme_fdv_dilution", "very_thin_liquidity",
                     "extreme_holder_concentration", "very_low_holder_count",
                     "high_bundle_rate", "high_rug_ratio"):
            self.assertIn(flag, r.flags)

    def test_fdv_dilution_medium(self):
        r = analyze_token_risk(healthy(fdv_usd=20_000_000))
        self.assertIn("fdv_dilution", r.flags)
        self.assertEqual(r.risk, RISK_LOW)

    def test_thin_liquidity(self):
        r = analyze_token_risk(healthy(liquidity_usd=10_000,
                                       marketcap_usd=None))
        self.assertIn("thin_liquidity", r.flags)
        self.assertEqual(r.risk_score, WEIGHTS["thin_liquidity"])

    def test_mcap_liq_ratio(self):
        r = analyze_token_risk(healthy(liquidity_usd=200_000))
        self.assertIn("high_mcap_liq_ratio", r.flags)

    def test_top_holder(self):
        r = analyze_token_risk(healthy(top_holder_pct=30))
        self.assertIn("high_holder_concentration", r.flags)

    def test_holder_count(self):
        r = analyze_token_risk(healthy(holder_count=300))
        self.assertIn("low_holder_count", r.flags)

    def test_bundle_alias(self):
        r = analyze_token_risk(healthy(bundle_rate=None, bundler_rate=0.4))
        self.assertIn("high_bundle_rate", r.flags)
        self.assertEqual(r.bundle_rate, 0.4)

    def test_volume_flags(self):
        r = analyze_token_risk(healthy(volume_24h_usd=10))
        self.assertIn("low_volume_ratio", r.flags)

    def test_zero_is_preserved(self):
        r = analyze_token_risk(healthy(bundle_rate=0, rug_ratio=0,
                                       volume_24h_usd=0))
        self.assertEqual(r.bundle_rate, 0.0)
        self.assertNotIn("high_bundle_rate", r.flags)

    def test_risk_boundaries(self):
        # Build scores via one flag at a time, keeping marketcap out so the
        # mcap/liquidity ratio does not add an extra flag.
        r = analyze_token_risk(healthy(liquidity_usd=10_000,
                                       marketcap_usd=None))
        self.assertEqual(r.risk, RISK_LOW)
        r = analyze_token_risk(healthy(liquidity_usd=10_000,
                                       marketcap_usd=None, top_holder_pct=30))
        self.assertEqual(r.risk_score, 25.0)
        self.assertEqual(r.risk, RISK_MEDIUM)
        r = analyze_token_risk(healthy(liquidity_usd=10_000,
                                       marketcap_usd=None, top_holder_pct=30,
                                       bundle_rate=0.4))
        self.assertEqual(r.risk, RISK_HIGH)

    def test_bad_input_fail_closed(self):
        r = analyze_token_risk(None)
        self.assertEqual(r.risk, RISK_UNKNOWN)
        self.assertEqual(r.mint, "")

    def test_confidence_passthrough(self):
        self.assertEqual(analyze_token_risk(healthy(confidence="medium")).confidence,
                         "medium")


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------

class RiskGateTests(unittest.TestCase):
    def test_acceptable(self):
        self.assertTrue(is_risk_acceptable(analyze_token_risk(healthy())))

    def test_not_acceptable(self):
        self.assertFalse(is_risk_acceptable(analyze_token_risk(dangerous())))

    def test_unknown_not_acceptable(self):
        self.assertFalse(is_risk_acceptable(TokenRisk(MINT)))

    def test_custom_limit(self):
        r = analyze_token_risk(healthy(liquidity_usd=10_000,
                                       marketcap_usd=None, top_holder_pct=30))
        self.assertFalse(is_risk_acceptable(r, max_score=20))
        self.assertTrue(is_risk_acceptable(r, max_score=30))

    def test_bad_input(self):
        self.assertFalse(is_risk_acceptable(None))

    def test_alias(self):
        self.assertTrue(risk_ok_for_paper(analyze_token_risk(healthy())))


# ---------------------------------------------------------------------------
# Fetch
# ---------------------------------------------------------------------------

class FetchTests(unittest.TestCase):
    def test_fetch_uses_source(self):
        src = FakeSource(token=healthy())
        r = fetch_token_risk(MINT, sources=[src], client=OnchainClient())
        self.assertEqual(r.risk, RISK_LOW)

    def test_fetch_no_data_unknown(self):
        r = fetch_token_risk(MINT, sources=[FakeSource()],
                             client=OnchainClient())
        self.assertEqual(r.risk, RISK_UNKNOWN)

    def test_safe_fetch_never_raises(self):
        class Boom(OnchainSource):
            name = "boom"

            def fetch_token_intel(self, mint):
                raise RuntimeError("boom")

        r = safe_token_risk(MINT, sources=[Boom()], client=OnchainClient())
        self.assertEqual(r.risk, RISK_UNKNOWN)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

class PersistenceTests(unittest.TestCase):
    def test_record_and_get(self):
        db = temp_db()
        r = analyze_token_risk(dangerous())
        aid = record_token_risk(r, db_path=db)
        row = get_token_risk(aid, db_path=db)
        self.assertEqual(row["mint"], MINT)
        self.assertEqual(row["risk"], RISK_EXTREME)
        self.assertEqual(row["risk_score"], 100.0)
        self.assertIn("high_rug_ratio", row["flags"])

    def test_latest(self):
        db = temp_db()
        record_token_risk(analyze_token_risk(healthy()), db_path=db)
        record_token_risk(analyze_token_risk(dangerous()), db_path=db)
        self.assertEqual(latest_token_risk(MINT, db_path=db)["risk"],
                         RISK_EXTREME)

    def test_missing_mint_raises(self):
        with self.assertRaises(ValueError):
            record_token_risk({"risk": RISK_LOW}, db_path=temp_db())

    def test_bad_type_raises(self):
        with self.assertRaises(ValueError):
            record_token_risk(42, db_path=temp_db())

    def test_summary(self):
        db = temp_db()
        record_token_risk(analyze_token_risk(healthy()), db_path=db)
        record_token_risk(analyze_token_risk(dangerous()), db_path=db)
        summary = risk_summary(db_path=db)
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["by_risk"][RISK_LOW], 1)
        self.assertEqual(summary["high_risk_count"], 1)
        self.assertEqual(summary["avg_risk_score"], 50.0)

    def test_additive(self):
        db = temp_db()
        record_token_risk(analyze_token_risk(healthy()), db_path=db)
        record_token_risk(analyze_token_risk(healthy()), db_path=db)
        self.assertEqual(risk_summary(db_path=db)["total"], 2)


# ---------------------------------------------------------------------------
# OOP wrapper
# ---------------------------------------------------------------------------

class TokenRiskAnalyzerTests(unittest.TestCase):
    def test_analyze_and_record(self):
        db = temp_db()
        analyzer = TokenRiskAnalyzer(db_path=db)
        a = analyzer.analyze(dangerous())
        aid = analyzer.record(a)
        self.assertEqual(analyzer.latest(MINT)["analysis_id"], aid)

    def test_fetch(self):
        src = FakeSource(token=healthy())
        analyzer = TokenRiskAnalyzer(sources=[src], client=OnchainClient())
        self.assertEqual(analyzer.fetch(MINT).risk, RISK_LOW)

    def test_safe_fetch(self):
        analyzer = TokenRiskAnalyzer(sources=[], client=OnchainClient())
        self.assertEqual(analyzer.safe_fetch(MINT).risk, RISK_UNKNOWN)

    def test_summary(self):
        db = temp_db()
        analyzer = TokenRiskAnalyzer(db_path=db)
        analyzer.record(analyze_token_risk(healthy()))
        self.assertEqual(analyzer.summary()["total"], 1)


# ---------------------------------------------------------------------------
# Decision helper
# ---------------------------------------------------------------------------

class DecisionHelperTests(unittest.TestCase):
    def test_advisory_result(self):
        db = temp_db()
        analysis = analyze_token_risk(healthy())
        with patch("ml.ml_base.token_risk.safe_token_risk",
                   return_value=analysis):
            out = risk_for_decision(MINT, db_path=db)
        self.assertTrue(out["advisory"])
        self.assertFalse(out["can_place_trade"])
        self.assertTrue(out["acceptable"])
        self.assertEqual(risk_summary(db_path=db)["total"], 1)

    def test_persistence_failure_does_not_raise(self):
        analysis = analyze_token_risk(healthy())
        with patch("ml.ml_base.token_risk.safe_token_risk",
                   return_value=analysis), \
                patch("ml.ml_base.token_risk.record_token_risk",
                      side_effect=RuntimeError("db down")):
            out = risk_for_decision(MINT, db_path=temp_db())
        self.assertEqual(out["mint"], MINT)


if __name__ == "__main__":
    unittest.main()
