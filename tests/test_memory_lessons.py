"""Lesson lifecycle: the 30-min loss cooldown must not shorten or erase longer lessons."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

A = ("momentum_fast", 20000, 10, 5)


class MemoryLessonsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        import memory
        import ml.ml_base.db as dbm
        self.m = memory
        self.patches = [
            patch.dict(os.environ, {"DATABASE_URL": "", "SHARED_DATABASE_URL": ""}),
            patch.object(dbm, "DEFAULT_DB", Path(self.tmp.name) / "m.sqlite3"),
            patch.object(memory, "LOG_FILE", os.path.join(self.tmp.name, "m.jsonl")),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def close(self, pnl, reason="sl"):
        self.m.record(*A, pnl, reason, 5)
        if pnl < 0:
            self.m.cooldown(*A, 30)  # same order as dex_bot.py

    def lesson(self):
        return self.m.snapshot()["lessons"][self.m.bucket(*A)]

    def test_stat_warn_keeps_long_ttl(self):
        for p in (-10, -12, -8):
            self.close(p)
        self.assertGreater(self.lesson()["ttl"] - time.time(), 59 * 86400)

    def test_shock_keeps_6h_and_flag(self):
        self.close(-60, "rug")
        v = self.lesson()
        self.assertTrue(v["shock"])
        self.assertGreater(v["ttl"] - time.time(), 5 * 3600)

    def test_single_loss_keeps_pattern(self):
        for _ in range(15):
            self.close(8, "target")
        self.assertTrue(self.m.pattern(*A))
        self.close(-5)
        self.assertTrue(self.m.pattern(*A))

    def test_recent_streak_on_losing_history_is_not_pattern(self):
        for p in [12, -40] * 6 + [8] * 5:  # recent EMA high, whole-history mean negative
            self.close(p, "target" if p > 0 else "sl")
        self.assertFalse(self.m.pattern(*A))

    def test_heavy_average_loss_warns_despite_win_rate(self):
        for p in [5, -30] * 4:  # 50% wins, mean -12.5%, EMA never < WARN_WIN
            self.m.record(*A, p, "sl", 5)  # no cooldown: test the statistical rule alone
            self.assertGreaterEqual(self.lesson()["ema_win"], self.m.WARN_WIN)
        v = self.lesson()
        self.assertEqual(v["kind"], "warn")
        self.assertGreater(v["ttl"] - time.time(), 59 * 86400)

    def test_trim_keeps_stats_after_expiry(self):
        self.close(-5)
        with patch.object(self.m, "_now", return_value=time.time() + 3600):
            self.m.trim()
        v = self.lesson()
        self.assertEqual((v["n"], v["kind"], v["ttl"]), (1, None, 0.0))
        self.assertTrue(self.m.check(*A)[0])

    def test_rebuild_replays_events_and_skips_bad_pnl(self):
        for p in (8, -5, 9, 7, 1e9):  # 1e9 = broken price data
            self.close(p, "target" if p > 0 else "sl")
        con = self.m._connect()
        con.execute("UPDATE memory_lessons SET n=99, wins=99")  # corrupted stats
        con.commit()
        con.close()
        self.assertEqual(self.m.rebuild(), {"events": 5, "used": 4, "skipped": 1})
        v = self.lesson()
        self.assertEqual((v["n"], v["wins"]), (4, 3))
        self.assertAlmostEqual(v["pnl_sum"], 19.0)

    def test_shock_does_not_shorten_stat_warn(self):
        for p in [5, -30] * 4:
            self.m.record(*A, p, "sl", 5)
        self.m.record(*A, -60, "rug", 5)
        self.assertGreater(self.lesson()["ttl"] - time.time(), 59 * 86400)


if __name__ == "__main__":
    unittest.main()
