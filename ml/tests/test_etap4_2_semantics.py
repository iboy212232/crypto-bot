"""STAGE 4.2 semantic regression tests (offline, deterministic)."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ml.ml_base.historical.cli import main
from ml.ml_base.historical.contracts import SourceCoverageInterval
from ml.ml_base.historical.features import (
    compute_feature_snapshot,
    compute_batch_feature_snapshots,
)
from ml.ml_base.historical.labels import (
    generate_label,
    LABEL_CENSORED,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    LABEL_SOURCE_BLOCKED,
    LABEL_UNKNOWN,
)
from ml.ml_base.historical.normalization import CanonicalEvent

MINT = "M" * 40
OTHER = "N" * 40


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _event(event_type="SWAP", event_time="2021-01-01T00:00:00Z", observed_at=None,
           usd_price=None, mint=MINT, pool_address=None, status="NORMALIZED"):
    return CanonicalEvent(
        event_id=f"e:{event_type}:{event_time}:{observed_at}:{usd_price}",
        event_type=event_type,
        mint=mint,
        signature="sig",
        slot=1,
        instruction_index=None,
        inner_instruction_index=None,
        program_id=None,
        pool_address=pool_address,
        event_time=event_time,
        observed_at=observed_at,
        ingested_at="2021-01-05T00:00:00Z",
        source_id="solarchive",
        source_ref="src",
        raw_record_ref=None,
        normalization_status=status,
        validation_errors=[],
        warnings=[],
        amount_raw="1",
        amount_adjusted=1.0,
        quote_amount=None,
        decimals=6,
        side="BUY",
        usd_price=usd_price,
        usd_price_source="test",
    )


def _coverage(start, end, status="CONFIRMED", source_id="solarchive"):
    return SourceCoverageInterval(
        source_id=source_id,
        start_time=start,
        end_time=end,
        status=status,
        import_id="imp-1",
        partition_id="part-1",
        provenance={"kind": "unit-test"},
    )


class TestTokenAgeAndObservedAt(unittest.TestCase):

    def test_confirmed_mint_produces_valid_age(self):
        snap = "2021-01-01T02:00:00Z"
        out = compute_feature_snapshot(
            MINT,
            [_event("TOKEN_MINT", "2021-01-01T00:00:00Z", observed_at="2021-01-01T00:00:01Z")],
            snap,
            feature_names=["token_age", "time_since_first_observed"],
        )
        age = out["features"]["token_age"]
        self.assertEqual(age["quality"], "VALID")
        self.assertEqual(age["value"], 7200)
        self.assertEqual(out["features"]["time_since_first_observed"]["quality"], "VALID")

    def test_swap_only_does_not_fabricate_token_age(self):
        snap = "2021-01-01T02:00:00Z"
        out = compute_feature_snapshot(
            MINT,
            [_event("SWAP", "2021-01-01T00:00:00Z", observed_at="2021-01-01T00:00:01Z")],
            snap,
            feature_names=["token_age", "time_since_first_observed"],
        )
        self.assertIsNone(out["features"]["token_age"]["value"])
        self.assertEqual(out["features"]["token_age"]["quality"], "UNKNOWN")
        self.assertEqual(out["features"]["time_since_first_observed"]["quality"], "VALID")

    def test_first_archive_event_is_not_creation(self):
        snap = "2021-01-01T02:00:00Z"
        out = compute_feature_snapshot(
            MINT,
            [_event("SWAP", "2020-01-01T00:00:00Z", observed_at="2020-01-01T00:00:01Z")],
            snap,
            feature_names=["token_age"],
        )
        self.assertEqual(out["features"]["token_age"]["quality"], "UNKNOWN")

    def test_conflicting_mint_timestamps_are_unknown(self):
        snap = "2021-01-01T02:00:00Z"
        events = [
            _event("TOKEN_MINT", "2021-01-01T00:00:00Z"),
            _event("TOKEN_MINT", "2021-01-01T01:00:00Z"),
        ]
        out = compute_feature_snapshot(
            MINT, events, snap, feature_names=["token_age"]
        )
        self.assertIsNone(out["features"]["token_age"]["value"])
        self.assertEqual(out["features"]["token_age"]["quality"], "UNKNOWN")

    def test_mint_after_snapshot_cannot_affect_snapshot(self):
        snap = "2021-01-01T00:00:00Z"
        out = compute_feature_snapshot(
            MINT,
            [_event("TOKEN_MINT", "2021-01-02T00:00:00Z")],
            snap,
            feature_names=["token_age"],
        )
        self.assertEqual(out["features"]["token_age"]["quality"], "INSUFFICIENT_DATA")

    def test_observed_at_after_snapshot_does_not_leak(self):
        snap = "2021-01-01T01:00:00Z"
        out = compute_feature_snapshot(
            MINT,
            [
                _event("SWAP", "2021-01-01T00:30:00Z",
                       observed_at="2021-01-01T02:00:00Z"),
                _event("SWAP", "2021-01-01T00:10:00Z",
                       observed_at="2021-01-01T00:11:00Z"),
            ],
            snap,
            feature_names=["event_count_1h"],
        )
        self.assertEqual(out["features"]["event_count_1h"]["value"], 1)


class TestCoverageSemantics(unittest.TestCase):

    def test_no_coverage_metadata_is_unknown_even_with_events(self):
        snap = "2021-01-01T01:00:00Z"
        events = [_event(event_time="2021-01-01T00:%02d:00Z" % m) for m in range(60)]
        out = compute_feature_snapshot(
            MINT, events, snap,
            feature_names=["completeness_1h", "missing_intervals_1h"],
        )
        self.assertEqual(out["features"]["completeness_1h"]["quality"], "UNKNOWN")
        self.assertEqual(out["features"]["missing_intervals_1h"]["quality"], "UNKNOWN")

    def test_full_coverage_without_activity_is_complete(self):
        snap = "2021-01-01T01:00:00Z"
        cov = _coverage("2021-01-01T00:00:00Z", "2021-01-01T01:00:00Z")
        out = compute_feature_snapshot(
            MINT, [], snap,
            feature_names=["completeness_1h", "missing_intervals_1h", "event_count_1h"],
            source_coverage=[cov],
        )
        self.assertEqual(out["features"]["completeness_1h"]["value"], 100.0)
        self.assertEqual(out["features"]["completeness_1h"]["quality"], "VALID")
        self.assertEqual(out["features"]["missing_intervals_1h"]["value"], 0)
        self.assertEqual(out["features"]["event_count_1h"]["value"], 0)

    def test_partial_coverage_uses_metadata_not_event_activity(self):
        snap = "2021-01-01T01:00:00Z"
        cov = _coverage("2021-01-01T00:15:00Z", "2021-01-01T01:00:00Z")
        events = [_event(event_time="2021-01-01T00:30:00Z") for _ in range(500)]
        out = compute_feature_snapshot(
            MINT, events, snap,
            feature_names=["completeness_1h", "missing_intervals_1h"],
            source_coverage=[cov],
        )
        self.assertEqual(out["features"]["completeness_1h"]["value"], 75.0)
        self.assertEqual(out["features"]["completeness_1h"]["quality"], "PARTIAL")
        self.assertEqual(out["features"]["missing_intervals_1h"]["value"], 15)

    def test_explicit_gap_is_reported(self):
        snap = "2021-01-01T01:00:00Z"
        covs = [
            _coverage("2021-01-01T00:00:00Z", "2021-01-01T00:20:00Z"),
            _coverage("2021-01-01T00:40:00Z", "2021-01-01T01:00:00Z"),
            _coverage("2021-01-01T00:20:00Z", "2021-01-01T00:40:00Z", status="GAP"),
        ]
        out = compute_feature_snapshot(
            MINT, [], snap,
            feature_names=["completeness_1h", "missing_intervals_1h"],
            source_coverage=covs,
        )
        self.assertEqual(out["features"]["completeness_1h"]["value"], 66.67)
        self.assertEqual(out["features"]["missing_intervals_1h"]["value"], 20)

    def test_two_sources_require_aggregation_rule(self):
        snap = "2021-01-01T01:00:00Z"
        covs = [
            _coverage("2021-01-01T00:00:00Z", "2021-01-01T01:00:00Z", source_id="a"),
            _coverage("2021-01-01T00:30:00Z", "2021-01-01T01:00:00Z", source_id="b"),
        ]
        out = compute_feature_snapshot(
            MINT, [], snap, feature_names=["completeness_1h"], source_coverage=covs
        )
        self.assertEqual(out["features"]["completeness_1h"]["quality"], "UNKNOWN")
        out2 = compute_feature_snapshot(
            MINT, [], snap, feature_names=["completeness_1h"],
            source_coverage=covs, aggregation_rule="intersection",
        )
        self.assertEqual(out2["features"]["completeness_1h"]["value"], 50.0)


class TestActivePoolsSemantics(unittest.TestCase):

    def test_pool_create_count_alone_is_not_active_proof(self):
        snap = "2021-01-01T01:00:00Z"
        events = [
            _event("POOL_CREATE", event_time="2021-01-01T00:00:00Z",
                   observed_at="2021-01-01T00:00:01Z", pool_address="P1"),
            _event("POOL_CREATE", event_time="2021-01-01T00:30:00Z",
                   observed_at="2021-01-01T00:30:01Z", pool_address="P2"),
        ]
        out = compute_feature_snapshot(
            MINT, events, snap, feature_names=["active_pools_count"]
        )
        self.assertIsNone(out["features"]["active_pools_count"]["value"])
        self.assertEqual(out["features"]["active_pools_count"]["quality"], "UNKNOWN")

    def test_confirmed_active_edge_proves_pool(self):
        snap = "2021-01-01T01:00:00Z"
        events = [
            _event("SWAP", event_time="2021-01-01T00:30:00Z",
                   observed_at="2021-01-01T00:30:01Z", pool_address="P1"),
        ]
        edge = {
            "status": "CONFIRMED", "edge_type": "pool_active",
            "pool_address": "P1", "created_at": "2021-01-01T00:30:00Z",
        }
        out = compute_feature_snapshot(
            MINT, events, snap, feature_names=["active_pools_count"],
            lifecycle_edges=[edge],
        )
        self.assertEqual(out["features"]["active_pools_count"]["value"], 1)
        self.assertEqual(out["features"]["active_pools_count"]["quality"], "VALID")


class TestLabelSemantics(unittest.TestCase):

    SNAP = "2021-01-01T00:00:00Z"
    END = "2021-01-02T00:00:00Z"

    def _cov(self, start=None, end=None, protocols=None):
        interval = _coverage(start or self.SNAP, end or self.END)
        if protocols is not None:
            interval.protocols = list(protocols)
        return [interval]

    @staticmethod
    def _survival_evidence(end=None):
        return {
            "status": "CONFIRMED",
            "kind": "continuous_tradability",
            "start_time": "2021-01-01T00:00:00Z",
            "end_time": end or "2021-01-02T00:00:00Z",
            "provenance": {"source_id": "solarchive", "kind": "unit-test"},
        }

    def test_survival_without_evidence_is_source_blocked(self):
        label = generate_label(
            "survived_24h", MINT, self.SNAP, [], observation_end_time=self.END,
            source_coverage=self._cov(),
        )
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)
        self.assertIsNone(label["value"])

    def test_survival_with_evidence_is_positive(self):
        label = generate_label(
            "survived_24h", MINT, self.SNAP, [], observation_end_time=self.END,
            source_coverage=self._cov(), survival_evidence=self._survival_evidence(),
        )
        self.assertEqual(label["status"], LABEL_POSITIVE)
        self.assertEqual(label["value"], 1.0)
        self.assertIn("survival_evidence_provenance", label["provenance"])

    def test_survival_censored(self):
        label = generate_label(
            "survived_24h", MINT, self.SNAP, [],
            observation_end_time="2021-01-01T06:00:00Z",
            source_coverage=self._cov(), survival_evidence=self._survival_evidence(),
        )
        self.assertEqual(label["status"], LABEL_CENSORED)

    def test_inactivity_unknown_coverage(self):
        label = generate_label(
            "inactivity_24h", MINT, self.SNAP, [], observation_end_time=self.END,
        )
        self.assertEqual(label["status"], LABEL_SOURCE_BLOCKED)

    def test_inactivity_full_coverage_no_events(self):
        label = generate_label(
            "inactivity_24h", MINT, self.SNAP, [], observation_end_time=self.END,
            source_coverage=self._cov(),
        )
        self.assertEqual(label["status"], LABEL_POSITIVE)

    def test_pool_create_alone_is_not_migration(self):
        ev = _event("POOL_CREATE", event_time="2021-01-01T12:00:00Z",
                    observed_at="2021-01-01T12:00:01Z")
        label = generate_label(
            "migration_observed_24h", MINT, self.SNAP, [ev],
            observation_end_time=self.END,
            source_coverage=self._cov(protocols=["raydium"]),
            protocol_scope=["raydium"],
        )
        self.assertNotEqual(label["status"], LABEL_POSITIVE)
        self.assertEqual(label["status"], LABEL_NEGATIVE)

    def test_confirmed_lifecycle_edge_is_migration(self):
        edge = {
            "status": "CONFIRMED",
            "from_id": MINT,
            "to_id": OTHER,
            "edge_type": "migration",
            "created_at": "2021-01-01T12:00:00Z",
            "provenance": {"kind": "unit-test"},
        }
        label = generate_label(
            "migration_observed_24h", MINT, self.SNAP, [],
            observation_end_time=self.END, source_coverage=self._cov(),
            lifecycle_edges=[edge],
        )
        self.assertEqual(label["status"], LABEL_POSITIVE)

    def test_inferred_edge_is_not_promoted(self):
        edge = {
            "status": "INFERRED", "from_id": MINT, "to_id": OTHER,
            "edge_type": "migration", "created_at": "2021-01-01T12:00:00Z",
        }
        label = generate_label(
            "migration_observed_24h", MINT, self.SNAP, [],
            observation_end_time=self.END,
            source_coverage=self._cov(protocols=["raydium"]),
            lifecycle_edges=[edge], protocol_scope=["raydium"],
        )
        self.assertEqual(label["status"], LABEL_NEGATIVE)
        self.assertNotIn("migration_edge_provenance", label["provenance"])

    def test_drawdown_uses_chronology_min_before_peak(self):
        base = _event(event_time=self.SNAP, observed_at=self.SNAP, usd_price=100.0)
        future = [
            _event(event_time="2021-01-01T06:00:00Z",
                   observed_at="2021-01-01T06:00:01Z", usd_price=50.0),
            _event(event_time="2021-01-01T12:00:00Z",
                   observed_at="2021-01-01T12:00:01Z", usd_price=200.0),
        ]
        label = generate_label(
            "drawdown_24h", MINT, self.SNAP, [base] + future,
            observation_end_time=self.END, source_coverage=self._cov(),
        )
        self.assertEqual(label["status"], "OBSERVED")
        self.assertLess(label["value"], 100.0)

    def test_drawdown_peak_before_min_is_positive(self):
        base = _event(event_time=self.SNAP, observed_at=self.SNAP, usd_price=100.0)
        future = [
            _event(event_time="2021-01-01T06:00:00Z",
                   observed_at="2021-01-01T06:00:01Z", usd_price=200.0),
            _event(event_time="2021-01-01T12:00:00Z",
                   observed_at="2021-01-01T12:00:01Z", usd_price=100.0),
        ]
        label = generate_label(
            "drawdown_24h", MINT, self.SNAP, [base] + future,
            observation_end_time=self.END, source_coverage=self._cov(),
        )
        self.assertEqual(label["value"], 50.0)

    def test_target_and_stop_same_bucket_is_unknown(self):
        ts = "2021-01-01T06:00:00Z"
        base = _event(event_time=self.SNAP, observed_at=self.SNAP, usd_price=100.0)
        future = [
            _event(event_time=ts, observed_at=ts, usd_price=150.0),
            _event(event_time=ts, observed_at=ts, usd_price=50.0),
        ]
        label = generate_label(
            "hit_+50pct_24h", MINT, self.SNAP, [base] + future,
            observation_end_time=self.END, source_coverage=self._cov(),
        )
        self.assertEqual(label["status"], LABEL_UNKNOWN)

    def test_max_return_censored_when_horizon_incomplete(self):
        base = _event(event_time=self.SNAP, observed_at=self.SNAP, usd_price=100.0)
        future = _event(event_time="2021-01-01T06:00:00Z",
                        observed_at="2021-01-01T06:00:01Z", usd_price=150.0)
        label = generate_label(
            "max_return_24h", MINT, self.SNAP, [base, future],
            observation_end_time="2021-01-01T12:00:00Z",
            source_coverage=self._cov(),
        )
        self.assertEqual(label["status"], LABEL_CENSORED)

    def test_required_feature_missing_blocks_label(self):
        base = _event(event_time=self.SNAP, observed_at=self.SNAP, usd_price=100.0)
        future = _event(event_time="2021-01-01T06:00:00Z",
                        observed_at="2021-01-01T06:00:01Z", usd_price=150.0)
        label = generate_label(
            "hit_+50pct_24h", MINT, self.SNAP, [base, future],
            observation_end_time=self.END, source_coverage=self._cov(),
            feature_snapshot={"features": {}},
        )
        self.assertEqual(label["status"], "INSUFFICIENT_DATA")

    def test_deterministic_label_id_and_provenance(self):
        kwargs = dict(
            label_name="hit_+50pct_24h", mint=MINT, snapshot_time=self.SNAP,
            events=[_event(event_time=self.SNAP, observed_at=self.SNAP, usd_price=100.0)],
            observation_end_time=self.END, source_coverage=self._cov(),
        )
        a = generate_label(**kwargs)
        b = generate_label(**kwargs)
        self.assertEqual(a["label_id"], b["label_id"])
        for key in ("label_id", "mint", "snapshot_time", "horizon", "status", "value"):
            self.assertIn(key, a["provenance"])


class TestCLIRangeLimitsResume(unittest.TestCase):

    def _write_input(self, path, snapshots):
        path.write_text(json.dumps(snapshots), encoding="utf-8")

    def test_date_range_filters_snapshots(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            inp = root / "in.json"
            out = root / "out.jsonl"
            self._write_input(inp, [
                {"mint": MINT, "snapshot_time": "2021-01-01T00:00:00Z", "events": []},
                {"mint": OTHER, "snapshot_time": "2021-02-01T00:00:00Z", "events": []},
            ])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "features", "--build", "--input", str(inp), "--output", str(out),
                    "--from", "2021-01-01T00:00:00Z", "--to", "2021-01-01T23:59:59Z",
                ])
            self.assertEqual(rc, 0)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["mint"], MINT)

    def test_max_records_respected(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            inp = root / "in.json"
            out = root / "out.jsonl"
            events = [
                {"mint": MINT, "signature": f"s{i}", "slot": i,
                 "event_type": "SWAP", "event_time": "2021-01-01T00:00:00Z",
                 "usd_price": 1.0, "side": "BUY"}
                for i in range(10)
            ]
            self._write_input(inp, [{"mint": MINT, "snapshot_time": "2021-01-01T01:00:00Z",
                                     "events": events}])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "features", "--build", "--input", str(inp), "--output", str(out),
                    "--from", "2021-01-01T00:00:00Z", "--to", "2021-01-01T23:59:59Z",
                    "--max-records", "3",
                ])
            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["input_records"], 1)
            self.assertEqual(len(out.read_text(encoding="utf-8").splitlines()), 1)

    def test_dry_run_creates_no_files(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            inp = root / "in.json"
            out = root / "out.jsonl"
            self._write_input(inp, [
                {"mint": MINT, "snapshot_time": "2021-01-01T00:00:00Z", "events": []}
            ])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "features", "--build", "--input", str(inp), "--output", str(out),
                    "--from", "2021-01-01T00:00:00Z", "--to", "2021-01-01T23:59:59Z",
                    "--dry-run",
                ])
            self.assertEqual(rc, 0)
            self.assertFalse(out.exists())
            self.assertFalse((root / "feature_checkpoint.json").exists())
            self.assertFalse((root / "manifests").exists())

    def test_invalid_date_range_is_clear_error(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            inp = root / "in.json"
            self._write_input(inp, [])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "features", "--build", "--input", str(inp),
                    "--output", str(root / "out.jsonl"),
                    "--from", "2021-01-02T00:00:00Z", "--to", "2021-01-01T00:00:00Z",
                ])
            self.assertEqual(rc, 1)
            self.assertIn("--from must be <= --to", buf.getvalue())

    def test_resume_valid_checkpoint_and_invalid_input(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            inp = root / "in.json"
            out = root / "out.jsonl"
            self._write_input(inp, [
                {"mint": MINT, "snapshot_time": "2021-01-01T00:00:00Z", "events": []}
            ])
            args = [
                "features", "--build", "--input", str(inp), "--output", str(out),
                "--from", "2021-01-01T00:00:00Z", "--to", "2021-01-01T23:59:59Z",
            ]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
                self.assertEqual(main(args + ["--resume"]), 0)
            # Change input => checkpoint must be invalidated.
            self._write_input(inp, [
                {"mint": MINT, "snapshot_time": "2021-01-01T00:00:00Z", "events": []},
                {"mint": OTHER, "snapshot_time": "2021-01-01T00:00:00Z", "events": []},
            ])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(args + ["--resume"])
            self.assertEqual(rc, 1)
            self.assertIn("checksum mismatch", buf.getvalue())

    def test_feature_and_label_checkpoints_are_separate(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            inp = root / "in.json"
            self._write_input(inp, [])
            base = [
                "features", "--build", "--input", str(inp),
                "--from", "2021-01-01T00:00:00Z", "--to", "2021-01-01T23:59:59Z",
            ]
            with redirect_stdout(io.StringIO()):
                main(base + ["--output", str(root / "f.jsonl"), "--dry-run"])
                main([
                    "labels", "--build", "--input", str(inp),
                    "--output", str(root / "l.jsonl"),
                    "--from", "2021-01-01T00:00:00Z", "--to", "2021-01-01T23:59:59Z",
                    "--dry-run",
                ])
            self.assertFalse((root / "feature_checkpoint.json").exists())
            self.assertFalse((root / "label_checkpoint.json").exists())

    def test_future_events_only_used_by_labels(self):
        snap = "2021-01-01T00:00:00Z"
        future = "2021-01-01T06:00:00Z"
        events = [
            _event(event_time=snap, observed_at=snap, usd_price=100.0),
            _event(event_time=future, observed_at=future, usd_price=150.0),
        ]
        feats = compute_feature_snapshot(
            MINT, events, snap, feature_names=["max_price_1h"]
        )
        self.assertLess(feats["features"]["max_price_1h"]["value"] or 0, 150.0)
        label = generate_label(
            "hit_+50pct_24h", MINT, snap, events,
            observation_end_time="2021-01-02T00:00:00Z",
            source_coverage=self._cov_dummy(),
        )
        self.assertEqual(label["status"], LABEL_POSITIVE)

    @staticmethod
    def _cov_dummy():
        return [_coverage("2021-01-01T00:00:00Z", "2021-01-02T00:00:00Z")]


if __name__ == "__main__":
    unittest.main()
