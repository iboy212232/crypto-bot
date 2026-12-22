import re
import unittest
from pathlib import Path
from unittest import mock

import dex_bot
from settings_admin import notify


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

    def test_every_emitted_event_is_known_to_notify(self):
        root = Path(dex_bot.__file__).parent
        names = set()
        for file in (root / "dex_bot.py", *(root / "settings_admin").glob("*.py"), root / "gui" / "app.py"):
            names |= set(re.findall(r'(?:_notify|\bemit)\(\s*"(\w+)"', file.read_text(encoding="utf-8")))
        self.assertIn("loop_error", names)
        self.assertEqual(names - set(notify.EVENTS) - {"candidate"}, set())     # candidate: tylko Android


if __name__ == "__main__":
    unittest.main()
