"""copy_tick in its own thread: does not block, survives errors, has its own heartbeat."""

import threading
import unittest
from unittest.mock import MagicMock, patch

import dex_bot


class CopyThreadTests(unittest.TestCase):
    def test_slow_copy_tick_does_not_block_the_caller_or_the_main_heartbeat(self):
        entered, release = threading.Event(), threading.Event()
        eng = MagicMock()
        eng.copy_tick.side_effect = lambda: (entered.set(), release.wait(5))
        before = dex_bot.HEARTBEAT.last
        thread = dex_bot._start_copy_thread(eng, interval=60)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(2))                 # returned while copy_tick still runs
        self.assertTrue(thread.daemon)
        self.assertEqual(dex_bot.COPY_HEARTBEAT.stage, "copy")
        self.assertEqual(dex_bot.COPY_HEARTBEAT.thread_id, thread.ident)
        self.assertEqual(dex_bot.HEARTBEAT.last, before)  # copy must not hide a main-loop stall

    def test_exception_does_not_kill_the_thread(self):
        again = threading.Event()
        calls = []

        def copy_tick():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            again.set()
            threading.Event().wait()                     # park: no more calls

        eng = MagicMock()
        eng.copy_tick.side_effect = copy_tick
        with patch.object(dex_bot.time, "sleep"), self.assertLogs("dexbot", "ERROR"):
            dex_bot._start_copy_thread(eng, interval=0)
            self.assertTrue(again.wait(2))

    def test_idle_worker_is_not_a_stall_but_a_hung_one_is(self):
        t = [0.0]
        hb = dex_bot.Heartbeat(clock=lambda: t[0], idle="idle")
        t[0] = 1000.0
        self.assertFalse(hb.check())                     # waiting for the next interval
        with patch.object(dex_bot, "_notify"), self.assertLogs("dexbot", "WARNING") as logs:
            with hb.timed("copy"):
                t[0] += 181
                self.assertTrue(hb.check())
        self.assertIn("stage: copy", logs.output[0])


class AuthorizeFromAnotherThreadTests(unittest.TestCase):
    def test_positions_changing_during_risk_check_do_not_raise(self):
        engine = dex_bot.Engine(persist=False)

        class Mutating(dict):
            def get(self, *a):
                engine.pos[f"new{len(engine.pos)}"] = {}   # main loop opening a position
                return super().get(*a)

        engine.pos = {"a": Mutating(real=True), "b": Mutating(real=True)}
        engine.authorize_copy_trade({"amount_sol": 0.01, "token": "m"})


if __name__ == "__main__":
    unittest.main()
