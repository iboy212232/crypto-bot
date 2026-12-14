"""Panel wznawia proces bota, gdy powinien działać."""

import json
import os
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from gui import app as gui_app
from settings_admin import notify


class Base(unittest.TestCase):
    """Stan w katalogu tymczasowym; żaden prawdziwy proces nie startuje."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.file = os.path.join(self.tmp, "bot_desired.json")
        for name, value in (("STATE_FILE", os.path.join(self.tmp, "dex_state.json")),
                            ("external_pids", Mock(return_value=[]))):
            patcher = patch.object(gui_app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.bot = gui_app.Bot()
        self.bot.start = Mock(return_value=(True, "uruchomiony"))
        self.bot.running = Mock(return_value=False)


class SupervisorTests(Base):
    def test_restarts_with_backoff_only_when_desired(self):
        self.bot.set_desired(False)
        self.assertFalse(self.bot.supervise(0))
        self.assertFalse(self.bot.supervise(1000))
        self.bot.start.assert_not_called()
        self.bot.set_desired(True)
        self.assertFalse(self.bot.supervise(0))
        self.assertFalse(self.bot.supervise(9))
        self.assertTrue(self.bot.supervise(10))
        now = 10
        for delay in (30, 60, 300, 300):
            self.assertFalse(self.bot.supervise(now))
            self.assertFalse(self.bot.supervise(now + delay - 1))
            self.assertTrue(self.bot.supervise(now + delay), delay)
            now += delay
        self.assertEqual(self.bot.start.call_count, 5)

    def test_failed_start_returns_false_and_backs_off(self):
        self.bot.start.return_value = (False, "nie mogę wystartować")
        self.bot.set_desired(True)
        self.bot.supervise(0)
        self.assertFalse(self.bot.supervise(10))
        self.bot.supervise(15)
        self.bot.supervise(44)
        self.assertEqual(self.bot.start.call_count, 1)
        self.bot.supervise(45)
        self.assertEqual(self.bot.start.call_count, 2)

    def test_desired_survives_new_instance(self):
        self.bot.set_desired(True)
        self.assertTrue(gui_app.Bot().desired())
        self.assertEqual(os.listdir(self.tmp), ["bot_desired.json"])
        self.bot.set_desired(False)
        self.assertFalse(gui_app.Bot().desired())

    def test_missing_or_corrupt_file_means_false(self):
        self.assertFalse(self.bot.desired())
        for content in (b"", b"{", b"[1]", b'"true"', b'{"desired": "yes"}', b"\xff\xfe"):
            with open(self.file, "wb") as fh:
                fh.write(content)
            self.assertFalse(self.bot.desired(), content)

    def test_write_failure_is_logged_not_raised(self):
        with patch.object(gui_app.os, "replace", side_effect=OSError("dysk pełny")):
            self.bot.set_desired(True)
        self.assertFalse(self.bot.desired())
        self.assertIn("dysk pełny", self.bot.logs[-1])

    def test_running_over_600s_resets_backoff(self):
        self.bot.set_desired(True)
        self.bot.supervise(0)
        self.assertTrue(self.bot.supervise(10))
        for now, running in ((15, False), (45, False)):        # druga próba po 30 s
            self.bot.running.return_value = running
            self.bot.supervise(now)
        self.bot.running.return_value = True
        self.bot.supervise(50)
        self.bot.supervise(651)
        self.bot.running.return_value = False
        self.assertFalse(self.bot.supervise(700))
        self.assertTrue(self.bot.supervise(710))               # znów 10 s

    def test_short_run_keeps_backoff(self):
        self.bot.set_desired(True)
        self.bot.supervise(0)
        self.bot.supervise(10)
        self.bot.running.return_value = True
        self.bot.supervise(15)
        self.bot.supervise(100)
        self.bot.running.return_value = False
        self.bot.supervise(105)
        self.assertFalse(self.bot.supervise(115))
        self.assertTrue(self.bot.supervise(135))

    def test_external_bot_is_not_duplicated(self):
        gui_app.external_pids.return_value = [1]
        self.bot.set_desired(True)
        for now in (0, 10, 1000):
            self.assertFalse(self.bot.supervise(now))
        self.bot.start.assert_not_called()

    def test_restart_stops_then_starts(self):
        calls = []
        self.bot.stop = lambda: calls.append("stop")
        self.bot.start = lambda: calls.append("start") or (True, "ok")
        self.assertEqual(self.bot.restart(), (True, "ok"))
        self.assertEqual(calls, ["stop", "start"])


class LoopTests(unittest.TestCase):
    def test_loop_survives_errors_and_notifies_after_restart(self):
        stop = Mock()
        stop.wait.side_effect = [False, False, False, True]
        with patch.object(gui_app, "BOT") as bot, \
                patch.object(notify, "emit", side_effect=RuntimeError("baza")) as emit:
            bot.supervise.side_effect = [RuntimeError("boom"), True, False]
            gui_app._supervise_loop(stop)
        self.assertEqual(bot.supervise.call_count, 3)
        emit.assert_called_once()
        self.assertEqual(emit.call_args.args[0], "bot_restarted")
        self.assertEqual(notify.EVENTS["bot_restarted"], (4, False))

    def test_main_stops_the_supervisor_before_the_bot(self):
        threads = lambda: [t for t in threading.enumerate() if t.name == "bot-supervisor"]
        with patch.dict("os.environ", {"GUI_AUTOSTART": "1"}), \
                patch.object(gui_app, "ThreadingHTTPServer"), \
                patch.object(gui_app, "BOT") as bot, \
                patch.object(gui_app.signal, "signal"):
            bot.start.return_value = (True, "started")
            bot.stop.side_effect = lambda: self.assertEqual(threads(), [])
            gui_app.main()
        bot.set_desired.assert_called_once_with(True)
        bot.stop.assert_called_once()


class HttpTests(Base):
    def post(self, path):
        request = object.__new__(gui_app.Handler)
        request.headers = {"Host": "localhost:8765", "X-GUI": "1"}
        request.client_address = ("127.0.0.1", 12345)
        request.path = path
        request._json = Mock()
        with patch.object(gui_app, "GUI_AUTH_TOKEN", ""), patch.object(gui_app, "BOT", self.bot):
            request.do_POST()
        return request._json.call_args.args[0]

    def test_start_sets_and_stop_clears_desired(self):
        self.assertTrue(self.post("/api/start")["ok"])
        self.assertTrue(self.bot.desired())
        self.assertFalse(self.post("/api/stop")["ok"])         # bot i tak nie działał
        self.assertFalse(self.bot.desired())

    def test_failed_start_still_sets_desired(self):
        self.bot.start.return_value = (False, "nie mogę wystartować")
        self.assertFalse(self.post("/api/start")["ok"])
        with open(self.file, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"desired": True})


if __name__ == "__main__":
    unittest.main()
