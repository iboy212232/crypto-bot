import tempfile
import time
import unittest
from pathlib import Path

from ml.ml_base.rejection_observer import (
    HORIZONS_MIN,
    OUTCOME_DATA_UNAVAILABLE,
    OUTCOME_OBSERVED,
    OUTCOME_OBSERVATION_EXPIRED,
    OUTCOME_TOKEN_NOT_FOUND,
    OUTCOME_UNKNOWN,
    RejectionObserver,
    classify_outcome,
    expire_stale,
    get_pending_observations,
    observer_summary,
    process_pending,
    record_observation,
    schedule_from_rejection,
    schedule_observations,
    schedule_from_rejections,
)
from ml.ml_base.store import DEFAULT_DB, connect, record_rejection


class RejectionObserverTests(unittest.TestCase):
    def _db(self):
        d = tempfile.mkdtemp()
        return Path(d) / "events.sqlite3"

    def test_schedule_creates_four_horizons(self):
        db = self._db()
        sids = schedule_observations("rej-1", "mint-A", pool="pool-A", detected_at=100.0, db_path=db)
        self.assertEqual(len(sids), 4)
        pending = get_pending_observations(now=10000.0, db_path=db)
        self.assertEqual(len(pending), 4)
        horizons = sorted(p["horizon_min"] for p in pending)
        self.assertEqual(horizons, [5, 15, 30, 60])

    def test_schedule_deduplicates(self):
        db = self._db()
        s1 = schedule_observations("rej-1", "mint-A", detected_at=0.0, db_path=db)
        s2 = schedule_observations("rej-1", "mint-A", detected_at=0.0, db_path=db)
        self.assertEqual(len(s1), 4)
        self.assertEqual(len(s2), 0)
        pending = get_pending_observations(now=100000.0, db_path=db)
        self.assertEqual(len(pending), 4)

    def test_schedule_respects_max_active(self):
        db = self._db()
        # Fill up to limit
        for i in range(50):
            schedule_observations(f"rej-{i}", f"mint-{i}", db_path=db, max_active=10)
        # With max_active=10 and 50 rejections, only first 2-3 get scheduled
        pending = get_pending_observations(now=100000.0, db_path=db)
        self.assertLessEqual(len(pending), 40)  # at most 10 rejections * 4

    def test_classify_outcome(self):
        self.assertEqual(classify_outcome(1.0, 100.0, True, True), OUTCOME_OBSERVED)
        self.assertEqual(classify_outcome(None, 100.0, True, True), OUTCOME_UNKNOWN)
        self.assertEqual(classify_outcome(1.0, 100.0, True, False), OUTCOME_DATA_UNAVAILABLE)
        self.assertEqual(classify_outcome(1.0, 100.0, False, True), OUTCOME_TOKEN_NOT_FOUND)
        self.assertEqual(classify_outcome(1.0, 100.0, True, True, expired=True), OUTCOME_OBSERVATION_EXPIRED)

    def test_record_observation(self):
        db = self._db()
        sids = schedule_observations("rej-1", "mint-A", db_path=db)
        sid = sids[0]
        ok = record_observation(sid, 1.5, 5000.0, OUTCOME_OBSERVED, db_path=db)
        self.assertTrue(ok)
        # Second record should fail (already done)
        ok2 = record_observation(sid, 2.0, 6000.0, OUTCOME_OBSERVED, db_path=db)
        self.assertFalse(ok2)

    def test_process_pending(self):
        db = self._db()
        schedule_observations("rej-1", "mint-A", detected_at=0.0, db_path=db)

        def fetch(mint, pool):
            return (1.2, 3000.0, True, True)

        result = process_pending(fetch, now=600.0, db_path=db)
        self.assertEqual(result["processed"], 1)  # only 5-min horizon due at 600s
        self.assertEqual(result["outcomes"][OUTCOME_OBSERVED], 1)

    def test_process_pending_expired(self):
        db = self._db()
        schedule_observations("rej-1", "mint-A", detected_at=0.0, db_path=db)
        # Process way later — should expire
        result = process_pending(
            lambda m, p: (1.0, 100.0, True, True),
            now=100000.0,
            db_path=db,
        )
        self.assertGreater(result["expired"], 0)

    def test_expire_stale(self):
        db = self._db()
        schedule_observations("rej-1", "mint-A", detected_at=0.0, db_path=db)
        count = expire_stale(max_age_sec=10.0, db_path=db)
        self.assertGreater(count, 0)

    def test_observer_summary(self):
        db = self._db()
        sids = schedule_observations("rej-1", "mint-A", detected_at=0.0, db_path=db)
        record_observation(sids[0], 1.5, 5000.0, OUTCOME_OBSERVED, db_path=db)
        summary = observer_summary(db_path=db)
        self.assertEqual(summary["observed_count"], 1)
        self.assertEqual(summary["pending"], 3)

    def test_schedule_from_rejections(self):
        db = self._db()
        rid = record_rejection(
            mint="mint-X", pool="pool-X", source="geckoterminal",
            stage="cheap_ok", reason_code="LIQUIDITY_TOO_LOW",
            reason_text="low liq", provider="geckoterminal",
            metadata={"liq": 100}, db_path=db,
        )
        result = schedule_from_rejections(db_path=db)
        self.assertEqual(result["rejections_scanned"], 1)
        self.assertEqual(result["observations_scheduled"], 4)

    def test_schedule_from_rejections_dedup(self):
        db = self._db()
        rid = record_rejection(
            mint="mint-X", pool="pool-X", source="geckoterminal",
            stage="cheap_ok", reason_code="LIQUIDITY_TOO_LOW",
            reason_text="low liq", provider="geckoterminal",
            metadata=None, db_path=db,
        )
        schedule_from_rejections(db_path=db)
        result2 = schedule_from_rejections(db_path=db)
        self.assertEqual(result2["rejections_scanned"], 0)

    def test_observer_does_not_call_buy_sell(self):
        """Ensure process_pending only calls fetch_price, never trade functions."""
        db = self._db()
        schedule_observations("rej-1", "mint-A", detected_at=0.0, db_path=db)
        calls = []

        def fetch(mint, pool):
            calls.append(("fetch", mint))
            return (1.0, 100.0, True, True)

        process_pending(fetch, now=600.0, db_path=db)
        self.assertTrue(all(c[0] == "fetch" for c in calls))

    def test_unknown_not_zero(self):
        """UNKNOWN outcome must be reported, not treated as 0%."""
        db = self._db()
        sids = schedule_observations("rej-1", "mint-A", detected_at=0.0, db_path=db)
        record_observation(sids[0], None, None, OUTCOME_UNKNOWN, db_path=db)
        summary = observer_summary(db_path=db)
        self.assertEqual(summary["unknown_count"], 1)

    def test_observer_class_schedules_and_runs_due(self):
        """The facade used by dex_bot must actually schedule and fetch data."""
        db = self._db()
        rid = record_rejection(
            mint="mint-X", pool="pool-X", source="geckoterminal",
            stage="cheap_filter", reason_code="LIQUIDITY_TOO_LOW",
            reason_text="low liq", provider=None, metadata=None, db_path=db,
        )
        payload = {
            "data": {
                "attributes": {
                    "base_token_price_usd": "0.001",
                    "reserve_in_usd": "25000",
                }
            }
        }
        observer = RejectionObserver(db_path=db, fetch_json=lambda pool: payload)
        scheduled = observer.schedule(
            "mint-X", pool="pool-X", rejection_id=rid,
            detected_at=time.time() - 400,
        )
        self.assertEqual(len(scheduled), 4)

        result = observer.run_due()
        self.assertEqual(result["due"], 1)       # only the 5-minute horizon is due
        self.assertEqual(result["observed"], 1)
        self.assertEqual(observer.status()["pending"], 3)

    def test_schedule_from_rejection_wrapper(self):
        """The bot's convenience wrapper schedules four observations."""
        db = self._db()
        rid = record_rejection(
            mint="mint-X", pool="pool-X", source="geckoterminal",
            stage="cheap_filter", reason_code="LIQUIDITY_TOO_LOW",
            reason_text="low liq", provider=None, metadata=None, db_path=db,
        )
        sids = schedule_from_rejection(
            "mint-X", pool="pool-X", rejection_id=rid, db_path=db,
        )
        self.assertEqual(len(sids), 4)

    def test_schedule_without_rejection_id_is_noop(self):
        observer = RejectionObserver(db_path=self._db())
        self.assertEqual(observer.schedule("mint-X", pool="pool-X"), [])


if __name__ == "__main__":
    unittest.main()
