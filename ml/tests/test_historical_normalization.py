import json, tempfile, unittest
from pathlib import Path

from ml.ml_base.historical.normalization import (
    normalize_record, normalize_batch, reconstruct_lifecycle, quality_report,
    STATUS_NORMALIZED, STATUS_REJECTED, STATUS_UNSUPPORTED_FORMAT, STATUS_PARTIAL,
)


class TestNormalization(unittest.TestCase):
    def test_basic_normalize(self):
        raw = {"mint": "M" * 40, "signature": "sig1", "slot": 123, "event_type": "SWAP",
               "event_time": "2021-01-01T00:00:00Z", "amount": 100, "decimals": 6}
        ev, status, errs = normalize_record(raw, source_id="solarchive")
        self.assertEqual(status, STATUS_NORMALIZED)
        self.assertEqual(ev.mint, "M" * 40)
        self.assertEqual(ev.slot, 123)
        self.assertAlmostEqual(ev.amount_adjusted, 100 / 1e6, places=6)
        self.assertEqual(ev.event_time_quality, "parsed")

    def test_event_time_not_replaced_by_ingest(self):
        raw = {"mint": "M" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP"}
        ev, status, errs = normalize_record(raw)
        self.assertIsNone(ev.event_time)
        self.assertNotEqual(ev.ingested_at, ev.event_time)

    def test_unsupported_format_index(self):
        raw = {"files": [{"file": "a.parquet"}]}
        ev, status, errs = normalize_record(raw)
        self.assertIsNone(ev)
        self.assertEqual(status, STATUS_UNSUPPORTED_FORMAT)

    def test_unsupported_format_field(self):
        raw = {"format": "parquet_v99", "mint": "M" * 40}
        ev, status, errs = normalize_record(raw)
        self.assertEqual(status, STATUS_UNSUPPORTED_FORMAT)

    def test_missing_mint(self):
        raw = {"signature": "sig1", "slot": 1, "event_type": "SWAP"}
        ev, status, errs = normalize_record(raw)
        self.assertIsNone(ev.mint)
        # status may be partial/normalized (mint optional)
        self.assertIn(status, (STATUS_NORMALIZED, STATUS_PARTIAL))

    def test_invalid_mint_rejected(self):
        raw = {"mint": "bad", "signature": "sig1", "slot": 1, "event_type": "SWAP"}
        ev, status, errs = normalize_record(raw)
        self.assertEqual(status, STATUS_REJECTED)
        self.assertIsNone(ev)

    def test_amount_decimals(self):
        raw = {"mint": "M" * 40, "amount": 5000, "decimals": 2, "event_type": "TOKEN_TRANSFER"}
        ev, status, errs = normalize_record(raw)
        self.assertAlmostEqual(ev.amount_adjusted, 50.0, places=6)

    def test_no_usd_without_source(self):
        raw = {"mint": "M" * 40, "amount": 100, "decimals": 6, "event_type": "SWAP"}
        ev, status, errs = normalize_record(raw)
        self.assertIsNone(ev.usd_price)

    def test_batch_dedup(self):
        raws = [
            {"mint": "M" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP"},
            {"mint": "M" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP"},
        ]
        events, report = normalize_batch(raws)
        self.assertEqual(len(events), 1)
        self.assertEqual(report["duplicates"], 1)

    def test_batch_conflict(self):
        raws = [
            {"mint": "A" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP"},
            {"mint": "B" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP"},
        ]
        events, report = normalize_batch(raws)
        self.assertEqual(report["conflicts"], 1)

    def test_batch_rejected(self):
        raws = [
            {"mint": "bad", "signature": "sig1", "slot": 1, "event_type": "SWAP"},
            {"mint": "M" * 40, "signature": "sig2", "slot": 2, "event_type": "SWAP"},
        ]
        events, report = normalize_batch(raws)
        self.assertEqual(len(events), 1)
        self.assertEqual(report["rejected"], 1)

    def test_deterministic_event_id(self):
        raw = {"mint": "M" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP", "event_time": "2021-01-01T00:00:00Z"}
        e1, _, _ = normalize_record(raw)
        e2, _, _ = normalize_record(raw)
        self.assertEqual(e1.event_id, e2.event_id)

    def test_idempotent_batch(self):
        raws = [{"mint": "M" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP"}]
        e1, r1 = normalize_batch(raws)
        e2, r2 = normalize_batch(raws)
        self.assertEqual([e.to_dict() for e in e1], [e.to_dict() for e in e2])

    def test_reconstruct_lifecycle(self):
        raws = [
            {"mint": "M" * 40, "signature": "sig1", "slot": 1, "event_type": "POOL_CREATE", "pool_address": "POOL1", "event_time": "2021-01-01T00:00:00Z"},
        ]
        events, _ = normalize_batch(raws)
        result = reconstruct_lifecycle(events)
        self.assertIn("M" * 40, result["timelines"])
        self.assertEqual(len(result["edges"]), 1)
        self.assertEqual(result["edges"][0]["status"], "CONFIRMED")

    def test_quality_report(self):
        raws = [{"mint": "M" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP", "source_id": "solarchive"}]
        events, report = normalize_batch(raws, source_id="solarchive")
        qr = quality_report(events, report.get("rejected_details"))
        self.assertEqual(qr["total_events"], 1)
        self.assertEqual(qr["by_source"].get("solarchive"), 1)

    def test_multi_instruction(self):
        raw = {"mint": "M" * 40, "signature": "sig1", "slot": 1, "instruction_index": 2,
               "inner_instruction_index": 1, "event_type": "SWAP"}
        ev, status, errs = normalize_record(raw)
        self.assertEqual(ev.instruction_index, 2)
        self.assertEqual(ev.inner_instruction_index, 1)

    def test_unknown_event_time_not_import_time(self):
        raw = {"mint": "M" * 40, "signature": "sig1", "slot": 1, "event_type": "SWAP"}
        ev, status, errs = normalize_record(raw)
        self.assertIsNone(ev.event_time)
        self.assertIsNotNone(ev.ingested_at)


if __name__ == "__main__":
    unittest.main()
