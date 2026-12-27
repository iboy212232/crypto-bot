"""Deduplication and retention of wallet_snapshots: idempotence, signals, restart, concurrency."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ml.ml_base import wallet
from ml.ml_base.copy_trading import CopyTrader, detect_copy_signals, record_copy_batch
from ml.ml_base.wallet import (
    DATA_QUALITY_DEGRADED,
    DATA_QUALITY_OK,
    DATA_QUALITY_UNAVAILABLE,
    latest_wallet_baseline,
    latest_wallet_snapshot,
    prune_wallet_snapshots,
    record_wallet_snapshot,
    snapshot_digest,
    wallet_summary,
)

ROOT = Path(__file__).resolve().parents[1]
A = "WalletA1111111111111111111111111111111111111"
B = "WalletB2222222222222222222222222222222222222"
T0 = 1_800_000_000.0


def observation(ts, tokens, address=A, tx=1, balance=1.0, sig="s1", quality=DATA_QUALITY_OK):
    holdings = None if tokens is None else [
        {"mint": m, "amount": str(a), "decimals": 0, "ui_amount": str(a)}
        for m, a in tokens.items()]
    return {
        "address": address, "chain": "solana", "timestamp": ts, "provider": "rpc",
        "confidence": "high", "data_quality": quality, "finality_status": "confirmed",
        "provider_ok": quality == DATA_QUALITY_OK, "holdings": holdings,
        "holding_count": len(holdings or []), "balance_native": balance, "tx_count_24h": tx,
        "latest_signature": sig, "latest_slot": "7",
        "snapshot_digest": snapshot_digest(address, balance, tx, holdings or [], sig, "7"),
    }


class DedupeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "ml.sqlite3")

    def record(self, *args, **kwargs):
        return record_wallet_snapshot(observation(*args, **kwargs), db_path=self.db)

    def sql(self, query, params=()):
        con = sqlite3.connect(self.db)
        try:
            rows = con.execute(query, params).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def count(self, table="wallet_snapshots"):
        return self.sql(f"SELECT COUNT(*) FROM {table}")[0][0]

    def latest(self, address=A):
        return latest_wallet_snapshot(address, db_path=self.db)

    def amounts(self, row):
        return {h["mint"]: h["amount"] for h in json.loads(row["holdings_json"])}


class DeduplicationTests(DedupeCase):
    def test_identical_observations_write_one_row_and_refresh_state(self):
        first = self.record(T0, {"x": 1, "y": 2})
        ids = {self.record(T0 + i * 60, {"y": 2, "x": 1}) for i in range(1, 11)}
        self.assertEqual(ids, {first})
        self.assertEqual((self.count(), self.count("wallet_snapshot_changes")), (1, 0))
        latest = self.latest()
        self.assertEqual((latest["ts"], latest["first_seen_ts"]), (T0 + 600, T0))
        self.assertEqual(self.sql("SELECT observations FROM wallet_snapshot_state"), [(11,)])

    def test_replay_and_late_identical_observation_change_nothing(self):
        self.record(T0, {"x": 1})
        self.record(T0 + 100, {"x": 1}, tx=5)
        before = self.sql("SELECT * FROM wallet_snapshot_state")
        self.record(T0 + 100, {"x": 1}, tx=5)
        self.record(T0 + 50, {"x": 1}, tx=3)
        self.assertEqual(self.sql("SELECT * FROM wallet_snapshot_state"), before)
        self.assertEqual((self.count(), self.count("wallet_snapshot_changes")), (1, 1))

    def test_every_real_content_change_is_stored(self):
        states = [{"x": 1}, {"x": 2}, {"x": 2, "y": 1}, {"y": 1}, {}, {"x": 1}]
        for index, tokens in enumerate(states):
            self.record(T0 + index * 60, tokens)
        rows = self.sql("SELECT holdings_json FROM wallet_snapshots ORDER BY ts")
        stored = [{h["mint"]: int(h["amount"]) for h in json.loads(r[0] or "[]")} for r in rows]
        self.assertEqual(stored, states)

    def test_quality_or_provider_change_is_a_new_row(self):
        self.record(T0, {"x": 1})
        self.record(T0 + 60, {"x": 1}, quality=DATA_QUALITY_DEGRADED)
        self.record(T0 + 120, {"x": 1})
        self.assertEqual(self.count(), 3)

    def test_activity_changes_are_logged_without_copying_holdings(self):
        self.record(T0, {"x": 1}, tx=1, balance=1.0, sig="a")
        self.record(T0 + 60, {"x": 1}, tx=2, balance=0.9, sig="b")
        self.record(T0 + 120, {"x": 1}, tx=2, balance=0.9, sig="b")
        self.assertEqual(self.count(), 1)
        self.assertEqual(
            self.sql("SELECT ts, tx_count_24h, balance_native, latest_signature "
                     "FROM wallet_snapshot_changes"), [(T0 + 60, 2, 0.9, "b")])
        latest = self.latest()
        self.assertEqual((latest["tx_count_24h"], latest["balance_native"],
                          latest["latest_signature"], latest["ts"]), (2, 0.9, "b", T0 + 120))
        self.assertEqual(self.amounts(latest), {"x": "1"})

    def test_late_different_observation_does_not_become_current(self):
        self.record(T0, {"x": 1})
        self.record(T0 + 100, {"x": 1})
        self.record(T0 + 50, {"x": 9})
        self.assertEqual(self.count(), 2)
        latest = self.latest()
        self.assertEqual((self.amounts(latest), latest["ts"]), ({"x": "1"}, T0 + 100))
        self.record(T0 + 160, {"x": 1})
        self.assertEqual(self.count(), 2)

    def test_unavailable_reading_is_audited_and_does_not_replace_state(self):
        self.record(T0, {"x": 1})
        self.record(T0 + 60, None, quality=DATA_QUALITY_UNAVAILABLE)
        self.record(T0 + 120, {"x": 1})
        self.assertEqual(self.count(), 2)
        self.assertEqual((self.amounts(self.latest()), self.latest()["ts"]),
                         ({"x": "1"}, T0 + 120))

    def test_lookup_does_not_scan_wallet_history_once_state_exists(self):
        self.record(T0, {"x": 1})
        queries = []
        real = wallet._latest_usable_row
        with patch.object(wallet, "_latest_usable_row",
                          side_effect=lambda *a, **k: queries.append(a) or real(*a, **k)):
            self.record(T0 + 60, {"x": 1})
            self.record(T0 + 120, {"x": 2})
            self.latest()
        self.assertEqual(queries, [])
        con = sqlite3.connect(self.db)
        plan = " ".join(r[-1] for r in con.execute(
            "EXPLAIN QUERY PLAN SELECT snapshot_id FROM wallet_snapshots "
            "INDEXED BY idx_wallet_ts WHERE ts > 1 AND address='a' ORDER BY ts DESC LIMIT 1"))
        con.close()
        self.assertIn("idx_wallet_ts (ts>?)", plan)

    def test_wallets_are_independent(self):
        for i in range(5):
            self.record(T0 + i, {"x": 1}, address=A)
            self.record(T0 + i, {"x": 1}, address=B)
        self.assertEqual(self.count(), 2)

    def test_baseline_is_kept(self):
        self.record(T0, {"x": 1})
        self.record(T0 + 60, {"x": 2})
        base = latest_wallet_baseline(A, db_path=self.db)
        self.assertEqual(base["holdings"][0]["amount"], "1")
        self.assertEqual(self.count("wallet_baselines"), 1)

    def test_summary_latest_reflects_newest_reading(self):
        self.record(T0, {"x": 1}, address=A)
        self.record(T0 + 10, {"y": 1}, address=B)
        self.record(T0 + 500, {"x": 1}, address=A)
        latest = wallet_summary(db_path=self.db)["latest"]
        self.assertEqual((latest["address"], latest["ts"]), (A, T0 + 500))

    def test_can_be_disabled(self):
        with patch.dict(os.environ, {"WALLET_SNAPSHOT_DEDUPE": "false"}):
            self.record(T0, {"x": 1})
            self.record(T0 + 60, {"x": 1})
            self.assertEqual(self.count(), 2)
            self.assertEqual(self.latest()["ts"], T0 + 60)


class CompatibilityTests(DedupeCase):
    def legacy_insert(self, ts, tokens, **kwargs):
        with patch.dict(os.environ, {"WALLET_SNAPSHOT_DEDUPE": "false"}):
            return self.record(ts, tokens, **kwargs)

    def test_first_reading_after_upgrade_is_deduplicated_against_old_rows(self):
        self.legacy_insert(T0, {"x": 1})
        old = self.legacy_insert(T0 + 60, {"x": 1})
        self.assertEqual(self.record(T0 + 120, {"x": 1}), old)
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.latest()["ts"], T0 + 120)

    def test_rows_written_by_old_code_after_rollback_win_again(self):
        self.record(T0, {"x": 1})
        self.record(T0 + 60, {"x": 1})
        self.legacy_insert(T0 + 120, {"x": 5})
        self.assertEqual(self.amounts(self.latest()), {"x": "5"})
        self.record(T0 + 180, {"x": 5})
        self.assertEqual((self.count(), self.latest()["ts"]), (2, T0 + 180))

    def test_old_reader_sees_stale_row_and_emits_nothing(self):
        """After the code is rolled back the old read sees the old time and rejects the database as
        stale: no made-up signals."""
        self.record(T0, {"x": 1})
        for i in range(1, 20):
            self.record(T0 + i * 60, {"x": 1})
        con = sqlite3.connect(self.db)
        con.row_factory = sqlite3.Row
        row = dict(con.execute("SELECT * FROM wallet_snapshots ORDER BY ts DESC").fetchone())
        con.close()
        previous = dict(row, holdings=json.loads(row["holdings_json"]),
                        baseline_ts=row["ts"])
        now = T0 + 1200
        self.assertEqual(detect_copy_signals(observation(now, {"x": 3}), previous, now=now,
                                             max_snapshot_gap_sec=900, db_path=self.db), [])


class SignalEquivalenceTests(DedupeCase):
    """The copy strategy must see exactly the same with deduplication and without."""

    SEQUENCE = (
        # (seconds, tokens, tx_count, signature)
        [(i * 60, {"x": 10}, 1, "a") for i in range(15)]        # 14 min unchanged
        + [(900, {"x": 10, "y": 5}, 2, "b")]                    # buy
        + [(960, {"x": 10, "y": 5}, 2, "b")]
        + [(1020, {"x": 10, "y": 5}, 4, "c")]                   # activity only
        + [(1080, {"x": 10, "y": 5}, 4, "c")]
        + [(1140, {"x": 4, "y": 5}, 5, "d")]                    # reduction
        + [(1200 + i * 60, {"x": 4, "y": 5}, 5, "d") for i in range(10)]
        + [(1800, {"y": 5}, 6, "e")]                            # close
        + [(1860, {"y": 5}, 3, "e")]                            # old txs drop out
        + [(1920, {"y": 5}, 4, "f")]
    )

    def run_pipeline(self, dedupe, db):
        signals = []
        with patch.dict(os.environ, {"WALLET_SNAPSHOT_DEDUPE": "true" if dedupe else "false"}):
            for offset, tokens, tx, sig in self.SEQUENCE:
                now = T0 + offset
                current = observation(now, tokens, tx=tx, sig=sig)
                row = latest_wallet_snapshot(A, db_path=db)
                previous = None
                if row is not None:
                    previous = dict(row, holdings=json.loads(row["holdings_json"] or "[]"),
                                    baseline_ts=row["ts"], timestamp=row["ts"])
                found = detect_copy_signals(
                    current, previous, now=now, max_event_age_sec=60,
                    max_snapshot_gap_sec=900, db_path=db)
                record_copy_batch(current, found, db_path=db, now=now)
                signals += [(offset, s["action"], s.get("token"), s.get("token_amount"),
                             s.get("tx_delta")) for s in found]
        return signals

    def test_same_signals_with_and_without_deduplication(self):
        plain = self.run_pipeline(False, self.db + ".plain")
        deduped = self.run_pipeline(True, self.db)
        self.assertEqual(deduped, plain)
        actions = [(s[0], s[1], s[2]) for s in deduped if s[2]]
        self.assertEqual(actions, [(900, "buy", "y"), (1140, "sell", "x"), (1800, "sell", "x")])
        self.assertEqual(sum(1 for s in deduped if s[4]), 5)   # activity without repeats
        self.assertEqual(self.count(), 4)
        self.assertEqual(
            sqlite3.connect(self.db + ".plain")
            .execute("SELECT COUNT(*) FROM wallet_snapshots").fetchone()[0], len(self.SEQUENCE))

    def test_real_copy_trader_path_stays_fresh_after_long_quiet_period(self):
        trader = CopyTrader(db_path=self.db)
        trader.watchlist.add(A)
        found = []
        for i in range(30):
            now = T0 + i * 60
            tokens = {"x": 1} if i < 29 else {"x": 1, "z": 2}
            current = observation(now, tokens)
            row = latest_wallet_snapshot(A, db_path=self.db)
            previous = None if row is None else dict(
                row, holdings=json.loads(row["holdings_json"]), baseline_ts=row["ts"],
                timestamp=row["ts"])
            with patch("time.time", return_value=now):
                found = trader.check_wallet_atomic(current, previous,
                                                   max_event_age_sec=60,
                                                   max_snapshot_gap_sec=900)
        self.assertEqual([(s["action"], s["token"]) for s in found], [("buy", "z")])
        self.assertEqual(self.count(), 2)


class RestartAndConcurrencyTests(DedupeCase):
    def test_restart_keeps_deduplicating(self):
        code = ("import sys\n"
                "from ml.ml_base.wallet import record_wallet_snapshot\n"
                "from tests.test_wallet_dedupe import observation\n"
                "for i in range(int(sys.argv[2]), int(sys.argv[2]) + 3):\n"
                "    record_wallet_snapshot(observation(1800000000.0 + i, {'x': 1}),"
                " db_path=sys.argv[1])\n")
        for start in (0, 10, 20):
            subprocess.run([sys.executable, "-B", "-c", code, self.db, str(start)], cwd=ROOT,
                           check=True, capture_output=True, timeout=60)
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.sql("SELECT observations FROM wallet_snapshot_state"), [(9,)])

    def test_killed_writer_leaves_consistent_state(self):
        self.record(T0, {"x": 1})
        with patch.object(wallet, "_ensure_baseline_for", side_effect=KeyboardInterrupt):
            for tokens in ({"x": 1}, {"x": 2}):
                with self.assertRaises(KeyboardInterrupt):
                    self.record(T0 + 60, tokens)
        self.assertEqual((self.count(), self.latest()["ts"]), (1, T0))
        self.record(T0 + 60, {"x": 2})
        self.assertEqual((self.count(), self.amounts(self.latest())), (2, {"x": "2"}))

    def parallel(self, workers):
        errors = []
        barrier = threading.Barrier(len(workers))

        def run(job):
            try:
                barrier.wait(timeout=30)
                job()
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(w,)) for w in workers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(errors, [])

    def test_parallel_identical_writers_create_one_row(self):
        self.record(T0, {"seed": 1}, address=B)          # the schema exists
        self.parallel([lambda i=i: self.record(T0 + i, {"x": 1}) for i in range(12)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM wallet_snapshots WHERE address=?", (A,)),
                         [(1,)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM wallet_baselines WHERE address=?", (A,)),
                         [(1,)])

    def test_parallel_copy_batches_and_direct_writes(self):
        self.record(T0, {"x": 1})
        jobs = [lambda i=i: record_copy_batch(observation(T0 + 1 + i, {"x": 1}), [],
                                              db_path=self.db) for i in range(5)]
        jobs += [lambda i=i: self.record(T0 + 20 + i, {"x": 1}) for i in range(5)]
        self.parallel(jobs)
        self.assertEqual(self.count(), 1)


class RetentionTests(DedupeCase):
    DAY = 86400.0

    def setUp(self):
        super().setUp()
        for i in range(8):                                    # 8 changes, every day
            self.record(T0 + i * self.DAY, {"x": i}, tx=i, sig=f"s{i}")
            self.record(T0 + i * self.DAY + 60, {"x": i}, tx=i + 100, sig=f"t{i}")
        self.now = T0 + 8 * self.DAY

    def prune(self, **kwargs):
        options = dict(older_than_sec=3 * self.DAY, db_path=self.db, now=self.now)
        options.update(kwargs)
        return prune_wallet_snapshots(**options)

    def kept(self):
        return [int((r[0] - T0) // self.DAY)
                for r in self.sql("SELECT ts FROM wallet_snapshots ORDER BY ts")]

    def test_dry_run_is_default_and_deletes_nothing(self):
        report = self.prune()
        self.assertEqual((report["applied"], report["candidates"], report["deleted_rows"]),
                         (False, 4, 0))
        self.assertEqual((self.count(), self.count("wallet_snapshot_changes")), (8, 8))

    def test_apply_keeps_recent_first_latest_and_baseline(self):
        before = self.latest()
        report = self.prune(apply=True, batch_size=2)
        self.assertEqual((report["deleted_rows"], report["batches"], report["complete"]),
                         (4, 2, True))
        self.assertEqual(self.kept(), [0, 5, 6, 7])
        self.assertEqual(self.count("wallet_snapshot_changes"), 3)
        self.assertEqual(self.latest(), before)
        self.assertEqual(self.count("wallet_baselines"), 1)

    def test_is_idempotent_and_resumable(self):
        partial = self.prune(apply=True, batch_size=1, max_batches=2)
        self.assertEqual((partial["deleted_rows"], partial["complete"]), (2, False))
        self.assertEqual(self.prune(apply=True, batch_size=1)["deleted_rows"], 2)
        self.assertEqual(self.prune(apply=True)["deleted_rows"], 0)
        self.assertEqual(self.kept(), [0, 5, 6, 7])

    def test_quiet_wallet_never_loses_its_current_snapshot(self):
        report = self.prune(apply=True, older_than_sec=3600, now=self.now + 365 * self.DAY,
                            keep_per_address=1)
        self.assertEqual(self.kept(), [0, 7])
        self.assertEqual(self.amounts(self.latest()), {"x": "7"})
        self.assertEqual(report["protected_old_rows"], 2)

    def test_rows_referenced_by_copy_signals_are_kept(self):
        digest = self.sql("SELECT snapshot_digest FROM wallet_snapshots ORDER BY ts")[2][0]
        record_copy_batch(observation(self.now, {"b": 1}, address=B), [], db_path=self.db)
        self.sql("INSERT INTO copy_signals(signal_id, address, action, ts, snapshot_digest) "
                 "VALUES ('sig', ?, 'buy', ?, ?)", (A, T0, digest))
        self.prune(apply=True)
        self.assertIn(2, self.kept())
        self.prune(apply=True, keep_signal_rows=False)
        self.assertNotIn(2, self.kept())

    def test_writer_running_during_pruning(self):
        stop, errors = threading.Event(), []

        def writer():
            i = 0
            try:
                while not stop.is_set() or i < 20:
                    self.record(self.now + i, {"x": 100 + i % 3}, tx=i)
                    i += 1
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        thread = threading.Thread(target=writer)
        thread.start()
        try:
            report = self.prune(apply=True, batch_size=1)
        finally:
            stop.set()
            thread.join(timeout=60)
        self.assertEqual((errors, report["deleted_rows"]), ([], 4))
        self.assertIsNotNone(self.latest())
        self.assertEqual(self.sql("PRAGMA integrity_check"), [("ok",)])

    def test_unsafe_arguments_are_rejected(self):
        for kwargs in (dict(older_than_sec=0), dict(older_than_sec=60),
                       dict(keep_per_address=0), dict(batch_size=0)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.prune(apply=True, **kwargs)
        self.assertEqual(self.count(), 8)


if __name__ == "__main__":
    unittest.main()
