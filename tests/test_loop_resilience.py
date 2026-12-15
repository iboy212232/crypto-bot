import unittest
from unittest import mock

import dex_bot


class LoopResilienceTests(unittest.TestCase):
    def test_failing_position_does_not_block_next(self):
        e = dex_bot.Engine(persist=False)
        e.pos = {"a": {"pool": "P"}, "b": {"pool": "P"}}
        seen = []

        def manage(key, p):
            seen.append(key)
            if key == "a":
                raise RuntimeError("ledger")
        e._manage = manage
        e._manage_pool("P", {})
        self.assertEqual(seen, ["a", "b"])

    def test_loop_step_swallows_and_alarms(self):
        with mock.patch.object(dex_bot, "_notify") as n:
            dex_bot._loop_step("scan", lambda: 1 / 0)
            ran = []
            dex_bot._loop_step("tick", lambda: ran.append(1))
        self.assertEqual(ran, [1])
        self.assertEqual(n.call_count, 1)


if __name__ == "__main__":
    unittest.main()
