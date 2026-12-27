"""Tools: the growth report (read-only) and the retention CLI."""

import hashlib
from pathlib import Path
import io
import json
import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from ml.ml_base.copy_trading import CopyWatchlist
from tests.test_wallet_dedupe import A, B, ROOT, T0, DedupeCase
from tools import wallet_growth_report, wallet_retention


class GrowthReportTests(DedupeCase):
    def setUp(self):
        super().setUp()
        with patch.dict("os.environ", {"WALLET_SNAPSHOT_DEDUPE": "false"}):
            for i in range(4):
                self.record(T0 + i * 600, {f"m{n}": 1 for n in range(50)}, address=A)
            self.record(T0 + 100, {"x": 1}, address=B)
            self.record(T0 + 700, {"x": 2}, address=B)
        watch = CopyWatchlist(db_path=self.db)
        watch.add(A, note="n")
        watch.set_enabled(A, True)

    def report(self):
        con = sqlite3.connect(Path(self.db).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            return wallet_growth_report.build_report(con, hours=1.0, now=T0 + 3000)
        finally:
            con.close()

    def test_per_wallet_numbers(self):
        report = self.report()
        first, second = report["wallets"]
        self.assertEqual((first["address"], first["snapshots"], first["holdings"],
                          first["duplicate_pct"], first["enabled"]), (A, 4, 50, 75.0, True))
        self.assertAlmostEqual(first["gb_per_day_after_dedupe"], first["gb_per_day"] / 4, places=4)
        self.assertGreater(first["share_of_bytes_pct"], 90)
        self.assertEqual((second["duplicate_pct"], second["on_watchlist"]), (0.0, False))
        self.assertIn(A, wallet_growth_report.render(report))

    def test_runs_from_stdin_and_never_writes(self):
        sqlite3.connect(self.db).execute("PRAGMA wal_checkpoint(TRUNCATE)").connection.close()
        before = hashlib.sha256(open(self.db, "rb").read()).hexdigest()
        source = (ROOT / "tools" / "wallet_growth_report.py").read_text(encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-", "--db", self.db, "--hours", "48", "--json"],
            input=source, capture_output=True, encoding="utf-8", timeout=60, cwd="/")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("wallets", json.loads(proc.stdout))
        self.assertEqual(hashlib.sha256(open(self.db, "rb").read()).hexdigest(), before)


class RetentionCliTests(DedupeCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = wallet_retention.main(list(args))
        return code, out.getvalue()

    def test_dry_run_by_default_then_apply(self):
        old = time.time() - 10 * 86400      # The CLI counts age from the current time
        for i in range(6):
            self.record(old + i, {"x": i})
        code, out = self.run_cli("--db", self.db, "--days", "1", "--pause-sec", "0")
        self.assertEqual((code, json.loads(out)["deleted_rows"], self.count()), (0, 0, 6))
        code, out = self.run_cli("--db", self.db, "--days", "1", "--apply", "--pause-sec", "0")
        self.assertEqual((code, json.loads(out)["deleted_rows"], self.count()), (0, 3, 3))

    def test_missing_database_is_not_created_and_bad_age_rejected(self):
        for args in (("--db", self.db + ".missing", "--days", "1"),
                     ("--db", self.db, "--days", "0")):
            if args[-1] == "0":
                self.record(T0, {"x": 1})
            with self.subTest(args=args), self.assertRaises(SystemExit), \
                    redirect_stderr(io.StringIO()):
                wallet_retention.main(list(args))
        self.assertFalse((ROOT / (self.db + ".missing")).exists())


if __name__ == "__main__":
    unittest.main()
