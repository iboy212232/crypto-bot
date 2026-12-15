import os
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import dex_bot
import shadow


class Adapter:
    def __init__(self, result=None, exc=None):
        self.result, self.exc, self.calls = result, exc, []

    def quote(self, i, o, amount, **kw):
        self.calls.append((i, o, amount))
        if self.exc:
            raise self.exc
        return self.result


class RecordTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "s.jsonl")

    def test_entry_quotes_sol_target(self):
        a = Adapter({"status": "OK", "price_impact_pct": 2.0, "out_amount_raw": 5, "quote_age_ms": 1})
        row = shadow.record_entry_quote(a, "p1", "mint", "arm", 0.02, 5.0, self.path)
        self.assertEqual(a.calls, [(shadow.SOL_MINT, "mint", 20_000_000)])
        self.assertEqual(row["gap_pct"], 3.0)
        self.assertEqual(len(shadow.load_rows(self.path)), 1)

    def test_quote_error_still_records_row(self):
        row = shadow.record_entry_quote(Adapter(exc=RuntimeError("boom")), "p1", "m", "a", 0.02, 5.0, self.path)
        self.assertEqual(row["status"], "ERROR")
        self.assertEqual(shadow.load_rows(self.path)[0]["error"], "boom")

    def test_unwritable_path_does_not_raise(self):
        a = Adapter({"status": "OK", "price_impact_pct": 1.0})
        self.assertIsNone(shadow.record_entry_quote(a, "p", "m", "a", 0.02, 1.0, os.path.join(self.path, "x", "y")))


class EngineHookTests(unittest.TestCase):
    def engine(self):
        e = dex_bot.Engine.__new__(dex_bot.Engine)
        e._copy_quote_client = None
        e._jup_adapter_lock = threading.Lock()
        return e

    def test_disabled_makes_no_call(self):
        with patch.object(dex_bot, "SHADOW_ENABLED", False), \
                patch.object(shadow, "record_entry_quote") as rec:
            self.engine()._shadow_entry({"position_id": "p", "mint": "m", "arm": "a", "sol_target": 0.02}, 0.05)
            rec.assert_not_called()

    def test_thread_start_failure_does_not_reach_caller(self):
        with patch.object(dex_bot, "SHADOW_ENABLED", True), \
                patch.object(threading, "Thread", side_effect=RuntimeError("no threads")):
            self.engine()._shadow_entry({"position_id": "p", "mint": "m", "arm": "a", "sol_target": 0.02}, 0.05)

    def test_enabled_calls_record_with_sol_target(self):
        with patch.object(dex_bot, "SHADOW_ENABLED", True), \
                patch.object(dex_bot, "JupiterQuoteAdapter", MagicMock()), \
                patch.object(shadow, "record_entry_quote") as rec:
            e = self.engine()
            e._shadow_entry({"position_id": "p", "mint": "m", "arm": "a", "sol_target": 0.02}, 0.05)
            for t in threading.enumerate():
                if t.name == "shadow-entry":
                    t.join(2)
            args = rec.call_args[0]
            self.assertEqual(args[1:6], ("p", "m", "a", 0.02, 5.0))


if __name__ == "__main__":
    unittest.main()
