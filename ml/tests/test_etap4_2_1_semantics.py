"""STAGE 4.2.1 semantic audit tests (offline, deterministic).

The tests check value, status, reason and provenance -- not just that a
calculator returned something. No network, imports, training or runtime state
is involved.
"""

import unittest
from datetime import datetime, timezone

from ml.ml_base.historical import feature_registry as stale_registry
from ml.ml_base.historical.contracts import CONTRACT_VERSION, SourceCoverageInterval
from ml.ml_base.historical.features import (
    FEATURE_CALCULATOR_VERSION,
    _covered_minutes_from_coverage,
    _covered_protocols,
    compute_batch_feature_snapshots,
    compute_feature_snapshot,
)
from ml.ml_base.historical.label_registry import LABEL_REGISTRY
from ml.ml_base.historical.labels import (
    LABEL_CALCULATOR_VERSION,
    LABEL_CENSORED,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    LABEL_SOURCE_BLOCKED,
    generate_batch_labels,
    generate_label,
)
from ml.ml_base.historical.normalization import (
    STATUS_NORMALIZED,
    STATUS_PARTIAL,
    STATUS_REJECTED,
    CanonicalEvent,
    normalize_record,
)

MINT = "M" * 40
OTHER = "N" * 40
SNAP = "2021-01-01T00:00:00Z"
END = "2021-01-02T00:00:00Z"
WINDOW_END = "2021-01-01T01:00:00Z"


def _dt(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _event(event_type="SWAP", event_time=SNAP, status=STATUS_NORMALIZED, mint=MINT, **kwargs):
    return CanonicalEvent(
        event_id=kwargs.pop("event_id", f"e:{event_type}:{event_time}:{mint}"),
        event_type=event_type,
        mint=mint,
        signature="sig",
        slot=1,
        event_time=event_time,
        observed_at=kwargs.pop("observed_at", event_time),
        source_id=kwargs.pop("source_id", "solarchive"),
        normalization_status=status,
        normalizer_version=kwargs.pop("normalizer_version", "1.0.0"),
        schema_version=kwargs.pop("schema_version", 1),
        **kwargs,
    )


def _coverage(start=SNAP, end=END, status="CONFIRMED", source_id="solarchive",
              protocols=None, **kwargs):
    item = SourceCoverageInterval(
        source_id=source_id, start_time=start, end_time=end, status=status,
        import_id="imp-1", partition_id="part-1", provenance={"kind": "audit-test"},
        **kwargs,
    )
    if protocols is not None:
        item.protocols = list(protocols)
    return item


def _age(events, snapshot=SNAP):
    out = compute_feature_snapshot(MINT, events, snapshot, feature_names=["token_age"])
    return out["features"]["token_age"], out


def _survival(end=None, **overrides):
    evidence = {
        "status": "CONFIRMED",
        "kind": "continuous_tradability",
        "start_time": SNAP,
        "end_time": end or END,
        "provenance": {"source_id": "solarchive", "kind": "audit-test"},
    }
    evidence.update(overrides)
    return evidence


def _edge(**overrides):
    edge = {
        "status": "CONFIRMED",
        "from_id": MINT,
        "to_id": OTHER,
        "edge_type": "migration",
        "created_at": "2021-01-01T12:00:00Z",
        "provenance": {"source_id": "stage2", "kind": "audit-test"},
    }
    edge.update(overrides)
    return edge


def _label(**overrides):
    args = dict(
        label_name="survived_24h", mint=MINT, snapshot_time=SNAP, events=[],
        observation_end_time=END,
    )
    args.update(overrides)
    return generate_label(**args)


class TestTokenMintFailClosed(unittest.TestCase):
    """A: only explicit, canonical, matching TOKEN_MINT proves token age."""

    def test_normalizer_output_proves_age_and_provenance(self):
        raw = {
            "event_type": "TOKEN_MINT", "mint": MINT, "signature": "sig",
            "slot": 1, "event_time": SNAP, "source_record_id": "rec-1",
        }
        event, status, messages = normalize_record(raw, source_id="solarchive")
        self.assertEqual(status, STATUS_NORMALIZED)
        self.assertEqual(messages, [])
        for name in ("event_id", "source_id", "normalizer_version", "schema_version"):
            self.assertTrue(getattr(event, name))
        age, snapshot = _age([event])
        self.assertEqual(age["value"], 0)
        self.assertEqual(age["quality"], "VALID")
        self.assertEqual(snapshot["calculator_version"], FEATURE_CALCULATOR_VERSION)
        self.assertEqual(snapshot["provenance"]["calculator_version"], FEATURE_CALCULATOR_VERSION)

    def test_partial_status_never_proves_mint(self):
        age, _ = _age([_event("TOKEN_MINT", status=STATUS_PARTIAL)])
        self.assertIsNone(age["value"])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_rejected_status_never_proves_mint(self):
        age, _ = _age([_event("TOKEN_MINT", status=STATUS_REJECTED)])
        self.assertIsNone(age["value"])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_unknown_status_never_proves_mint(self):
        age, _ = _age([_event("TOKEN_MINT", status="UNKNOWN")])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_dict_style_inferred_status_never_proves_mint(self):
        ev = _event("TOKEN_MINT")
        ev.status = "INFERRED"
        age, _ = _age([ev])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_dict_provenance_partial_status_never_proves_mint(self):
        ev = _event("TOKEN_MINT")
        ev.provenance = {"status": "PARTIAL"}
        age, _ = _age([ev])
        self.assertIsNone(age["value"])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_dict_provenance_unconfirmed_flag_never_proves_mint(self):
        ev = _event("TOKEN_MINT")
        ev.provenance = {"status": "CONFIRMED", "normalizer_confirmed": False}
        age, _ = _age([ev])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_dict_provenance_mint_mismatch_never_proves_mint(self):
        ev = _event("TOKEN_MINT")
        ev.provenance = {"status": "CONFIRMED", "mint": OTHER}
        age, _ = _age([ev])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_missing_canonical_provenance_fields_never_prove_mint(self):
        age, _ = _age([_event("TOKEN_MINT", event_id="")])
        self.assertIsNone(age["value"])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_mint_of_another_token_is_not_our_creation(self):
        age, _ = _age([_event("TOKEN_MINT", mint=OTHER)])
        self.assertIsNone(age["value"])
        self.assertIn(age["quality"], ("UNKNOWN", "INSUFFICIENT_DATA"))

    def test_conflicting_mint_times_are_unknown(self):
        events = [
            _event("TOKEN_MINT", event_time="2021-01-01T00:00:00Z"),
            _event("TOKEN_MINT", event_time="2021-01-01T01:00:00Z",
                   event_id="e:other-mint"),
        ]
        age, _ = _age(events, snapshot=WINDOW_END)
        self.assertIsNone(age["value"])
        self.assertEqual(age["quality"], "UNKNOWN")

    def test_batch_snapshot_carries_calculator_version(self):
        rows = [{"mint": MINT, "snapshot_time": SNAP, "events": []}]
        out = compute_batch_feature_snapshots(rows)
        self.assertTrue(out)
        self.assertEqual(out[0]["calculator_version"], FEATURE_CALCULATOR_VERSION)


class TestCoverageIntervalAccounting(unittest.TestCase):
    """B: partial intervals merge per source; statuses and rules are explicit."""

    def test_adjacent_partial_intervals_merge_to_full(self):
        items = [
            _coverage(SNAP, "2021-01-01T00:30:00Z", source_id="a"),
            _coverage("2021-01-01T00:30:00Z", WINDOW_END, source_id="a"),
        ]
        covered, total, sources, has_cov = _covered_minutes_from_coverage(
            items, _dt(WINDOW_END), 60
        )
        self.assertEqual((covered, total, has_cov), (60, 60, True))
        self.assertEqual(sources, 1)

    def test_overlaps_are_counted_once(self):
        items = [
            _coverage(SNAP, "2021-01-01T00:40:00Z", source_id="a"),
            _coverage("2021-01-01T00:20:00Z", WINDOW_END, source_id="a"),
        ]
        covered, _, _, _ = _covered_minutes_from_coverage(items, _dt(WINDOW_END), 60)
        self.assertEqual(covered, 60)

    def test_partial_status_never_counts(self):
        items = [
            _coverage(SNAP, "2021-01-01T00:30:00Z", source_id="a"),
            _coverage("2021-01-01T00:30:00Z", WINDOW_END, status="PARTIAL",
                      source_id="a"),
        ]
        covered, _, _, has_cov = _covered_minutes_from_coverage(
            items, _dt(WINDOW_END), 60
        )
        # Only the explicitly confirmed half counts; PARTIAL is not credited.
        self.assertEqual(covered, 30)
        self.assertIs(has_cov, True)

    def test_gap_missing_unknown_statuses_never_count(self):
        for status in ("GAP", "MISSING", "UNKNOWN"):
            with self.subTest(status=status):
                covered, _, _, has_cov = _covered_minutes_from_coverage(
                    [_coverage(SNAP, WINDOW_END, status=status, source_id="a")],
                    _dt(WINDOW_END), 60,
                )
                self.assertIsNone(covered)
                self.assertIs(has_cov, True)

    def test_partial_interval_reduces_feature_completeness(self):
        out = compute_feature_snapshot(
            MINT, [], WINDOW_END, feature_names=["completeness_1h"],
            source_coverage=[_coverage("2021-01-01T00:15:00Z", WINDOW_END)],
        )
        feature = out["features"]["completeness_1h"]
        self.assertEqual(feature["value"], 75.0)
        self.assertEqual(feature["quality"], "PARTIAL")

    def test_multi_source_without_rule_is_unknown(self):
        items = [
            _coverage(SNAP, WINDOW_END, source_id="a"),
            _coverage(SNAP, WINDOW_END, source_id="b"),
        ]
        covered, _, _, has_cov = _covered_minutes_from_coverage(
            items, _dt(WINDOW_END), 60
        )
        self.assertIsNone(covered)
        self.assertEqual(has_cov, "MULTI_SOURCE")

    def test_multi_source_union_rule(self):
        items = [
            _coverage(SNAP, "2021-01-01T00:30:00Z", source_id="a"),
            _coverage("2021-01-01T00:30:00Z", WINDOW_END, source_id="b"),
        ]
        covered, _, _, _ = _covered_minutes_from_coverage(
            items, _dt(WINDOW_END), 60, "union"
        )
        self.assertEqual(covered, 60)

    def test_multi_source_intersection_rule(self):
        items = [
            _coverage(SNAP, WINDOW_END, source_id="a"),
            _coverage("2021-01-01T00:30:00Z", WINDOW_END, source_id="b"),
        ]
        covered, _, _, _ = _covered_minutes_from_coverage(
            items, _dt(WINDOW_END), 60, "intersection"
        )
        self.assertEqual(covered, 30)

    def test_unknown_aggregation_rule_is_not_silently_union(self):
        covered, _, _, has_cov = _covered_minutes_from_coverage(
            [_coverage(SNAP, WINDOW_END, source_id="a")],
            _dt(WINDOW_END), 60, " westward ",
        )
        self.assertIsNone(covered)
        self.assertEqual(has_cov, "UNKNOWN_RULE")

    def test_metadata_without_usable_intervals_is_not_measured_zero(self):
        covered, _, _, has_cov = _covered_minutes_from_coverage(
            [_coverage(SNAP, WINDOW_END, status="UNKNOWN", source_id="a")],
            _dt(WINDOW_END), 60,
        )
        self.assertIsNone(covered)
        self.assertIs(has_cov, True)
        out = compute_feature_snapshot(
            MINT, [], WINDOW_END, feature_names=["completeness_1h"],
            source_coverage=[_coverage(SNAP, WINDOW_END, status="UNKNOWN")],
        )
        self.assertIsNone(out["features"]["completeness_1h"]["value"])
        self.assertEqual(out["features"]["completeness_1h"]["quality"], "UNKNOWN")

    def test_no_metadata_is_distinct_from_unusable_metadata(self):
        covered, _, _, has_cov = _covered_minutes_from_coverage([], _dt(WINDOW_END), 60)
        self.assertEqual(covered, 0)
        self.assertIs(has_cov, False)

    def test_half_open_minute_buckets(self):
        one_minute = [_coverage(SNAP, "2021-01-01T00:01:00Z", source_id="a")]
        covered, _, _, _ = _covered_minutes_from_coverage(
            one_minute, _dt(WINDOW_END), 60
        )
        self.assertEqual(covered, 1)
        outside = [_coverage("2020-12-31T23:00:00Z", SNAP, source_id="a")]
        covered, _, _, has_cov = _covered_minutes_from_coverage(
            outside, _dt(WINDOW_END), 60
        )
        self.assertIsNone(covered)
        self.assertIs(has_cov, True)

    def test_protocol_scope_requires_full_coverage_per_protocol(self):
        items = [
            _coverage(SNAP, WINDOW_END, source_id="a", protocols=["raydium"]),
            _coverage(SNAP, "2021-01-01T00:30:00Z", source_id="a",
                      protocols=["orca"]),
        ]
        covered = _covered_protocols(items, ["raydium", "orca"], _dt(WINDOW_END), 60)
        self.assertEqual(covered, ["raydium"])

    def test_contract_version_and_protocol_field(self):
        self.assertEqual(CONTRACT_VERSION, 3)
        item = _coverage(SNAP, END, protocols=["raydium", "orca"])
        self.assertEqual(item.validate()[0], True)
        self.assertEqual(item.to_dict()["protocols"], ["raydium", "orca"])
        self.assertEqual(_coverage(SNAP, END).to_dict()["protocols"], [])


class TestSurvivalRequiresRealProof(unittest.TestCase):
    """C: a single event is never proof of 24h survival."""

    def test_full_interval_and_coverage_is_positive(self):
        label = _label(
            source_coverage=[_coverage(SNAP, END)], survival_evidence=_survival()
        )
        self.assertEqual(label["status"], LABEL_POSITIVE)
        self.assertEqual(label["value"], 1.0)
        self.assertTrue(label["provenance"]["coverage_full"])
        self.assertEqual(_dt(label["provenance"]["survival_evidence_end"]), _dt(END))
        self.assertEqual(label["provenance"]["calculator_version"], LABEL_CALCULATOR_VERSION)

    def test_evidence_without_coverage_is_source_blocked(self):
        label = _label(survival_evidence=_survival())
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertIsNone(label["value"])
        self.assertIn("coverage", label["reason"])

    def test_evidence_with_partial_coverage_is_source_blocked(self):
        label = _label(
            source_coverage=[_coverage(SNAP, "2021-01-01T12:00:00Z")],
            survival_evidence=_survival(),
        )
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertFalse(label["provenance"]["coverage_full"])

    def test_single_swap_event_is_not_survival_evidence(self):
        swap = _event("SWAP", event_time="2021-01-01T12:00:00Z")
        label = _label(
            events=[swap], source_coverage=[_coverage(SNAP, END)],
            survival_evidence={"status": "CONFIRMED", "kind": "swap",
                               "provenance": {"source_id": "solarchive"}},
        )
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertIsNone(label["value"])
        self.assertIn("continuous", label["reason"])

    def test_inferred_evidence_is_source_blocked(self):
        label = _label(
            source_coverage=[_coverage(SNAP, END)],
            survival_evidence=_survival(status="INFERRED"),
        )
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)

    def test_evidence_without_provenance_is_source_blocked(self):
        evidence = _survival()
        del evidence["provenance"]
        label = _label(source_coverage=[_coverage(SNAP, END)], survival_evidence=evidence)
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertIn("provenance", label["reason"])

    def test_evidence_ending_before_horizon_is_censored(self):
        label = _label(
            source_coverage=[_coverage(SNAP, END)],
            survival_evidence=_survival(end="2021-01-01T12:00:00Z"),
        )
        self.assertEqual(label["status"], LABEL_CENSORED)
        self.assertIsNone(label["value"])

    def test_no_evidence_is_source_blocked(self):
        label = _label(source_coverage=[_coverage(SNAP, END)])
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertIn("evidence", label["reason"])

    def test_wrong_mint_evidence_is_source_blocked(self):
        label = _label(
            source_coverage=[_coverage(SNAP, END)],
            survival_evidence=_survival(mint=OTHER),
        )
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertIsNone(label["value"])

    def test_batch_uses_per_record_evidence(self):
        rows = [
            {"mint": MINT, "snapshot_time": SNAP, "events": [],
             "observation_end_time": END, "source_coverage": [_coverage(SNAP, END)],
             "survival_evidence": _survival()},
            {"mint": OTHER, "snapshot_time": SNAP, "events": [],
             "observation_end_time": END, "source_coverage": [_coverage(SNAP, END)]},
        ]
        labels = generate_batch_labels(
            rows, label_names=["survived_24h"]
        )
        by_mint = {row["mint"]: row for row in labels}
        self.assertEqual(by_mint[MINT]["status"], LABEL_POSITIVE)
        self.assertEqual(by_mint[OTHER]["status"], LABEL_SOURCE_BLOCKED)


class TestMigrationNeedsScopeAndCoverage(unittest.TestCase):
    """D: negative migration requires declared scope fully covered."""

    def _migration(self, **overrides):
        args = dict(
            label_name="migration_observed_24h", mint=MINT, snapshot_time=SNAP,
            events=[], observation_end_time=END,
        )
        args.update(overrides)
        return generate_label(**args)

    def test_confirmed_provenanced_timestamped_edge_is_positive(self):
        label = self._migration(lifecycle_edges=[_edge()])
        self.assertEqual(label["status"], LABEL_POSITIVE)
        self.assertEqual(label["value"], 1.0)
        self.assertEqual(label["provenance"]["migration_edge_to"], OTHER)
        self.assertIn("migration_edge_provenance", label["provenance"])

    def test_inferred_edge_is_not_promoted(self):
        label = self._migration(lifecycle_edges=[_edge(status="INFERRED")])
        self.assertNotEqual(label["status"], LABEL_POSITIVE)
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)

    def test_edge_without_provenance_is_not_promoted(self):
        edge = _edge()
        del edge["provenance"]
        label = self._migration(lifecycle_edges=[edge])
        self.assertNotEqual(label["status"], LABEL_POSITIVE)

    def test_edge_without_timestamp_is_not_promoted(self):
        edge = _edge()
        del edge["created_at"]
        label = self._migration(lifecycle_edges=[edge])
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertIsNone(label["value"])
        self.assertNotIn("migration_edge_time", label["provenance"])

    def test_edge_timestamp_before_snapshot_is_not_promoted(self):
        label = self._migration(
            lifecycle_edges=[_edge(created_at="2020-12-31T23:00:00Z")]
        )
        self.assertNotEqual(label["status"], LABEL_POSITIVE)

    def test_self_edge_is_not_promoted(self):
        label = self._migration(lifecycle_edges=[_edge(to_id=MINT)])
        self.assertNotEqual(label["status"], LABEL_POSITIVE)

    def test_pool_create_event_alone_is_not_migration(self):
        event = _event("POOL_CREATE", event_time="2021-01-01T12:00:00Z")
        label = self._migration(events=[event])
        self.assertNotEqual(label["status"], LABEL_POSITIVE)

    def test_no_scope_blocks_negative(self):
        label = self._migration(source_coverage=[_coverage(SNAP, END)])
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertIsNone(label["value"])
        self.assertIn("scope", label["reason"])

    def test_scope_without_coverage_blocks_negative(self):
        label = self._migration(protocol_scope=["raydium"])
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertFalse(label["provenance"]["protocol_scope_full"])

    def test_partially_covered_scope_blocks_negative(self):
        label = self._migration(
            source_coverage=[
                _coverage(SNAP, END, source_id="a", protocols=["raydium"]),
                _coverage(SNAP, "2021-01-01T12:00:00Z", source_id="a",
                          protocols=["orca"]),
            ],
            protocol_scope=["raydium", "orca"],
        )
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertEqual(label["provenance"]["covered_protocols"], ["raydium"])

    def test_fully_covered_scope_allows_negative(self):
        label = self._migration(
            source_coverage=[_coverage(SNAP, END, protocols=["raydium", "orca"])],
            protocol_scope=["raydium", "orca"],
        )
        self.assertEqual(label["status"], LABEL_NEGATIVE)
        self.assertEqual(label["value"], 0.0)
        self.assertTrue(label["provenance"]["protocol_scope_full"])

    def test_batch_passes_protocol_scope(self):
        rows = [{"mint": MINT, "snapshot_time": SNAP, "events": [],
                 "observation_end_time": END, "protocol_scope": ["raydium"]}]
        labels = generate_batch_labels(rows, label_names=["migration_observed_24h"])
        self.assertEqual(labels[0]["status"], LABEL_SOURCE_BLOCKED)
        self.assertEqual(labels[0]["provenance"]["protocol_scope"], ["raydium"])


class TestRegistryAndVersionConsistency(unittest.TestCase):
    """E: both registries describe the calculator's real guarantees."""

    def test_both_registries_agree_on_tightened_labels(self):
        for name in ("survived_24h", "migration_observed_24h", "inactivity_24h"):
            with self.subTest(name=name):
                active = LABEL_REGISTRY[name]
                stale = stale_registry.LABEL_REGISTRY[name]
                for field in ("description", "horizon", "required_features",
                              "implementation_status", "required_coverage",
                              "calculator_version"):
                    self.assertEqual(getattr(active, field), getattr(stale, field))
                self.assertEqual(active.calculator_version, LABEL_CALCULATOR_VERSION)

    def test_survival_and_migration_are_not_marked_plainly_implemented(self):
        for name in ("survived_24h", "migration_observed_24h"):
            self.assertEqual(LABEL_REGISTRY[name].implementation_status, "SOURCE_BLOCKED")

    def test_token_age_registry_matches_canonical_event_fields(self):
        definition = stale_registry.FEATURE_REGISTRY["token_age"]
        event_fields = set(CanonicalEvent.__dataclass_fields__)
        self.assertTrue(set(definition.required_fields).issubset(event_fields))
        self.assertIn("normalization_status", definition.required_fields)
        self.assertNotIn("provenance", definition.required_fields)

    def test_calculator_versions_are_4_2_1(self):
        self.assertEqual(FEATURE_CALCULATOR_VERSION, "4.2.1")
        self.assertEqual(LABEL_CALCULATOR_VERSION, "4.2.1")


if __name__ == "__main__":
    unittest.main()
