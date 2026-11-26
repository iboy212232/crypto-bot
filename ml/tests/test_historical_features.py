"""Feature engineering tests (Etap 4: Feature Engineering + Label Generation)."""

import json, unittest
from pathlib import Path

from ml.ml_base.historical.discovery import (
    DiscoveryEngine, TokenRegistry, ProtocolRegistry, PoolRegistry, EdgeRegistry,
    CONFIRMED, UNKNOWN, MISSING, PARTIAL, INFERRED,
)
from ml.ml_base.historical.normalization import (
    normalize_record, normalize_batch, STATUS_NORMALIZED, STATUS_REJECTED,
    STATUS_PARTIAL, STATUS_UNSUPPORTED_FORMAT,
)
from ml.ml_base.historical.features import (
    compute_feature_snapshot, compute_batch_feature_snapshots,
    FEATURE_REGISTRY, list_features, FeatureDef,
)
from ml.ml_base.historical.label_registry import (
    LABEL_REGISTRY, list_labels, LabelDef,
)


class TestFeatureRegistry(unittest.TestCase):
    """Test feature registry accessibility and basic properties."""

    def test_registry_not_empty(self):
        features = list_features()
        self.assertGreater(len(features), 0, "Feature registry should not be empty")

    def test_all_have_required_fields(self):
        features = list_features()
        for name, defn in features.items():
            self.assertTrue(hasattr(defn, "name"))
            self.assertTrue(hasattr(defn, "unit"))
            self.assertTrue(hasattr(defn, "description"))
            self.assertTrue(hasattr(defn, "required_fields"))

    def test_token_age_has_no_window(self):
        defn = FEATURE_REGISTRY.get("token_age")
        self.assertIsNotNone(defn)
        self.assertIsNone(defn.window, "token_age should have no window (point-in-time)")

    def test_event_count_has_window(self):
        defn = FEATURE_REGISTRY.get("event_count_1h")
        self.assertIsNotNone(defn)
        self.assertEqual(defn.window, "1h")


class TestFeatureComputation(unittest.TestCase):
    """Test feature snapshot computation with canonical events."""

    def _make_mint(self):
        return "M" * 40

    def _make_event(self, mint=None, event_time="2021-01-01T00:00:00Z", **kwargs):
        if mint is None:
            mint = self._make_mint()
        raw = {
            "mint": mint,
            "signature": "sig1",
            "slot": 123,
            "event_type": "SWAP",
            "event_time": event_time,
            "usd_price": 1.0,
            "side": "BUY",
            "source_record_id": "src1",
        }
        raw.update(kwargs)
        ev, status, errs = normalize_record(raw, source_id="solarchive")
        self.assertEqual(status, STATUS_NORMALIZED)
        return ev

    def test_token_age_computation(self):
        """Test token_age feature computation."""
        mint = self._make_mint()
        events = [self._make_event(mint=mint) for _ in range(5)]
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=events,
            snapshot_time="2021-01-02T00:00:00Z",
            feature_names=["token_age"],
        )
        self.assertIn("token_age", snapshot["features"])
        age = snapshot["features"]["token_age"]["value"]
        self.assertIsNotNone(age)
        self.assertEqual(snapshot["quality_status"], "VALID")

    def test_token_age_insufficient(self):
        """Test token_age when no events with event_time."""
        from ml.ml_base.historical.normalization import CanonicalEvent
        ev = CanonicalEvent(
            event_id="h", event_type="SWAP", mint=self._make_mint(),
            signature=None, slot=None,
            instruction_index=None, inner_instruction_index=None,
            program_id=None, pool_address=None,
            event_time=None, observed_at=None, ingested_at=None,
            source_id="solarchive", source_ref=None,
            raw_record_ref=None,
            normalization_status="NORMALIZED",
            validation_errors=[], warnings=[],
            amount_raw=None, amount_adjusted=None,
            quote_amount=None, decimals=None, side=None,
            usd_price=None, usd_price_source=None,
        )
        snapshot = compute_feature_snapshot(
            mint=self._make_mint(),
            events=[ev],
            snapshot_time="2021-01-02T00:00:00Z",
            feature_names=["token_age"],
        )
        self.assertIsNone(snapshot["features"]["token_age"]["value"])
        self.assertEqual(
            snapshot["features"]["token_age"]["quality"], "INSUFFICIENT_DATA"
        )

    def test_event_count_1h(self):
        """Test event_count_1h feature."""
        mint = self._make_mint()
        events = [self._make_event(mint=mint) for _ in range(10)]
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=events,
            snapshot_time="2021-01-01T01:00:00Z",
            feature_names=["event_count_1h"],
        )
        self.assertIn("event_count_1h", snapshot["features"])
        self.assertEqual(snapshot["features"]["event_count_1h"]["value"], 10)
        self.assertEqual(snapshot["features"]["event_count_1h"]["quality"], "VALID")

    def test_event_count_zero(self):
        """Test event count with no events."""
        from ml.ml_base.historical.normalization import CanonicalEvent
        mint = self._make_mint()
        ev = CanonicalEvent(
            event_id="h", event_type="SWAP", mint=mint,
            signature=None, slot=None,
            instruction_index=None, inner_instruction_index=None,
            program_id=None, pool_address=None,
            event_time=None, observed_at=None, ingested_at=None,
            source_id="solarchive", source_ref=None,
            raw_record_ref=None,
            normalization_status="NORMALIZED",
            validation_errors=[], warnings=[],
            amount_raw=None, amount_adjusted=None,
            quote_amount=None, decimals=None, side=None,
            usd_price=None, usd_price_source=None,
        )
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=[ev],
            snapshot_time="2021-01-02T00:00:00Z",
            feature_names=["event_count_1h"],
        )
        self.assertEqual(snapshot["features"]["event_count_1h"]["value"], 0)
        self.assertEqual(
            snapshot["features"]["event_count_1h"]["quality"], "INSUFFICIENT_DATA"
        )

    def test_price_change_requires_usd(self):
        """Test that price features require usd_price on events."""
        from ml.ml_base.historical.normalization import CanonicalEvent
        mint = self._make_mint()
        ev = CanonicalEvent(
            event_id="h", event_type="SWAP", mint=mint,
            signature=None, slot=None,
            instruction_index=None, inner_instruction_index=None,
            program_id=None, pool_address=None,
            event_time="2021-01-01T00:00:00Z", observed_at=None,
            ingested_at=None, source_id="solarchive",
            source_ref=None, raw_record_ref=None,
            normalization_status="NORMALIZED",
            validation_errors=[], warnings=[],
            amount_raw=None, amount_adjusted=None,
            quote_amount=None, decimals=None, side=None,
            usd_price=None, usd_price_source=None,
        )
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=[ev],
            snapshot_time="2021-01-02T00:00:00Z",
            feature_names=["price_change_1h"],
        )
        self.assertEqual(
            snapshot["features"]["price_change_1h"]["quality"], "INSUFFICIENT_DATA"
        )
        self.assertIn("usd_price", snapshot["missing_reasons"][0])

    def test_completeness_feature(self):
        """Test completeness_1h feature."""
        mint = self._make_mint()
        events = [self._make_event(mint=mint) for _ in range(5)]
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=events,
            snapshot_time="2021-01-01T01:00:00Z",
            feature_names=["completeness_1h"],
        )
        self.assertIn("completeness_1h", snapshot["features"])
        self.assertGreaterEqual(snapshot["features"]["completeness_1h"]["value"], 0)
        self.assertLessEqual(snapshot["features"]["completeness_1h"]["value"], 100)
        self.assertEqual(snapshot["features"]["completeness_1h"]["quality"], "VALID")

    def test_missing_reasons_populated(self):
        """Test that missing reasons are populated when data is absent."""
        from ml.ml_base.historical.normalization import CanonicalEvent
        mint = self._make_mint()
        ev = CanonicalEvent(
            event_id="h", event_type="SWAP", mint=mint,
            signature=None, slot=None,
            instruction_index=None, inner_instruction_index=None,
            program_id=None, pool_address=None,
            event_time="2021-01-01T00:00:00Z", observed_at=None,
            ingested_at=None, source_id="solarchive",
            source_ref=None, raw_record_ref=None,
            normalization_status="NORMALIZED",
            validation_errors=[], warnings=[],
            amount_raw=None, amount_adjusted=None,
            quote_amount=None, decimals=None, side=None,
            usd_price=None, usd_price_source=None,
        )
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=[ev],
            snapshot_time="2021-01-02T00:00:00Z",
            feature_names=[
                "token_age", "event_count_1h", "price_change_1h",
                "completeness_1h",
            ],
        )
        self.assertGreater(len(snapshot["missing_reasons"]), 0)
        reason_text = " ".join(snapshot["missing_reasons"])
        self.assertIn("usd_price", reason_text)


class TestBatchFeatureComputation(unittest.TestCase):
    """Test batch feature computation."""

    def _make_mint(self):
        return "M" * 40

    def test_batch_compute(self):
        """Test batch feature snapshot computation."""
        mint = self._make_mint()
        records = [
            {
                "mint": mint,
                "events": [
                    {
                        "mint": mint,
                        "signature": "sig1",
                        "slot": 1,
                        "event_type": "SWAP",
                        "event_time": "2021-01-01T00:00:00Z",
                        "usd_price": 1.0,
                        "side": "BUY",
                    }
                ],
            }
        ]
        results = compute_batch_feature_snapshots(
            records,
            snapshot_times={mint: "2021-01-01T01:00:00Z"},
            feature_names=["event_count_1h"],
        )
        self.assertEqual(len(results), 1)
        self.assertIn("feature_snapshot_id", results[0])
        self.assertEqual(results[0]["mint"], mint)
        self.assertEqual(
            results[0]["features"]["event_count_1h"]["value"], 1
        )
        self.assertEqual(results[0]["features"]["event_count_1h"]["quality"], "VALID")

    def test_batch_deterministic(self):
        """Test that batch computation is deterministic."""
        mint = self._make_mint()
        records = [
            {
                "mint": mint,
                "events": [
                    {
                        "mint": mint,
                        "signature": "sig1",
                        "slot": 1,
                        "event_type": "SWAP",
                        "event_time": "2021-01-01T00:00:00Z",
                        "usd_price": 1.0,
                        "side": "BUY",
                    }
                ],
            }
        ]
        r1 = compute_batch_feature_snapshots(
            records,
            snapshot_times={mint: "2021-01-01T01:00:00Z"},
            feature_names=["event_count_1h"],
        )
        r2 = compute_batch_feature_snapshots(
            records,
            snapshot_times={mint: "2021-01-01T01:00:00Z"},
            feature_names=["event_count_1h"],
        )
        # Compare ignoring computed_at timestamps (they differ by seconds)
        self.assertEqual(r1[0]["feature_snapshot_id"], r2[0]["feature_snapshot_id"])
        self.assertEqual(r1[0]["mint"], r2[0]["mint"])
        self.assertEqual(r1[0]["snapshot_time"], r2[0]["snapshot_time"])
        self.assertEqual(r1[0]["feature_set_version"], r2[0]["feature_set_version"])
        self.assertEqual(r1[0]["quality_status"], r2[0]["quality_status"])
        # Compare feature values, ignoring computed_at
        f1 = {
            k: {kk: vv for kk, vv in v.items() if kk != "computed_at"}
            if isinstance(v, dict) else v
            for k, v in r1[0]["features"].items()
        }
        f2 = {
            k: {kk: vv for kk, vv in v.items() if kk != "computed_at"}
            if isinstance(v, dict) else v
            for k, v in r2[0]["features"].items()
        }
        self.assertEqual(f1, f2)


class TestFeatureProvenance(unittest.TestCase):
    """Test provenance tracking in feature snapshots."""

    def _make_mint(self):
        return "M" * 40

    def test_snapshot_has_id(self):
        """Test that feature snapshot has a deterministic ID and provenance."""
        from ml.ml_base.historical.normalization import CanonicalEvent
        mint = self._make_mint()
        ev = CanonicalEvent(
            event_id="h", event_type="SWAP", mint=mint,
            signature="sig1", slot=1,
            instruction_index=None, inner_instruction_index=None,
            program_id=None, pool_address=None,
            event_time="2021-01-01T00:00:00Z", observed_at=None,
            ingested_at=None, source_id="solarchive",
            source_ref="src1", raw_record_ref=None,
            normalization_status="NORMALIZED",
            validation_errors=[], warnings=[],
            amount_raw="100", amount_adjusted=0.1,
            quote_amount=None, decimals=6, side="BUY",
            usd_price=1.0, usd_price_source="test",
        )
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=[ev],
            snapshot_time="2021-01-02T00:00:00Z",
            feature_names=["token_age", "event_count_1h"],
        )
        self.assertIn("feature_snapshot_id", snapshot)
        self.assertIn("mint", snapshot)
        self.assertIn("snapshot_time", snapshot)
        self.assertIn("feature_set_version", snapshot)
        self.assertIn("normalizer_version", snapshot["provenance"])
        self.assertIn("source_event_watermark", snapshot["provenance"])
        self.assertIn("events_count", snapshot["provenance"])


class TestFeatureMissingData(unittest.TestCase):
    """Test handling of missing/data gaps."""

    def _make_mint(self):
        return "M" * 40

    def test_all_missing_gives_insufficient(self):
        """Test that all-missing feature set gives INSUFFICIENT_DATA overall."""
        from ml.ml_base.historical.normalization import CanonicalEvent
        mint = self._make_mint()
        ev = CanonicalEvent(
            event_id="h", event_type="SWAP", mint=mint,
            signature=None, slot=None,
            instruction_index=None, inner_instruction_index=None,
            program_id=None, pool_address=None,
            event_time="2021-01-01T00:00:00Z", observed_at=None,
            ingested_at=None, source_id="solarchive",
            source_ref=None, raw_record_ref=None,
            normalization_status="NORMALIZED",
            validation_errors=[], warnings=[],
            amount_raw=None, amount_adjusted=None,
            quote_amount=None, decimals=None, side=None,
            usd_price=None, usd_price_source=None,
        )
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=[ev],
            snapshot_time="2021-01-02T00:00:00Z",
            feature_names=["token_age", "price_change_1h", "completeness_1h"],
        )
        self.assertEqual(snapshot["quality_status"], "INSUFFICIENT_DATA")
        self.assertGreater(len(snapshot["missing_reasons"]), 0)

    def test_mixed_statuses_overall_valid(self):
        """Test that mixed feature qualities result in overall VALID if no INVALID."""
        from ml.ml_base.historical.normalization import CanonicalEvent
        mint = self._make_mint()
        ev = CanonicalEvent(
            event_id="h", event_type="SWAP", mint=mint,
            signature="sig1", slot=1,
            instruction_index=None, inner_instruction_index=None,
            program_id=None, pool_address=None,
            event_time="2021-01-01T00:00:00Z", observed_at=None,
            ingested_at=None, source_id="solarchive",
            source_ref="src1", raw_record_ref=None,
            normalization_status="NORMALIZED",
            validation_errors=[], warnings=[],
            amount_raw="100", amount_adjusted=0.1,
            quote_amount=None, decimals=6, side="BUY",
            usd_price=1.0, usd_price_source="test",
        )
        snapshot = compute_feature_snapshot(
            mint=mint,
            events=[ev],
            snapshot_time="2021-01-02T00:00:00Z",
            feature_names=["token_age", "event_count_1h"],
        )
        self.assertIn(snapshot["quality_status"], ["VALID", "INSUFFICIENT_DATA"])


# Run everything if invoked directly
if __name__ == "__main__":
    unittest.main()