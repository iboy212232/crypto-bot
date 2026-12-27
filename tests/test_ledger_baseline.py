"""Baseline report: correct numbers and no writes whatsoever to the sources."""

import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools import ledger_baseline

LEGACY = "ts,arm,name,mint,pnl_usd,pnl_pct,reason,hold_min\n"


class BaselineTests(unittest.TestCase):
    def test_counts_sums_and_sources_untouched(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            paper = root / "dex_trades.csv"
            paper.write_text(LEGACY + "1000,a,T,m,-1.5,-10,stop,1\n"
                             "id1,2000,a,T,m,,,,,,,2.0,5,target,1\n"
                             "broken,row\n", encoding="utf-8")
            live = root / "live.csv"
            live.write_text("ts,pnl_sol\n1,0.5\n2,x\n", encoding="utf-8")
            memory = root / "mem.jsonl"
            memory.write_text('{"a":1}\n{broken\n', encoding="utf-8")
            state = root / "state.json"
            state.write_text(json.dumps({"pos": {"p|a": {"real": True}}, "done": ["x"]}))
            ml = root / "ml.sqlite3"
            con = sqlite3.connect(ml)
            con.execute("CREATE TABLE decisions(ts REAL)")
            con.execute("CREATE TABLE decision_audits(created_at REAL)")
            con.execute("INSERT INTO decisions VALUES (5)")
            con.commit()
            con.close()
            files = sorted(root.iterdir())
            before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(ledger_baseline.main(
                    ["--paper", str(paper), "--live", str(live), "--memory", str(memory),
                     "--state", str(state), "--ml-db", str(ml)]), 0)
            report = json.loads(out.getvalue())

            self.assertEqual(report["paper"]["rows_legacy"], 1)
            self.assertEqual(report["paper"]["rows_canonical"], 1)
            self.assertEqual(report["paper"]["rows_rejected"], 1)
            self.assertEqual(report["paper"]["sum_pnl_usd"], 0.5)
            self.assertEqual(report["paper"]["sha256"], before[paper])
            self.assertEqual(report["live"]["sum_pnl_sol"], 0.5)
            self.assertEqual(report["live"]["rows_bad_pnl_sol"], 1)
            self.assertEqual(report["memory"]["lines_invalid"], 1)
            self.assertEqual(report["state"]["open_live"], 1)
            self.assertEqual(report["ml"]["decisions"], {"rows": 1, "newest_ts": 5.0})
            self.assertEqual({p: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
                             before)
            self.assertEqual(sorted(root.iterdir()), files)

    def test_missing_files_are_reported(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            missing = str(Path(tmp) / "none")
            out = io.StringIO()
            with redirect_stdout(out):
                ledger_baseline.main(["--paper", missing, "--live", missing,
                                      "--memory", missing, "--state", missing])
            report = json.loads(out.getvalue())
            self.assertFalse(any(section["exists"] for section in report.values()))
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
