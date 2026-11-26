import json, tempfile, unittest
from pathlib import Path

from ml.ml_base.historical.discovery import (
    DiscoveryEngine, TokenRegistry, ProtocolRegistry, PoolRegistry, EdgeRegistry,
    validate_mint, build_coverage, coverage_summary, CONFIRMED, UNKNOWN, MISSING, PARTIAL, INFERRED,
)


class TestTokenDiscovery(unittest.TestCase):
    def test_same_mint_different_names_one_token(self):
        reg = TokenRegistry()
        reg.add_or_update({"mint": "M" * 40, "token_name": "A", "token_symbol": "X"} if False else None) if False else None
        # use DiscoveryEngine
        eng = DiscoveryEngine()
        eng.ingest_token_candidate({"mint": "M" * 40, "token_name": "Foo", "token_symbol": "FOO", "discovery_status": CONFIRMED, "source_refs": ["s1"]})
        eng.ingest_token_candidate({"mint": "M" * 40, "token_name": "Bar", "token_symbol": "BAR", "discovery_status": UNKNOWN, "source_refs": ["s2"]})
        self.assertEqual(eng.tokens.count(), 1)
        t = eng.tokens.get("M" * 40)
        self.assertIn("s1", t.source_refs)
        self.assertIn("s2", t.source_refs)

    def test_same_symbol_different_mints_two_tokens(self):
        eng = DiscoveryEngine()
        eng.ingest_token_candidate({"mint": "A" * 40, "token_symbol": "X", "discovery_status": CONFIRMED})
        eng.ingest_token_candidate({"mint": "B" * 40, "token_symbol": "X", "discovery_status": CONFIRMED})
        self.assertEqual(eng.tokens.count(), 2)

    def test_invalid_mint_rejected(self):
        eng = DiscoveryEngine()
        r = eng.ingest_token_candidate({"mint": "bad", "token_symbol": "X"})
        self.assertIsNone(r)
        self.assertEqual(len(eng.rejected), 1)

    def test_missing_mint_rejected(self):
        eng = DiscoveryEngine()
        r = eng.ingest_token_candidate({"token_symbol": "X"})
        self.assertIsNone(r)

    def test_unknown_protocol_no_crash(self):
        eng = DiscoveryEngine()
        pid = eng.classify_protocol("UNKNOWN_PROGRAM")
        self.assertIsNone(pid)
        self.assertIn("UNKNOWN_PROGRAM", eng.unrecognized)

    def test_protocol_verified_vs_unverified(self):
        eng = DiscoveryEngine()
        eng.ingest_protocol({"protocol_id": "pumpfun", "protocol_type": "launchpad", "program_id": "PROG1", "verification_status": CONFIRMED})
        eng.ingest_protocol({"protocol_id": "unknown_proto", "protocol_type": "launchpad", "program_id": "PROG2", "verification_status": UNKNOWN})
        self.assertEqual(eng.protocols.get("pumpfun").verification_status, CONFIRMED)
        self.assertEqual(eng.protocols.get("unknown_proto").verification_status, UNKNOWN)

    def test_pool_created_only_with_evidence(self):
        eng = DiscoveryEngine()
        r = eng.ingest_pool({"pool_address": "POOL1", "verification_status": CONFIRMED, "source_refs": ["ev"]})
        self.assertIsNotNone(r)
        self.assertEqual(r.verification_status, CONFIRMED)

    def test_edge_confirmed_vs_inferred(self):
        eng = DiscoveryEngine()
        e1 = eng.add_edge("token->pool", "T1", "P1", status=CONFIRMED, evidence=["sig1"])
        e2 = eng.add_edge("token->pool", "T1", "P1", status=INFERRED, evidence=["sig2"])
        self.assertEqual(e1.status, CONFIRMED)
        self.assertIn("sig2", e1.evidence)
        # inferred alone stays
        e3 = eng.add_edge("token->pool", "T2", "P2", status=INFERRED, evidence=["x"])
        self.assertEqual(e3.status, INFERRED)

    def test_no_false_migration_by_name(self):
        # Edge requires explicit add; no auto-inference from symbol
        eng = DiscoveryEngine()
        eng.ingest_token_candidate({"mint": "A" * 40, "token_symbol": "SAME", "discovery_status": CONFIRMED})
        eng.ingest_token_candidate({"mint": "B" * 40, "token_symbol": "SAME", "discovery_status": CONFIRMED})
        self.assertEqual(len(eng.edges.all()), 0)

    def test_idempotent_rerun(self):
        eng = DiscoveryEngine()
        eng.ingest_token_candidate({"mint": "M" * 40, "discovery_status": CONFIRMED, "source_refs": ["s1"]})
        eng.ingest_token_candidate({"mint": "M" * 40, "discovery_status": CONFIRMED, "source_refs": ["s1"]})
        self.assertEqual(eng.tokens.count(), 1)

    def test_provenance_preserved(self):
        eng = DiscoveryEngine()
        eng.ingest_token_candidate({"mint": "M" * 40, "discovery_status": CONFIRMED, "source_refs": ["src1"], "first_seen_source": "solarchive"})
        t = eng.tokens.get("M" * 40)
        self.assertEqual(t.first_seen_source, "solarchive")
        self.assertIn("src1", t.source_refs)

    def test_rules_version(self):
        eng = DiscoveryEngine()
        eng.ingest_token_candidate({"mint": "M" * 40, "discovery_status": CONFIRMED})
        t = eng.tokens.get("M" * 40)
        self.assertEqual(t.rules_version, 1)

    def test_empty_dataset(self):
        eng = DiscoveryEngine()
        self.assertEqual(eng.tokens.count(), 0)
        exp = eng.export()
        self.assertEqual(exp["tokens"], [])

    def test_coverage_matrix(self):
        records = [
            {"source": "solarchive", "protocol": "unknown", "year": 2021, "month": 1, "data_type": "tx", "status": CONFIRMED},
            {"source": "solarchive", "protocol": "unknown", "year": 2021, "month": 1, "data_type": "tx", "status": CONFIRMED},
            {"source": "pumpdata", "protocol": "pumpfun", "year": 2024, "month": 3, "data_type": "trade", "status": PARTIAL},
        ]
        matrix = build_coverage(records)
        self.assertIn("solarchive", matrix)
        summary = coverage_summary(matrix)
        self.assertEqual(summary["total_records"], 3)
        self.assertIn(CONFIRMED, summary["by_status"])

    def test_deterministic(self):
        def run():
            eng = DiscoveryEngine()
            eng.ingest_token_candidate({"mint": "M" * 40, "discovery_status": CONFIRMED, "source_refs": ["s1"]})
            return eng.export()
        self.assertEqual(run(), run())

    def test_invalid_record_no_crash(self):
        eng = DiscoveryEngine()
        eng.ingest_token_candidate({"foo": "bar"})
        eng.ingest_pool({})
        eng.ingest_protocol({})
        self.assertEqual(eng.tokens.count(), 0)


if __name__ == "__main__":
    unittest.main()
