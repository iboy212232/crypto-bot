"""Label generation tests (Stage 4: Feature Engineering + Label Generation)."""

import json, unittest
from pathlib import Path
from datetime import datetime, timezone

from ml.ml_base.historical.discovery import DiscoveryEngine
from ml.ml_base.historical.normalization import (
    normalize_record, normalize_batch,
    STATUS_NORMALIZED, STATUS_REJECTED, STATUS_PARTIAL,
)
from ml.ml_base.historical.features import compute_feature_snapshot
from ml.ml_base.historical.labels import (
    generate_label, generate_batch_labels,
    LABEL_OBSERVED, LABEL_POSITIVE, LABEL_NEGATIVE,
    LABEL_CENSORED, LABEL_INSUFFICIENT, LABEL_SOURCE_BLOCKED,
)
from ml.ml_base.historical.feature_registry import FEATURE_REGISTRY
from ml.ml_base.historical.label_registry import list_labels


class TestLabelRegistry(unittest.TestCase):
    """Test label registry accessibility and basic properties."""

    def test_registry_not_empty(self):
        labels = list_labels()
        self.assertGreater(len(labels), 0, "Label registry should not be empty")

    def test_all_have_required_fields(self):
        labels = list_labels()
        for name, defn in labels.items():
            self.assertTrue(hasattr(defn, "name"))
            self.assertTrue(hasattr(defn, "horizon"))
            self.assertTrue(hasattr(defn, "label_type"))
            self.assertTrue(hasattr(defn, "required_features"))

    def test_binary_label_type(self):
        """Test that binary labels have label_type='binary'."""
        labels = list_labels()
        for name, defn in labels.items():
            if "hit_" in name or "survived" in name or "inactivity" in name:
                self.assertEqual(
                    defn.label_type, "binary",
                    f"Label {name} should be binary type"
                )

    def test_continuous_label_type(self):
        """Test that continuous labels have label_type='continuous'."""
        labels = list_labels()
        for name, defn in labels.items():
            if "max_return_" in name or "drawdown_" in name:
                self.assertEqual(
                    defn.label_type, "continuous",
                    f"Label {name} should be continuous type"
                )


class TestLabelGeneration(unittest.TestCase):
    """Test label generation with canonical events."""

    def _make_mint(self):
        return "M" * 40

    def _make_canonical_event(self, usd_price=1.0):
        """Create a CanonicalEvent directly."""
        from ml.ml_base.historical.normalization import CanonicalEvent
        return CanonicalEvent(
            event_id="h", event_type="SWAP", mint=self._make_mint(),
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
            usd_price=usd_price, usd_price_source="test",
        )

    def test_hit_50pct_binary_label(self):
        """Test binary hit label generation with sufficient data."""
        ev = self._make_canonical_event(usd_price=1.0)
        label = generate_label(
            label_name="hit_+50pct_1h",
            mint=self._make_mint(),
            snapshot_time="2021-01-02T00:00:00Z",
            events=[ev],
            observation_end_time="2021-01-02T01:00:00Z",
        )
        self.assertIn("status", label)
        self.assertIn("value", label)
        self.assertIn("reason", label)
        self.assertIn("label_id", label)
        self.assertIn("provenance", label)
        self.assertIn("anchor_time", label)

    def test_hit_50pct_censored_not_negative(self):
        """Key test: CENSORED must NOT be automatically NEGATIVE per spec."""
        ev = self._make_canonical_event(usd_price=1.0)
        label = generate_label(
            label_name="hit_+50pct_1h",
            mint=self._make_mint(),
            snapshot_time="2021-01-02T00:00:00Z",
            events=[ev],
            observation_end_time="2021-01-02T00:30:00Z",  # Before 1h horizon
        )
        # Should be CENSORED or INSUFFICIENT, not NEGATIVE
        self.assertNotEqual(label["status"], LABEL_NEGATIVE,
                           "CENSORED should not be NEGATIVE per spec")
        # Should be CENSORED or INSUFFICIENT
        self.assertIn(
            label["status"], [LABEL_CENSORED, LABEL_INSUFFICIENT],
            "Should be CENSORED or INSUFFICIENT, not NEGATIVE"
        )

    def test_survival_requires_coverage(self):
        """Full horizon without survival proof must not be POSITIVE."""
        ev = self._make_canonical_event(usd_price=1.0)
        label = generate_label(
            label_name="survived_24h",
            mint=self._make_mint(),
            snapshot_time="2021-01-02T00:00:00Z",
            events=[ev],
            observation_end_time="2021-01-03T00:00:00Z",  # 24h horizon observed
        )
        self.assertIn("status", label)
        self.assertNotEqual(label["status"], LABEL_POSITIVE)
        self.assertIn(
            label["status"],
            [LABEL_SOURCE_BLOCKED, LABEL_INSUFFICIENT, LABEL_OBSERVED],
        )

    def test_censored_vs_negative_key_test(self):
        """Critical: CENSORED must NOT be automatically NEGATIVE per spec."""
        # Observation ends well before 24h horizon (only 6h observed)
        ev = self._make_canonical_event(usd_price=1.0)
        label = generate_label(
            label_name="survived_24h",
            mint=self._make_mint(),
            snapshot_time="2021-01-02T00:00:00Z",
            events=[ev],
            observation_end_time="2021-01-02T06:00:00Z",  # Only 6h observed
        )
        # Per spec: CENSORED when observation ends before horizon
        # NOT automatically NEGATIVE
        self.assertNotEqual(label["status"], LABEL_NEGATIVE,
                           "CENSORED should not be NEGATIVE per spec")
        # Should be CENSORED or INSUFFICIENT or SOURCE_BLOCKED
        self.assertIn(
            label["status"], [LABEL_CENSORED, LABEL_INSUFFICIENT, LABEL_SOURCE_BLOCKED],
            "Should be CENSORED/INSUFFICIENT/SOURCE_BLOCKED, not NEGATIVE"
        )

    def test_label_observed_when_full_horizon(self):
        """Full horizon without proof is not a POSITIVE survival label."""
        ev = self._make_canonical_event(usd_price=1.0)
        label = generate_label(
            label_name="survived_24h",
            mint=self._make_mint(),
            snapshot_time="2021-01-02T00:00:00Z",
            events=[ev],
            observation_end_time="2021-01-03T00:00:00Z",  # Exactly 24h observed
        )
        self.assertNotEqual(label["status"], LABEL_POSITIVE)
        self.assertNotEqual(label["status"], LABEL_NEGATIVE)
        self.assertIn(
            label["status"],
            [LABEL_SOURCE_BLOCKED, LABEL_INSUFFICIENT, LABEL_OBSERVED],
        )

    def test_label_deterministic_id(self):
        """Test that label ID is deterministic for same inputs."""
        ev = self._make_canonical_event(usd_price=1.0)
        label1 = generate_label(
            label_name="hit_+50pct_1h",
            mint=self._make_mint(),
            snapshot_time="2021-01-02T00:00:00Z",
            events=[ev],
            observation_end_time="2021-01-02T01:00:00Z",
        )
        label2 = generate_label(
            label_name="hit_+50pct_1h",
            mint=self._make_mint(),
            snapshot_time="2021-01-02T00:00:00Z",
            events=[ev],
            observation_end_time="2021-01-02T01:00:00Z",
        )
        self.assertEqual(label1["label_id"], label2["label_id"])

    def test_label_provenance_components(self):
        """Test that label provenance has all required components."""
        ev = self._make_canonical_event(usd_price=1.0)
        label = generate_label(
            label_name="hit_+50pct_1h",
            mint=self._make_mint(),
            snapshot_time="2021-01-02T00:00:00Z",
            events=[ev],
            observation_end_time="2021-01-02T01:00:00Z",
        )
        prov = label["provenance"]
        self.assertIn("label_id", prov)
        self.assertIn("mint", prov)
        self.assertIn("label_name", prov)
        self.assertIn("snapshot_time", prov)
        self.assertIn("observation_end_time", prov)
        self.assertIn("label_set_version", prov)
        self.assertIn("normalizer_version", prov)
        self.assertIn("censorship_applied", prov)
        self.assertIn("censorship_reason", prov)

    def test_batch_label_generation(self):
        """Test batch label generation."""
        ev = self._make_canonical_event(usd_price=1.0)
        mint = self._make_mint()
        records = [
            {
                "mint": mint,
                "events": [
                    {
                        "mint": mint, "signature": "sig1", "slot": 1,
                        "event_type": "SWAP", "event_time": "2021-01-01T00:00:00Z",
                        "usd_price": 1.0, "side": "BUY"
                    }
                ],
            }
        ]
        # Normalize events first
        from ml.ml_base.historical.normalization import normalize_batch
        events, report = normalize_batch([
            {"mint": mint, "signature": "sig1", "slot": 1,
             "event_type": "SWAP", "event_time": "2021-01-01T00:00:00Z",
             "usd_price": 1.0, "side": "BUY"}
        ])
        labels = generate_batch_labels(
            records,
            snapshot_times={mint: "2021-01-02T00:00:00Z"},
            label_names=["hit_+50pct_1h"],
        )
        self.assertEqual(len(labels), 1)
        self.assertIn("label_id", labels[0])
        self.assertIn("status", labels[0])


# Run everything if invoked directly
if __name__ == "__main__":
    unittest.main()