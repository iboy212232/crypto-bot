"""Stage 1 Copy Trading correctness tests — deterministic and fully offline.

Covers baseline safety, provider failure, finality, partial sells, stable event
identity, replay deduplication and atomic event/snapshot/checkpoint persistence.
No provider, RPC, signing or swap is contacted.
"""

import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from ml.ml_base import copy_trading as ct
from ml.ml_base.wallet import (
    DATA_QUALITY_DEGRADED, DATA_QUALITY_OK, DATA_QUALITY_UNAVAILABLE,
    FINALITY_CONFIRMED, FINALITY_UNKNOWN,
    RPCWalletSource, WalletIntel, _RpcCaller,
    record_wallet_snapshot, latest_wallet_snapshot,
)

ADDRESS = "Es9vQFrZaZdMHwFcWcr7Pw3F1B3G9w5gL8wL4hP2jK"
MINT_A = "mint-A"
MINT_B = "mint-B"


def intel(holdings=None, tx_count=0, timestamp=None, quality=DATA_QUALITY_OK,
          finality=FINALITY_CONFIRMED, signature="sig-1", slot=123,
          digest="digest-1", address=ADDRESS, confidence="medium"):
    return {
        "address": address,
        "holdings": holdings or [],
        "tx_count_24h": tx_count,
        "balance_native": 1.0,
        "balance_usd": 100.0,
        "provider": "test",
        "confidence": confidence,
        "timestamp": timestamp if timestamp is not None else time.time(),
        "data_quality": quality,
        "finality_status": finality,
        "latest_signature": signature,
        "latest_slot": slot,
        "snapshot_digest": digest,
        "labels": [],
    }


class Stage1DetectionTests(unittest.TestCase):
    def test_first_observation_never_emits_buy(self):
        self.assertEqual(ct.detect_copy_signals(intel([{"mint": MINT_A,
                                                        "ui_amount": "10"}])), [])

    def test_partial_sell_is_reduce_with_delta(self):
        now = time.time()
        prev = intel([{"mint": MINT_A, "ui_amount": "10", "amount": "10000"}],
                     timestamp=now - 5)
        cur = intel([{"mint": MINT_A, "ui_amount": "4", "amount": "4000"}],
                    timestamp=now, signature="sig-2", slot=124, digest="digest-2")
        sigs = ct.detect_copy_signals(cur, prev, now=now)
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0].action, ct.ACTION_SELL)
        self.assertEqual(sigs[0].event_type, ct.EVENT_REDUCE)
        self.assertAlmostEqual(sigs[0].token_amount, 6.0)
        self.assertEqual(sigs[0].reason_codes, [ct.REASON_BALANCE_DELTA])

    def test_full_close_is_close(self):
        now = time.time()
        prev = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now - 5)
        cur = intel([], timestamp=now, signature="sig-2", digest="digest-2")
        sigs = ct.detect_copy_signals(cur, prev, now=now)
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0].event_type, ct.EVENT_CLOSE)

    def test_partial_buy_is_buy_with_delta(self):
        now = time.time()
        prev = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now - 5)
        cur = intel([{"mint": MINT_A, "ui_amount": "12"}], timestamp=now,
                    signature="sig-2", digest="digest-2")
        sigs = ct.detect_copy_signals(cur, prev, now=now)
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0].event_type, ct.EVENT_BUY)
        self.assertAlmostEqual(sigs[0].token_amount, 2.0)

    def test_transfer_is_not_buy_or_sell(self):
        now = time.time()
        h = [{"mint": MINT_A, "ui_amount": "10"}]
        prev = intel(h, tx_count=2, timestamp=now - 5)
        cur = intel(h, tx_count=5, timestamp=now, signature="sig-2")
        sigs = ct.detect_copy_signals(cur, prev, now=now)
        self.assertEqual([s.event_type for s in sigs], [ct.EVENT_TRANSFER])
        self.assertEqual(sigs[0].action, ct.ACTION_TRANSFER)
        self.assertEqual(sigs[0].tx_delta, 3)

    def test_unavailable_or_degraded_data_never_copies(self):
        now = time.time()
        prev = intel([], timestamp=now - 5)
        for quality in (DATA_QUALITY_UNAVAILABLE, DATA_QUALITY_DEGRADED):
            cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now,
                        quality=quality)
            self.assertEqual(ct.detect_copy_signals(cur, prev, now=now), [])

    def test_unknown_finality_never_copies(self):
        now = time.time()
        prev = intel([], timestamp=now - 5)
        cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now,
                    finality=FINALITY_UNKNOWN)
        self.assertEqual(ct.detect_copy_signals(cur, prev, now=now), [])

    def test_stale_event_rejected(self):
        now = time.time()
        prev = intel([], timestamp=now - 400)
        cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now - 400)
        sigs = ct.detect_copy_signals(cur, prev, now=now, max_event_age_sec=60)
        self.assertEqual(sigs, [])

    def test_source_gap_rejected(self):
        now = time.time()
        prev = intel([], timestamp=now - 1000)
        cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now)
        sigs = ct.detect_copy_signals(cur, prev, now=now,
                                      max_snapshot_gap_sec=900,
                                      max_baseline_age_sec=2000)
        self.assertEqual(sigs, [])

    def test_stable_event_id_on_replay(self):
        now = time.time()
        prev = intel([], timestamp=now - 5)
        cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now)
        a = ct.detect_copy_signals(cur, prev, now=now)
        b = ct.detect_copy_signals(cur, prev, now=now)
        self.assertEqual((len(a), len(b)), (1, 1))
        self.assertEqual(a[0].event_id, b[0].event_id)
        self.assertEqual(len(a[0].event_id), 64)


class Stage1ProviderTests(unittest.TestCase):
    def _source(self, sigs):
        caller = _RpcCaller(endpoint="http://rpc", retry_max=1)
        caller.post = lambda method, params: (
            {"lamports": 1_000_000_000} if method == "getBalance" else
            {"value": []} if method == "getTokenAccountsByOwner" else
            sigs if method == "getSignaturesForAddress" else None
        )
        return RPCWalletSource(caller=caller)

    def test_provider_failure_is_unavailable(self):
        caller = _RpcCaller(endpoint="http://rpc", retry_max=1)
        caller.post = lambda method, params: (_ for _ in ()).throw(RuntimeError("down"))
        out = RPCWalletSource(caller=caller).fetch_wallet_intel(ADDRESS)
        self.assertEqual(out["data_quality"], DATA_QUALITY_UNAVAILABLE)
        self.assertFalse(out["provider_ok"])
        self.assertEqual(out["finality_status"], FINALITY_UNKNOWN)

    def test_failed_and_unconfirmed_signatures_ignored(self):
        sigs = [
            {"signature": "failed", "err": {"InstructionError": [0, "x"]},
             "blockTime": time.time(), "confirmationStatus": "confirmed"},
            {"signature": "processed", "err": None, "blockTime": time.time(),
             "confirmationStatus": "processed"},
            {"signature": "ok", "err": None, "blockTime": time.time(),
             "confirmationStatus": "confirmed", "slot": 42},
        ]
        out = self._source(sigs).fetch_wallet_intel(ADDRESS)
        self.assertEqual(out["tx_count_24h"], 1)
        self.assertEqual(out["latest_signature"], "ok")
        self.assertEqual(out["finality_status"], FINALITY_CONFIRMED)


class Stage1PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = f"{self.tmp.name}/copy.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def _rows(self, table):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            con.close()

    def test_failed_snapshot_never_becomes_baseline(self):
        now = time.time()
        cur = intel([], timestamp=now, quality=DATA_QUALITY_UNAVAILABLE,
                    finality=FINALITY_UNKNOWN)
        res = ct.record_copy_batch(cur, [], db_path=self.db, now=now)
        self.assertTrue(res["committed"])
        self.assertFalse(res["checkpoint_advanced"])
        self.assertEqual(self._rows("wallet_baselines"), 0)
        self.assertIsNone(latest_wallet_snapshot(ADDRESS, db_path=self.db))
        cp = ct.get_copy_checkpoint(ADDRESS, db_path=self.db)
        self.assertEqual(cp["status"], "HELD")

    def test_first_good_snapshot_creates_baseline_and_checkpoint(self):
        now = time.time()
        cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now)
        res = ct.record_copy_batch(cur, [], db_path=self.db, now=now)
        self.assertTrue(res["committed"])
        self.assertTrue(res["checkpoint_advanced"])
        self.assertEqual(self._rows("wallet_baselines"), 1)
        self.assertIsNotNone(latest_wallet_snapshot(ADDRESS, db_path=self.db))

    def test_replay_is_idempotent(self):
        now = time.time()
        prev = intel([], timestamp=now - 5)
        cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now)
        trader = ct.CopyTrader(db_path=self.db)
        trader.watchlist.add(ADDRESS)
        first = trader.check_wallet_atomic(cur, prev, now=now)
        second = trader.check_wallet_atomic(cur, prev, now=now)
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(self._rows(ct.COPY_SIGNALS_TABLE), 1)
        self.assertEqual(self._rows(ct.COPY_EVENTS_TABLE), 1)
        self.assertEqual(first[0].signal_id, second[0].signal_id)
        events = ct.list_copy_events(db_path=self.db)
        self.assertEqual(events[0]["event_id"], first[0].event_id)

    def test_crash_between_event_and_checkpoint_leaves_no_partial_state(self):
        now = time.time()
        prev = intel([], timestamp=now - 5)
        cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now)
        signals = ct.detect_copy_signals(cur, prev, now=now)
        with patch.object(ct, "_audit", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                ct.record_copy_batch(cur, signals, db_path=self.db, now=now)
        self.assertEqual(self._rows(ct.COPY_SIGNALS_TABLE), 0)
        self.assertEqual(self._rows(ct.COPY_EVENTS_TABLE), 0)
        self.assertEqual(self._rows(ct.COPY_MODULE_STATE_TABLE), 0)
        self.assertEqual(self._rows("wallet_snapshots"), 0)

    def test_auto_copy_marks_persisted_signal_not_generated_id(self):
        now = time.time()
        prev = intel([], timestamp=now - 5)
        cur = intel([{"mint": MINT_A, "ui_amount": "10"}], timestamp=now)
        trader = ct.CopyTrader(db_path=self.db, auto_copy=True, confidence_min="low")
        trader.watchlist.add(ADDRESS)
        trader.check_wallet_atomic(cur, prev, now=now)
        rows = ct.list_copy_signals(db_path=self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["copied"], 1)
        self.assertEqual(rows[0]["copy_result"], "paper_advisory")

    def test_migration_on_existing_database_keeps_legacy_rows(self):
        con = sqlite3.connect(self.db)
        con.execute("""CREATE TABLE copy_signals (
            signal_id TEXT PRIMARY KEY, address TEXT, token TEXT, action TEXT,
            amount_usd REAL, token_amount REAL, source_tx TEXT, slot TEXT,
            observed_price REAL, confidence TEXT, label TEXT, ts REAL,
            copied INTEGER, copy_result TEXT, decision TEXT, reason TEXT,
            paper_trade_id TEXT, baseline_status TEXT, dedup_key TEXT,
            raw_json TEXT)""")
        con.execute("INSERT INTO copy_signals (signal_id, address, token, action, ts) "
                    "VALUES (?, ?, ?, ?, ?)",
                    ("legacy", ADDRESS, MINT_A, "buy", time.time()))
        con.commit()
        con.close()
        legacy_con = sqlite3.connect(self.db)
        try:
            ct._ensure_copy_tables(legacy_con)
        finally:
            legacy_con.close()
        self.assertEqual(self._rows(ct.COPY_SIGNALS_TABLE), 1)
        self.assertEqual(ct.get_copy_signal("legacy", db_path=self.db)["action"], "buy")

    def test_snapshot_helpers_still_work(self):
        snap_id = record_wallet_snapshot(intel(), db_path=self.db)
        self.assertIsNotNone(latest_wallet_snapshot(ADDRESS, db_path=self.db))
        self.assertEqual(self._rows("wallet_baselines"), 1)
        self.assertTrue(snap_id)


if __name__ == "__main__":
    unittest.main()
