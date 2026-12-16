"""Przełączniki strategii z panelu: bot łapie je bez restartu, w LIVE tylko w stronę wyłączania."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dex_bot
import settings_admin as sa


class SwitchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        for p in (patch.dict(os.environ, {"SETTINGS_DB": str(Path(tmp.name) / "s.sqlite3")}),
                  patch.multiple(dex_bot, LIVE_MODE="quote", PAPER_ADAPTIVE_MODE=True,
                                 PAPER_DISABLED_ARMS={"a"}, _STARTUP_ADAPTIVE_MODE=True,
                                 _STARTUP_DISABLED_ARMS={"a"})):
            p.start()
            self.addCleanup(p.stop)

    def read(self):
        dex_bot.refresh_strategy_switches()
        return dex_bot.PAPER_ADAPTIVE_MODE, dex_bot.PAPER_DISABLED_ARMS

    def test_no_override_keeps_startup_values(self):
        self.assertEqual(self.read(), (True, {"a"}))

    def test_panel_wins_and_restore_brings_env_back(self):
        sa.update({"PAPER_ADAPTIVE_MODE": "false", "PAPER_DISABLED_ARMS": "b"}, "t")
        self.assertEqual(self.read(), (False, {"b"}))
        sa.clear("PAPER_ADAPTIVE_MODE", "t")
        sa.clear("PAPER_DISABLED_ARMS", "t")
        self.assertEqual(self.read(), (True, {"a"}))

    def test_live_can_only_tighten(self):
        sa.update({"PAPER_ADAPTIVE_MODE": "false", "PAPER_DISABLED_ARMS": "b"}, "t")
        with patch.object(dex_bot, "LIVE_MODE", "live"):
            self.assertEqual(self.read(), (True, {"a", "b"}))


if __name__ == "__main__":
    unittest.main()
