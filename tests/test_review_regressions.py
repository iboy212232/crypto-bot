"""Regressions reproduced without a network on temporary data."""
import io
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import Future
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import ai_advisor as ai
import live_stage
from ml.ml_base.historical import cli
from settings_admin import maintenance, notify


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_bad_stage_cannot_partially_apply(self):
        path = self.root / "stage.json"
        for key, value in (("clean_streak", "bad"), ("history", {}), ("clean_streak", -1)):
            path.write_text(json.dumps({"stage": 3, key: value}))
            state = live_stage.StageState(str(path))
            self.assertEqual((state.stage, state.clean_streak, state.history), (1, 0, []))

    def test_expired_verdict_replaced_by_finished_analysis(self):
        future = Future()
        future.set_result({"action": "allow", "confidence": 0.95})
        with (patch.object(ai, "enabled", return_value=True),
              patch.object(ai.time, "time", return_value=1000),
              patch.multiple(ai, MODE="veto", FAIL_MODE="closed", VERDICT_TTL=10,
                             _pending={"m": (998, future)}, _verdicts={"m": (900, None)})):
            self.assertTrue(ai.allow({"mint": "m"}))
            self.assertEqual(ai.confidence("m"), 0.95)
            self.assertFalse(ai._pending)

    def test_quiet_queue_does_not_hide_critical_event(self):
        db = self.root / "settings.db"
        cfg = dict(enabled=True, url="dummy", topic="test", quiet="q", muted=set())
        with (patch.object(notify, "config", return_value=cfg),
              patch.object(notify, "in_quiet", return_value=True),
              patch.object(notify, "_post", return_value=Mock(status_code=200)) as send):
            for i in range(20):
                self.assertTrue(notify.emit("position_closed", i, "t", "b", db))
            self.assertTrue(notify.emit("test", 21, "t", "b", db))
            self.assertEqual(notify.deliver_due(db), 1)
            self.assertEqual(send.call_args.args[1]["event"], "test")

    def test_status_reads_existing_checkpoint(self):
        expected = {"partitions": {"sample": {"status": "completed"}}}
        (self.root / "checkpoint.json").write_text(json.dumps(expected))
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["status", "--data-dir", str(self.root)]), 0)
        self.assertEqual(json.loads(out.getvalue()), expected)

    def test_backup_with_hash_in_path(self):
        source = self.root / "a#b.sqlite3"
        sqlite3.connect(source).close()
        self.assertTrue(maintenance._integrity(source))

    def test_outage_and_replay_write_one_event(self):
        import memory
        from ml.ml_base import db
        from contextlib import chdir
        log = self.root / "memory.jsonl"
        path = self.root / "ml.sqlite3"
        with chdir(self.root), patch.object(memory, "LOG_FILE", str(log)):
            with patch.object(memory, "_connect", side_effect=sqlite3.OperationalError("offline")):
                memory.record("a", 10000, 1, 1, 4, "target", 3)
                self.assertEqual(memory.sync_outbox(), 0)
            event = json.loads(log.read_text())
            with patch.object(memory, "_connect", side_effect=lambda: db.connect(path, force_sqlite=True)):
                self.assertEqual(memory.sync_outbox(), 1)
                memory._store_event(event["event_id"], event["ts"], "a", 10000, 1, 1, 4, "target", 3)
                self.assertEqual(memory.sync_outbox(), 0)
            self.assertEqual(len(log.read_text().splitlines()), 1)
            con = sqlite3.connect(path)
            try:
                self.assertEqual(con.execute("SELECT event_id FROM memory_events").fetchall(),
                                 [(event["event_id"],)])
                self.assertEqual(con.execute("SELECT n FROM memory_lessons").fetchall(), [(1,)])
            finally:
                con.close()

    def test_outbox_lives_next_to_the_memory_state(self):
        import memory
        with patch.object(memory, "STATE_FILE", str(self.root / "dex_memory.json")):
            memory._queue_outbox({"action": "record"})
        self.assertTrue((self.root / "dex_memory_outbox.sqlite3").is_file())

    def test_outage_does_not_extend_cooldown(self):
        import memory
        from contextlib import chdir
        with chdir(self.root), patch.object(memory, "_now", return_value=1000):
            with patch.object(memory, "_connect", side_effect=sqlite3.OperationalError("offline")):
                memory.cooldown("a", 10000, 1, 1, minutes=1)
            with patch.object(memory, "_now", return_value=1061), patch.object(memory, "_connect") as connect:
                self.assertEqual(memory.sync_outbox(), 1)
                connect.assert_not_called()

    def test_base_adapter_import(self):
        from ml.ml_base.historical.adapters.base import BaseAdapter
        self.assertIn("plan", BaseAdapter.__abstractmethods__)

    def test_ml_cli_uses_requested_database(self):
        import runpy
        import sys
        from ml.ml_base import store
        with (patch.object(sys, "argv", ["ml.ml_base", "init-db", "--db", "example.db"]),
              patch.object(store, "connect") as connect, redirect_stdout(io.StringIO())):
            runpy.run_module("ml.ml_base", run_name="__main__")
            connect.assert_called_once_with("example.db")

    def test_evaluation_metrics(self):
        from ml.ml_base.evaluation import _metrics
        self.assertEqual(_metrics([2, 4], [1, 5])["mae"], 1.0)

    def test_analysis_scripts_allow_sparse_exports(self):
        import subprocess
        import sys
        for filename in ("ai_asks.jsonl", "dex_memory.jsonl", "ml_decisions.jsonl"):
            (self.root / filename).write_text("", encoding="utf-8")
        (self.root / "trades.csv").write_text(
            "mode,arm,pool,mint,name,entry_ts,exit_ts,pnl_pct,pnl_usd,size_usd,reason,hold_min\n"
            "PAPER,momentum_fast,p,m,n,1000,1060,10,1,10,target,1\n", encoding="utf-8")
        for script in ("strategy_backtest", "strategy_extra", "strategy_decisions"):
            tool = Path(__file__).resolve().parents[1] / "tools" / (script + ".py")
            result = subprocess.run([sys.executable, "-X", "utf8", str(tool), str(self.root)],
                                    capture_output=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            if script == "strategy_backtest":
                self.assertRegex(result.stdout, r"liq>=10k\s+N=\s*0")
