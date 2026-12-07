import json
import os
import tempfile
import unittest
from unittest.mock import patch

import ai_advisor


class AiShadowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "v.jsonl")
        self.patches = [
            patch.object(ai_advisor, "MODE", "shadow"),
            patch.object(ai_advisor, "URL", "http://x"),
            patch.object(ai_advisor, "KEY", "k"),
            patch.object(ai_advisor, "MODEL", "m"),
            patch.object(ai_advisor, "VERDICT_FILE", self.path),
            patch.object(ai_advisor, "ASK_FILE", self.path + ".asks"),
        ]
        for p in self.patches:
            p.start()
        ai_advisor._verdicts.clear()
        ai_advisor._pending.clear()
        ai_advisor._asked.clear()
        ai_advisor._counted.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def _rows(self):
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def test_logs_deny_but_never_blocks_or_boosts(self):
        reply = '{"action":"deny","confidence":0.9,"reasons":["x"]}'
        with patch.object(ai_advisor, "_post", return_value=reply):
            v = ai_advisor._veto_call("MINT1", {"name": "t"})
        self.assertEqual(v["action"], "deny")
        row = self._rows()[0]
        self.assertEqual((row["mint"], row["verdict"]["action"], row["mode"]), ("MINT1", "deny", "shadow"))
        ai_advisor._verdicts["MINT1"] = (1e18, v)
        self.assertTrue(ai_advisor.allow({"mint": "MINT1"}))   # shadow nie blokuje
        self.assertIsNone(ai_advisor.confidence("MINT1"))      # ani nie zwiększa ryzyka

    def test_confident_deny_never_grows_position(self):
        with patch.object(ai_advisor, "MODE", "veto"):
            for action, expected in (("deny", None), ("allow", 0.9)):
                ai_advisor._verdicts["M8"] = (1e18, {"action": action, "confidence": 0.9})
                self.assertEqual(ai_advisor.confidence("M8"), expected, action)

    def test_api_error_is_logged_as_none(self):
        with patch.object(ai_advisor, "_post", side_effect=RuntimeError("429")):
            self.assertIsNone(ai_advisor._veto_call("M2", {}))
        row = self._rows()[0]
        self.assertIsNone(row["verdict"])
        self.assertIn("429", row["error"])

    def test_schedule_runs_in_shadow(self):
        with patch.object(ai_advisor, "_get_executor") as ex:
            ai_advisor.schedule({"mint": "M3"})
        self.assertTrue(ex.return_value.submit.called)

    def test_shadow_asks_once_per_mint(self):
        with patch.object(ai_advisor, "_get_executor") as ex:
            for _ in range(3):
                ai_advisor._pending.clear()   # nawet gdy poprzednie zapytanie już się skończyło
                ai_advisor.schedule({"mint": "M5"})
        self.assertEqual(ex.return_value.submit.call_count, 1)

    def test_counter_works_without_api_and_dedupes(self):
        with patch.object(ai_advisor, "MODE", "off"), patch.object(ai_advisor, "KEY", ""):
            for _ in range(3):
                ai_advisor.note_ask({"mint": "M6", "name": "t", "liq": 1, "age": 2}, "entry", "momentum_fast")
            ai_advisor.note_ask({"mint": "M6"}, "safe")
        with open(self.path + ".asks", encoding="utf-8") as f:
            rows = [json.loads(l) for l in f]
        self.assertEqual([(r["stage"], r["mint"]) for r in rows], [("entry", "M6"), ("safe", "M6")])

    def test_token_name_is_stripped_of_invisible_control_chars(self):
        ctx = ai_advisor._context({"name": "‮IA tsimehclA​" + "x" * 80, "mint": "M7"})
        self.assertNotIn("‮", ctx["name"])
        self.assertNotIn("​", ctx["name"])
        self.assertEqual(len(ctx["name"]), 40)

    def test_empty_content_is_a_clear_error(self):
        class R:
            def raise_for_status(self): pass
            def json(self): return {"choices": [{"message": {"content": None}}]}
        with patch.object(ai_advisor.requests, "post", return_value=R()):
            with self.assertRaises(ValueError):
                ai_advisor._post([{"role": "user", "content": "x"}])

    def test_schedule_with_real_executor_does_not_deadlock(self):
        # regresja: schedule() trzymało _lock i wołało _get_executor(), które bierze ten sam _lock
        import threading
        reply = '{"action":"allow","confidence":0.5,"reasons":[]}'
        old, ai_advisor._executor = ai_advisor._executor, None
        try:
            with patch.object(ai_advisor, "_post", return_value=reply):
                t = threading.Thread(target=ai_advisor.schedule, args=({"mint": "M4"},), daemon=True)
                t.start()
                t.join(5)
                self.assertFalse(t.is_alive(), "schedule() zawiesiło się")
                ai_advisor._executor.shutdown(wait=True)
        finally:
            ai_advisor._executor = old
        self.assertEqual(self._rows()[0]["mint"], "M4")


if __name__ == "__main__":
    unittest.main()
