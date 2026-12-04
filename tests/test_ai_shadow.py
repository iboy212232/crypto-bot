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
        ]
        for p in self.patches:
            p.start()
        ai_advisor._verdicts.clear()
        ai_advisor._pending.clear()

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


if __name__ == "__main__":
    unittest.main()
