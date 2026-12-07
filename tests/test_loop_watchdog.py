"""Main-loop heartbeat and stall watchdog (fake clock, no sleeping)."""

import unittest
from unittest.mock import patch

import dex_bot
from settings_admin import notify


class HeartbeatTests(unittest.TestCase):
    def setUp(self):
        self.t = 1000.0
        self.hb = dex_bot.Heartbeat(clock=lambda: self.t, stall_sec=180)

    def test_stall_warns_once_with_stage_stack_and_notification(self):
        with patch.object(dex_bot, "_notify") as sent, self.assertLogs("dexbot", "WARNING") as logs:
            with self.hb.timed("scan"):
                self.t += 181
                self.assertTrue(self.hb.check())
                self.assertFalse(self.hb.check())       # same stall: no repeat
        text = "\n".join(logs.output)
        self.assertIn("scan", text)
        self.assertIn("test_stall_warns_once", text)    # main thread stack
        sent.assert_called_once()
        self.assertEqual(sent.call_args[0][0], "bot_stalled")

    def test_progress_resets_and_next_stall_warns_again(self):
        with patch.object(dex_bot, "_notify") as sent, self.assertLogs("dexbot", "WARNING"):
            self.t += 179
            self.assertFalse(self.hb.check())
            self.hb.beat()
            self.t += 179
            self.assertFalse(self.hb.check())
            self.t += 2
            self.assertTrue(self.hb.check())
            self.hb.beat()
            self.t += 181
            self.assertTrue(self.hb.check())
        self.assertEqual(sent.call_count, 2)

    def test_timed_logs_duration_and_restores_outer_stage(self):
        with self.assertLogs("dexbot", "DEBUG") as logs:
            with self.hb.timed("tick"):
                with self.hb.timed("multi"):
                    self.t += 2.5
                self.assertEqual(self.hb.stage, "tick")
                with self.hb.timed("pulse"):
                    self.t += 0.1
        self.assertIn("INFO:dexbot:[czas] multi: 2.5 s", logs.output)
        self.assertIn("DEBUG:dexbot:[czas] pulse: 0.1 s", logs.output)
        self.assertIn("INFO:dexbot:[czas] tick: 2.6 s", logs.output)
        self.assertEqual(set(self.hb.done), {"tick", "multi", "pulse"})

    def test_stall_event_is_a_known_critical_notification(self):
        self.assertEqual(notify.EVENTS["bot_stalled"], (5, True))


if __name__ == "__main__":
    unittest.main()
