import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

from ml.ml_base.trade_repository import SqliteTradeRepository, initialize_ledger
from tests.ledger_helpers import ROOT, closed, position


def call(data_dir, expr="android_api.state(d)"):
    """A separate process, as in the app: gui.app remembers paths at import. No network."""
    code = ("import sys, android_api; d = sys.argv[1]; app = android_api._app(d); "
            "app.fetch_ohlcv = lambda **kw: {'candles': [], 'error': 'offline'}; "
            f"print({expr})")
    out = subprocess.run(
        [sys.executable, "-c", code, data_dir],
        cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout.splitlines()[-1])


def save(changes):
    return f"android_api.save(d, {json.dumps(changes)!r})"


class BotLogTest(unittest.TestCase):
    def test_log_reaches_file_when_screen_imported_the_bot_first(self):
        code = (
            "import sys, logging, android_entry, dex_bot\n"
            "dex_bot.main = lambda: dex_bot.log.info('bot tick')\n"
            "android_entry.run_bot(sys.argv[1])\n"
        )
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            subprocess.run([sys.executable, "-c", code, d], cwd=ROOT, check=True, timeout=60,
                           env=dict(os.environ), capture_output=True)
            with open(os.path.join(d, "bot.log"), encoding="utf-8") as fh:
                self.assertIn("bot tick", fh.read())


class AndroidApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        # empty .env: the dashboard will not copy the file from the repo here (it is not in the APK)
        open(os.path.join(self.dir, ".env"), "w").close()

    def test_start_uses_settings_saved_after_position_screen(self):
        with open(os.path.join(self.dir, "dex_state.json"), "w") as fh:
            json.dump({"pos": {"pool|arm": {"name": "AAA", "entry": 1.0,
                      "last_price": 1.1, "t0": time.time() - 60}}}, fh)
        code = """
import android_api, android_entry, json, sys
d = sys.argv[1]
android_api.state(d)
assert 'dex_bot' in sys.modules
assert json.loads(android_api.save(d, '{"trade_usd":"12.5"}'))["ok"]
android_api.model_mode(d, 'shadow')
bot = android_entry._engine()
assert bot.TRADE_USD == 12.5 and bot.ML_LEARNER_MODE == 'shadow'
assert bot.LIVE_MODE == 'quote'
"""
        proc = subprocess.run([sys.executable, "-c", code, self.dir], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_empty_phone(self):
        s = call(self.dir)
        self.assertEqual((s["trades"], s["positions"], s["today_n"]), ([], [], 0))

    def test_deposit_and_watch_validation(self):
        r = call(self.dir, "android_api.deposit(d, '12,5', 'test')")
        self.assertTrue(r["ok"], r)
        self.assertFalse(call(self.dir, "android_api.deposit(d, '-1', '')")["ok"])
        self.assertFalse(call(self.dir, "android_api.watch_add(d, 'x' * 88, 'key')")["ok"])
        self.assertEqual(call(self.dir, "android_api.watch_list(d)")["wallets"], [])

    def test_native_switches_and_copy(self):
        def switch(data):
            return call(self.dir, f"android_api.save_switches(d, {json.dumps(data)!r})")
        self.assertFalse(switch({"LIVE_MODE": "live"})["ok"])
        self.assertFalse(switch({"adaptive": "false"})["ok"])
        self.assertTrue(switch({"adaptive": False, "use_buy_flow": False})["ok"])
        config = call(self.dir, "android_api.config(d)")
        self.assertFalse(config["use_buy_flow"])
        self.assertFalse(config["adaptive"])
        self.assertTrue(config["use_momentum_fast"])
        stats = call(self.dir, "android_api.copy_stats(d)")
        self.assertTrue(stats["available"])
        self.assertIsNone(stats["status"])

    def test_webui_filters_round_trip(self):
        import android_settings
        initial = call(self.dir, "android_api.config(d)")
        self.assertTrue(all(initial["block_" + flag] for flag in android_settings.RUG_FLAGS))
        self.assertFalse(call(self.dir, save({"block_top10": "false"}))["ok"])
        self.assertTrue(call(self.dir, save({"block_top10": False, "adaptive": False}))["ok"])
        current = call(self.dir, "android_api.config(d)")
        self.assertFalse(current["adaptive"])
        self.assertFalse(current["block_top10"])
        self.assertTrue(current["block_lp_unlocked"])
        self.assertTrue(call(self.dir, save({"block_top10": True}))["ok"])
        restored = call(self.dir, "android_api.config(d)")
        self.assertTrue(restored["block_top10"])
        self.assertFalse(restored["adaptive"])

    def test_setup_saves_and_never_returns_secrets(self):
        self.assertFalse(call(self.dir, "android_api.config(d)")["configured"])
        r = call(self.dir, save({"trade_usd": "12,5", "jupiter": "secret-key"}))
        self.assertTrue(r["ok"], r)
        c = call(self.dir, "android_api.config(d)")
        self.assertEqual((c["configured"], c["trade_usd"], c["keys"]["jupiter"], c["own_rpc"]), (True, "12.5", True, False))
        self.assertNotIn("secret-key", json.dumps(c))
        with open(os.path.join(self.dir, ".env"), encoding="utf-8") as fh:
            self.assertIn("LIVE_MODE=quote", fh.read())
        bad = call(self.dir, save({"min_liq": "abc"}))
        self.assertFalse(bad["ok"])

    def test_mobile_limits_persist_and_invalid_changes_do_not_overwrite(self):
        self.assertTrue(call(self.dir, save({"max_open_arm": "3", "max_age_h": "12"}))["ok"])
        self.assertFalse(call(self.dir, save({"max_open_arm": "0"}))["ok"])
        self.assertFalse(call(self.dir, save({"max_age_h": "2", "min_age": "180"}))["ok"])
        config = call(self.dir, "android_api.config(d)")
        self.assertEqual((config["max_open_arm"], config["max_age_h"]), ("3", "12"))

    def test_position_and_trade_reach_the_screens(self):
        now = time.time()
        with open(os.path.join(self.dir, "dex_state.json"), "w") as fh:
            json.dump({"pos": {"pool|arm": {"name": "AAA", "entry": 1.0, "last_price": 1.1, "t0": now - 60}}}, fh)
        ledger = os.path.join(self.dir, "trades.sqlite3")
        initialize_ledger(ledger)
        repo = SqliteTradeRepository(ledger)
        repo.open_position(position("p1", name="BBB", entry_ts=now - 30))
        repo.close_position(closed("p1", exit_ts=now, pnl_usd=2.1))
        repo.close()
        s = call(self.dir)
        self.assertEqual(s["positions"][0]["name"], "AAA")
        self.assertAlmostEqual(s["positions"][0]["pnl_pct"], 10.0)
        self.assertEqual((s["trades"][0]["name"], s["today_n"], s["today_wins"]), ("BBB", 1, 1))
        t = call(self.dir, f"android_api.trade(d, {s['trades'][0]['trade_id']!r})")
        self.assertEqual((t["name"], t["pnl_usd"], t["points"]), ("BBB", 2.1, []))


if __name__ == "__main__":
    unittest.main()
