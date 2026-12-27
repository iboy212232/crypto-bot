"""Pool memory, duplicate manifests, the dashboard and daily snapshot retention."""

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import dex_bot
from gui import app as gui_app
from ml.ml_base import store
from tests.ledger_helpers import use_temp_ledger

ROOT = Path(__file__).resolve().parents[1]


class DonePoolsCapTests(unittest.TestCase):
    def test_cap_drops_oldest_not_alphabetically_first(self):
        use_temp_ledger(self)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            state = str(Path(d) / "state.json")
            with patch.object(dex_bot, "STATE_FILE", state):
                eng = dex_bot.Engine(persist=True)
                for i in range(5000):
                    eng.done.add(f"REJ|{i:05d}")
                eng.done.add("1newpool|momentum_fast")
                self.assertTrue(eng._save())
                reloaded = dex_bot.Engine(persist=True)
                for done in (eng.done, reloaded.done):
                    self.assertEqual(len(done), 5000)
                    self.assertIn("1newpool|momentum_fast", done)
                    self.assertNotIn("REJ|00000", done)
                # the order survives a restart: the next one dropped is the second oldest
                reloaded.done.add("2newpool|buy_flow")
                reloaded._save()
                self.assertNotIn("REJ|00001", reloaded.done)
                self.assertIn("REJ|00002", reloaded.done)


class ManifestTests(unittest.TestCase):
    def test_same_manifest_is_stored_once(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            db = str(Path(d) / "ml.sqlite3")
            manifest = {"strategy_id": "a", "version": 1, "params": {"tp": 0.1}}
            first = store.record_strategy_manifest(manifest, db_path=db)
            self.assertEqual(store.record_strategy_manifest(manifest, db_path=db), first)
            self.assertEqual(len(store.list_strategy_manifests(db_path=db)), 1)
            store.record_strategy_manifest(dict(manifest, params={"tp": 0.2}), db_path=db)
            self.assertEqual(len(store.list_strategy_manifests(db_path=db)), 2)


class PanelTests(unittest.TestCase):
    def test_config_is_read_once_per_strategy(self):
        rows = [{"strategy_id": "a"}] * 50 + [{"strategy_id": "b"}] * 50
        calls = []
        with patch.object(gui_app, "_HAVE_STRATEGY_INTEL", True), \
                patch.object(gui_app, "list_strategy_manifests", lambda: rows), \
                patch.object(gui_app, "get_active_config",
                             lambda sid: calls.append(sid) or {"params": {"id": sid}}):
            out = gui_app._strategy_intelligence_payload()
        self.assertEqual(sorted(calls), ["a", "b"])
        self.assertEqual(out["active_configs"], {"a": {"id": "a"}, "b": {"id": "b"}})


class DailyRetentionTests(unittest.TestCase):
    def run_retention(self, wallet_days=0, trade_days=0, eng=None, **mock):
        with patch.object(dex_bot, "TRADE_RETENTION_DAYS", trade_days), \
                patch.object(dex_bot, "WALLET_RETENTION_DAYS", wallet_days), \
                patch.object(dex_bot.trade_retention, "prune_configured"), \
                patch("ml.ml_base.copy_trading.prune_copy_history", return_value={}), \
                patch("ml.ml_base.wallet.prune_wallet_snapshots", **mock) as prune:
            worker = dex_bot.daily_retention(eng)
            if worker is not None:
                worker.join(10)
        return prune

    def test_wallet_cleanup_off_when_zero(self):
        self.run_retention(0).assert_not_called()

    def test_deletes_old_history_including_signal_rows(self):
        prune = self.run_retention(2, return_value={"deleted_rows": 0, "deleted_changes": 0})
        prune.assert_called_once_with(2 * 86400, apply=True, keep_signal_rows=False,
                                      batch_size=10, pause_sec=0.5)

    def test_wallet_cleanup_runs_off_the_trading_thread(self):
        seen = []
        self.run_retention(2, side_effect=lambda *a, **k: seen.append(threading.current_thread())
                           or {"deleted_rows": 0, "deleted_changes": 0})
        self.assertEqual(len(seen), 1)
        self.assertIsNot(seen[0], threading.main_thread())

    def test_wallet_failure_does_not_stop_the_bot(self):
        self.run_retention(2, side_effect=RuntimeError("db locked"))

    def test_paper_history_is_pruned_when_enabled(self):
        eng = MagicMock()
        self.run_retention(0, trade_days=30, eng=eng)
        eng.prune_paper_history.assert_called_once_with(30)

    def test_paper_failure_does_not_starve_wallet_cleanup(self):
        eng = MagicMock()
        eng.prune_paper_history.side_effect = RuntimeError("ledger busy")
        prune = self.run_retention(2, trade_days=30, eng=eng,
                                   return_value={"deleted_rows": 0, "deleted_changes": 0})
        prune.assert_called_once()

    def test_wallet_cleanup_is_on_by_default(self):
        env = {k: v for k, v in os.environ.items() if k != "WALLET_RETENTION_DAYS"}
        out = subprocess.run([sys.executable, "-c", "import dex_bot; print(dex_bot.WALLET_RETENTION_DAYS)"],
                             env=env, capture_output=True, text=True, cwd=ROOT, timeout=60)
        self.assertEqual(out.stdout.strip().splitlines()[-1], "1.0", out.stderr[-300:])


if __name__ == "__main__":
    unittest.main()
