"""Issues #25-#28: jeden błąd nie zatrzymuje reszty bota; Postgres bez zbędnych blokad."""

import unittest
from unittest.mock import MagicMock, Mock, patch

import dex_bot as bot
from ml.ml_base import db
from tests.test_bot_logic import pool


class PositionIsolationTests(unittest.TestCase):
    def setUp(self):
        self.engine = bot.Engine(persist=False)
        self.seen = []

    def positions(self, **extra):
        for n in (1, 2):
            self.engine.pos[f"pool-{n}|arm"] = dict(pool=f"pool-{n}", mint=f"mint-{n}", **extra)

    def fail_first(self, key, *args):
        self.seen.append(key)
        if key.startswith("pool-1|"):
            raise OSError("ledger locked")

    def test_tick_manages_the_other_positions_after_one_fails(self):
        self.positions()
        self.engine.watch = {f"pool-{n}": {"p": {}, "safe": None} for n in (1, 2)}
        src = Mock(multi=Mock(return_value=[]))
        with patch.object(self.engine, "_manage", self.fail_first), \
                patch.object(self.engine, "pulse"), self.assertLogs("dexbot", "ERROR"):
            self.engine.tick(src)
        self.assertEqual(self.seen, ["pool-1|arm", "pool-2|arm"])

    def test_quick_cycle_manages_the_other_positions_after_one_fails(self):
        self.positions()
        self.engine.quick_source = Mock(
            quick=Mock(return_value=[pool(pool="pool-1"), pool(pool="pool-2")]),
            jup_prices=Mock(return_value={}))
        with patch.object(self.engine, "_manage", self.fail_first), \
                patch.object(bot, "POSITION_TICK_SEC", 1), self.assertLogs("dexbot", "ERROR"):
            self.engine.position_pulse()
        self.assertEqual(self.seen, ["pool-1|arm", "pool-2|arm"])

    def test_live_cycle_manages_the_other_positions_after_one_fails(self):
        self.positions(real=True)
        self.engine.executor = Mock()
        with patch.object(self.engine, "_manage_live", self.fail_first), \
                patch.object(self.engine, "_enforce_limits"), \
                patch.object(bot, "LIVE_MODE", "live"), self.assertLogs("dexbot", "ERROR"):
            self.engine.live_tick()
        self.assertEqual(self.seen, ["pool-1|arm", "pool-2|arm"])


class LoopStepTests(unittest.TestCase):
    def test_failing_step_does_not_raise_and_waits_its_interval(self):
        due, step = {}, Mock(side_effect=RuntimeError("boom"))
        with self.assertLogs("dexbot", "ERROR"):
            bot._run_step(due, "scan", 1000.0, 150.0, step)
        bot._run_step(due, "scan", 1001.0, 150.0, step)
        self.assertEqual(step.call_count, 1)
        with self.assertLogs("dexbot", "ERROR"):
            bot._run_step(due, "scan", 1150.0, 150.0, step)
        self.assertEqual(step.call_count, 2)

    def test_failing_scan_does_not_block_tick_and_pulse(self):
        eng = MagicMock()
        eng.scan.side_effect = RuntimeError("boom")
        with patch.object(bot, "daily_retention"), self.assertLogs("dexbot", "ERROR"):
            bot._loop_pass({}, 1000.0, eng, Mock())
        eng.tick.assert_called_once()
        eng.pulse.assert_called_once()
        eng.report.assert_called_once()


class PostgresConnectTests(unittest.TestCase):
    def connect(self, n=1, url="postgresql://test/a"):
        driver = MagicMock()
        with patch.object(db, "psycopg2", driver), patch.object(db, "database_url", lambda: url), \
                patch.object(db, "init_schema") as init:
            for _ in range(n):
                db.connect()
        return driver, init

    def setUp(self):
        db._SCHEMA_READY.clear()
        self.addCleanup(db._SCHEMA_READY.clear)

    def test_schema_is_set_up_once_per_database(self):
        self.assertEqual(self.connect(3)[1].call_count, 1)
        self.assertEqual(self.connect(1, "postgresql://test/b")[1].call_count, 1)

    def test_failed_schema_setup_is_retried(self):
        with patch.object(db, "psycopg2"), patch.object(db, "database_url", lambda: "postgresql://test/a"), \
                patch.object(db, "init_schema", side_effect=[OSError("down"), None]) as init:
            with self.assertRaises(OSError):
                db.connect()
            db.connect()
        self.assertEqual(init.call_count, 2)

    def test_connect_has_a_timeout(self):
        driver, _ = self.connect()
        self.assertEqual(driver.connect.call_args.kwargs.get("connect_timeout"), 5)


if __name__ == "__main__":
    unittest.main()
