import json
import os
import tempfile
import unittest
from unittest.mock import patch

import shadow


def q(status="OK", impact=8.0):
    return {"status": status, "price_impact_pct": impact, "out_amount_raw": 123, "quote_age_ms": 40}


class ShadowTests(unittest.TestCase):
    def test_default_file_sits_next_to_state_file(self):
        # in the container only the state directory is on the volume
        with patch.dict(os.environ, {"DEX_STATE_FILE": os.path.join("data", "dex_state.json")}):
            os.environ.pop("DEX_SHADOW_FILE", None)
            self.assertEqual(shadow.default_file(), os.path.join("data", "dex_shadow.jsonl"))

    def test_build_row_gap(self):
        r = shadow.build_row("entry", "p1", "m", "arm", 0.02, 5.0, q(impact=8.0), ts=1.0)
        self.assertEqual(r["gap_pct"], -3.0)
        self.assertEqual((r["status"], r["out_amount"], r["kind"]), ("OK", 123, "entry"))

    def test_build_row_no_quote_records_error(self):
        r = shadow.build_row("entry", "p1", "m", "arm", 0.02, 5.0, None, error="timeout")
        self.assertEqual(r["status"], "ERROR")
        self.assertIsNone(r["gap_pct"])
        self.assertEqual(r["error"], "timeout")

    def test_no_route_has_no_gap(self):
        r = shadow.build_row("entry", "p1", "m", "arm", 0.02, 5.0, q("NO_ROUTE", None))
        self.assertIsNone(r["gap_pct"])

    def test_load_rows_skips_corrupt_line(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.jsonl")
            shadow.append_row({"a": 1}, path)
            with open(path, "a") as f:
                f.write("{broken\n")
            shadow.append_row({"a": 2}, path)
            self.assertEqual(shadow.load_rows(path), [{"a": 1}, {"a": 2}])

    def test_load_rows_missing_file(self):
        self.assertEqual(shadow.load_rows("nope-does-not-exist.jsonl"), [])

    def test_summarize_empty(self):
        s = shadow.summarize([])
        self.assertEqual((s["n"], s["no_route"], s["rate_limited"]), (0, 0, 0))
        self.assertIsNone(s["median_gap_pct"])
        self.assertIsNone(s["share_quote_worse"])

    def test_summarize_counts(self):
        rows = [
            shadow.build_row("entry", "1", "m", "a", 0.02, 5.0, q(impact=8.0)),   # worse
            shadow.build_row("entry", "2", "m", "a", 0.02, 5.0, q(impact=1.0)),   # better
            shadow.build_row("entry", "3", "m", "a", 0.02, 5.0, q("NO_ROUTE", None)),
            shadow.build_row("entry", "4", "m", "a", 0.02, 5.0, q("RATE_LIMITED", None)),
        ]
        s = shadow.summarize(rows)
        self.assertEqual((s["n"], s["no_route"], s["rate_limited"]), (4, 1, 1))
        self.assertEqual(s["share_quote_worse"], 0.5)
        self.assertEqual(s["median_gap_pct"], 0.5)  # gaps: -3 and +4


if __name__ == "__main__":
    unittest.main()
