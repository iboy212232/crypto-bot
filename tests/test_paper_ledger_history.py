"""PAPER history in the ledger: CSV import, reading in the CSV shape, retention with an archive."""

import gzip
import json

from pathlib import Path

from tests.ledger_helpers import LedgerTestCase, confirmed, closed, intent, live, position


def legacy_row(ts, name="A", pnl_pct="-15", reason="stop", entry_ts=""):
    return {"ts": str(ts), "arm": "momentum_fast", "name": name, "mint": f"mint-{name}",
            "pool": "", "entry_ts": entry_ts, "entry_price": "", "exit_price": "",
            "qty": "", "usd": "20", "pnl_usd": "-3", "pnl_pct": pnl_pct,
            "reason": reason, "hold_min": "5.0"}


class ImportTests(LedgerTestCase):
    def test_import_is_idempotent(self):
        rows = [legacy_row(1000, "A"), legacy_row(2000, "B", entry_ts="1900")]
        first = self.repo.import_legacy_paper(rows, [1, 2], "dex_trades.csv", "sha")
        self.assertEqual((first["imported"], first["already_present"]), (2, 0))
        again = self.repo.import_legacy_paper(rows, [1, 2], "dex_trades.csv", "sha")
        self.assertEqual((again["imported"], again["already_present"]), (0, 2))
        self.assertEqual(self.count("trades"), 2)
        self.assertEqual(self.count("position_journal"), 2)

    def test_rejected_rows_are_counted_and_not_written(self):
        result = self.repo.import_legacy_paper([legacy_row(0, "bad")], [1], "f.csv", "sha",
                                               rows_rejected=2)
        self.assertEqual((result["imported"], result["rejected"]), (0, 3))
        self.assertEqual(self.count("trades"), 0)

    def test_history_rows_keep_csv_shape_and_order(self):
        self.repo.import_legacy_paper([legacy_row(2000, "B"), legacy_row(1000, "A")],
                                      [1, 2], "f.csv", "sha")
        history = self.repo.history_rows("PAPER")
        self.assertEqual([h["name"] for h in history], ["A", "B"])
        self.assertEqual(history[0]["ts"], 1000)
        self.assertEqual(history[0]["pnl_pct"], -15.0)
        self.assertIsNone(history[0]["entry_price"])          # missing in the source = None, not 0
        for key in ("arm", "mint", "pnl_usd", "reason", "hold_min", "usd"):
            self.assertIn(key, history[0])


class PruneTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        self.archive = self.dir / "archive"

    def old_trade(self, pid, exit_ts):
        return self.trade(pid, exit_ts=exit_ts)

    def test_dry_run_changes_nothing(self):
        self.old_trade("p-old", 100.0)
        self.trade("p-new", exit_ts=10_000.0)
        self.repo.history_rows("PAPER")
        before = self.count("trades")
        report = self.repo.prune_paper(5_000.0, self.archive, apply=False)
        self.assertEqual((report["selected"], report["applied"]), (1, False))
        self.assertEqual(self.count("trades"), before)
        self.assertFalse(self.archive.exists())

    def test_apply_archives_then_deletes_only_old_paper_rows(self):
        self.old_trade("p-old", 100.0)
        self.trade("p-new", exit_ts=10_000.0)
        report = self.repo.prune_paper(5_000.0, self.archive, apply=True)
        self.assertTrue(report["applied"])
        self.assertEqual(report["deleted"], 1)
        with gzip.open(report["archive"], "rt", encoding="utf-8") as fh:
            tables = [json.loads(line)["table"] for line in fh]
        self.assertIn("trades", tables)
        self.assertIn("position_journal", tables)
        self.assertEqual([h["position_id"] for h in self.repo.history_rows("PAPER")],
                         ["p-new"])
        self.assertEqual(self.count("position_journal"), 1)

    def test_retention_preserves_realized_pnl_across_restart(self):
        self.trade("old-loss", exit_ts=100.0, pnl_usd=-20.25)
        self.trade("recent-gain", exit_ts=10_000.0, pnl_usd=5.0)
        self.assertAlmostEqual(self.repo.paper_realized_pnl(), -15.25)

        self.repo.prune_paper(5_000.0, self.archive, apply=True)
        self.repo.prune_paper(5_000.0, self.archive, apply=True)
        with self.reader() as reader:
            self.assertAlmostEqual(reader.paper_realized_pnl(), -15.25)
            self.assertEqual(len(reader.history_rows()), 1)
        self.restart()
        self.assertAlmostEqual(self.repo.paper_realized_pnl(), -15.25)

        self.repo.prune_paper(1e12, self.archive, apply=True, reset_pnl=True)
        self.assertEqual(self.repo.paper_realized_pnl(), 0.0)

    def test_undelivered_outbox_event_is_archived_with_its_trade(self):
        self.old_trade("p-old", 100.0)
        report = self.repo.prune_paper(5_000.0, self.archive, apply=True)
        self.assertEqual(report["deleted"], 1)
        with gzip.open(report["archive"], "rt", encoding="utf-8") as fh:
            tables = [json.loads(line)["table"] for line in fh]
        self.assertIn("ledger_outbox", tables)
        self.assertEqual(self.count("ledger_outbox"), 0)

    def test_live_trades_are_never_pruned(self):
        self.repo.open_position(live("L1"))
        self.repo.prepare_execution("L1", intent("L1-buy"))
        self.repo.update_execution("L1-buy", confirmed("L1-buy", token_amount=1000))
        self.repo.mark_closing("L1")
        self.repo.prepare_execution("L1", intent("L1-sell", "SELL"))
        self.repo.update_execution("L1-sell", confirmed("L1-sell", sol_lamports=60_000_000))
        self.repo.close_position(closed("L1", exit_ts=100.0))
        report = self.repo.prune_paper(5_000.0, self.archive, apply=True)
        self.assertEqual(report["selected"], 0)
        self.assertEqual(self.count("trades"), 1)


class ParkedImportTests(LedgerTestCase):
    def test_parked_records_import_once_and_keep_their_own_numbers(self):
        import tempfile
        from tools.import_paper_csv import PARKED_ORDINAL_BASE, load_parked
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        parked = Path(tmp.name) / "dex_trades.csv.unwritten.jsonl"
        parked.write_text(
            json.dumps({"error": "x", "row": legacy_row(3000, "P", pnl_pct="5")}) + "\n"
            + "not json\n"
            + json.dumps({"error": "y", "row": legacy_row(4000, "Q", pnl_pct="6")}) + "\n",
            encoding="utf-8")
        rows, ordinals, rejected = load_parked(parked)
        self.assertEqual((len(rows), rejected), (2, 1))
        self.assertEqual(ordinals, [PARKED_ORDINAL_BASE, PARKED_ORDINAL_BASE + 2])
        self.repo.import_legacy_paper(rows, ordinals, str(parked), "sha", rows_rejected=rejected)
        again = self.repo.import_legacy_paper(rows, ordinals, str(parked), "sha")
        self.assertEqual(again["already_present"], 2)
        self.assertEqual([h["name"] for h in self.repo.history_rows("PAPER")], ["P", "Q"])
