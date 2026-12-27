import csv
import os
import tempfile
import unittest
from pathlib import Path

import trade_retention
from paper_trades import PAPER_TRADE_FIELDS

NOW = 1_800_000_000.0
DAY = 86400.0
CANON = list(PAPER_TRADE_FIELDS)


def canonical(ts, name="t"):
    row = {k: "" for k in PAPER_TRADE_FIELDS}
    row.update(ts=str(int(ts)), name=name, arm="momentum_fast", pnl_usd="1.0")
    return [row[k] for k in PAPER_TRADE_FIELDS]


def legacy(ts, name="old"):
    return [str(int(ts)), "momentum_fast", name, "mint", "1.0", "1.0", "tp", "5.0"]


class TradeRetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "dex_trades.csv"

    def write(self, rows, header=CANON):
        with open(self.path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)

    def read(self):
        with open(self.path, newline="", encoding="utf-8") as fh:
            return list(csv.reader(fh))

    def test_parse_days_accepts_empty_zero_and_positive(self):
        self.assertEqual(trade_retention.parse_retention_days(""), 0.0)
        self.assertEqual(trade_retention.parse_retention_days(None), 0.0)
        self.assertEqual(trade_retention.parse_retention_days("30"), 30.0)
        self.assertEqual(trade_retention.parse_retention_days(" 0.5 "), 0.5)

    def test_parse_days_rejects_negative_and_garbage(self):
        for bad in ("-1", "abc", "nan"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                trade_retention.parse_retention_days(bad)

    def test_zero_days_is_a_noop(self):
        self.write([canonical(NOW - 999 * DAY)])
        before = self.read()
        report = trade_retention.prune_csv_by_ts(self.path, 0, now=NOW, apply=True)
        self.assertEqual((report["removed"], report["applied"]), (0, False))
        self.assertEqual(self.read(), before)

    def test_dry_run_changes_nothing_and_creates_no_backup(self):
        self.write([canonical(NOW - 40 * DAY), canonical(NOW - 1 * DAY)])
        before = self.read()
        report = trade_retention.prune_csv_by_ts(self.path, 30, now=NOW, apply=False)
        self.assertEqual((report["removed"], report["kept"], report["applied"]), (1, 1, False))
        self.assertIsNone(report["backup"])
        self.assertEqual(self.read(), before)
        self.assertEqual(os.listdir(self.tmp.name), ["dex_trades.csv"])

    def test_apply_removes_old_keeps_header_and_backs_up(self):
        new = canonical(NOW - 1 * DAY, "new")
        self.write([canonical(NOW - 40 * DAY, "old"), new])
        report = trade_retention.prune_csv_by_ts(self.path, 30, now=NOW, apply=True)
        self.assertTrue(report["applied"])
        self.assertTrue(os.path.isfile(report["backup"]))
        self.assertEqual(self.read(), [CANON, new])
        with open(report["backup"], newline="", encoding="utf-8") as fh:
            self.assertEqual(len(next(csv.reader(fh))), 15)

    def test_mixed_legacy_and_canonical_rows_keep_their_format(self):
        old_legacy = legacy(NOW - 60 * DAY)
        new_legacy = legacy(NOW - 2 * DAY, "fresh")
        new_canon = canonical(NOW - 3 * DAY, "canon")
        self.write([old_legacy, new_legacy, new_canon], header=CANON)
        trade_retention.prune_csv_by_ts(self.path, 30, now=NOW, apply=True)
        self.assertEqual(self.read(), [CANON, new_legacy, new_canon])

    def test_row_with_unreadable_ts_is_kept(self):
        bad = canonical(0)
        bad[1] = "non-number"
        self.write([bad, canonical(NOW - 90 * DAY)])
        report = trade_retention.prune_csv_by_ts(self.path, 30, now=NOW, apply=True)
        self.assertEqual((report["removed"], report["kept_unknown_ts"]), (1, 1))
        self.assertEqual(self.read()[1], bad)

    def test_nothing_to_remove_does_not_touch_file(self):
        self.write([canonical(NOW - 1 * DAY)])
        before = self.path.stat().st_mtime_ns
        report = trade_retention.prune_csv_by_ts(self.path, 30, now=NOW, apply=True)
        self.assertFalse(report["applied"])
        self.assertIsNone(report["backup"])
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_missing_file_is_empty_report(self):
        report = trade_retention.prune_csv_by_ts(self.path, 30, now=NOW, apply=True)
        self.assertEqual((report["rows_in"], report["error"]), (0, None))


if __name__ == "__main__":
    unittest.main()
