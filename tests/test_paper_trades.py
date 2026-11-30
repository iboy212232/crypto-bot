"""Stały kontrakt paper CSV i bezpieczna migracja dex_trades.csv.

Testy używają wyłącznie plików tymczasowych. Prawdziwy dex_trades.csv
i dex_live_trades.csv nie są nigdy otwierane do zapisu.
"""

import csv
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import dex_bot
import paper_trades
from paper_trades import (
    LEGACY_PAPER_TRADE_FIELDS,
    PAPER_TRADE_FIELDS,
    PaperTradeSchemaError,
    append_paper_trade,
    main,
    migrate_paper_trades,
)


def paper_row(**overrides):
    row = {
        "trade_id": "id-1", "ts": 1000, "arm": "momentum_fast", "name": "TOK",
        "mint": "mint-1", "pool": "pool-1", "entry_ts": 900,
        "entry_price": 1.0, "exit_price": 1.1, "qty": 10.0, "usd": 10.0,
        "pnl_usd": 1.0, "pnl_pct": 10.0, "reason": "target", "hold_min": 5.0,
    }
    row.update(overrides)
    return row


def legacy_row(**overrides):
    values = {
        "ts": "1000", "arm": "momentum_fast", "name": "TOK", "mint": "mint-1",
        "pnl_usd": "-17.8487", "pnl_pct": "-20.4", "reason": "stop", "hold_min": "5.0",
    }
    values.update(overrides)
    return values


def write_csv(path, fieldnames, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fieldnames))
        writer.writeheader()
        writer.writerows(rows)
    return path


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return reader.fieldnames, list(reader)


def backups(path):
    return sorted(Path(path).parent.glob(f"{Path(path).name}.bak.*"))


class PaperWriterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "dex_trades.csv"

    def test_new_file_has_exact_canonical_header(self):
        append_paper_trade(self.path, paper_row())
        header, rows = read_csv(self.path)
        self.assertEqual(header, list(PAPER_TRADE_FIELDS))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["trade_id"], "id-1")
        self.assertEqual(rows[0]["pool"], "pool-1")
        self.assertEqual(rows[0]["pnl_pct"], "10.0")

    def test_append_to_existing_file_keeps_header_and_meaning(self):
        append_paper_trade(self.path, paper_row())
        shuffled = dict(reversed(list(paper_row(trade_id="id-2", pool="pool-2").items())))
        append_paper_trade(self.path, shuffled)
        header, rows = read_csv(self.path)
        self.assertEqual(header, list(PAPER_TRADE_FIELDS))
        self.assertEqual([r["trade_id"] for r in rows], ["id-1", "id-2"])
        self.assertEqual([r["pool"] for r in rows], ["pool-1", "pool-2"])
        self.assertEqual([r["pnl_usd"] for r in rows], ["1.0", "1.0"])

    def test_writer_refuses_legacy_header_instead_of_shifting(self):
        write_csv(self.path, LEGACY_PAPER_TRADE_FIELDS, [legacy_row()])
        before = self.path.read_bytes()
        with self.assertRaises(PaperTradeSchemaError) as ctx:
            append_paper_trade(self.path, paper_row())
        self.assertIn("nieobsługiwany nagłówek", str(ctx.exception))
        self.assertEqual(self.path.read_bytes(), before)

    def test_missing_required_field_is_rejected_before_write(self):
        row = paper_row()
        del row["pnl_usd"]
        with self.assertRaises(PaperTradeSchemaError) as ctx:
            append_paper_trade(self.path, row)
        self.assertIn("brak wymaganych pól", str(ctx.exception))
        self.assertFalse(self.path.exists())

    def test_unknown_field_cannot_change_schema(self):
        append_paper_trade(self.path, paper_row())
        before = self.path.read_bytes()
        with self.assertRaises(PaperTradeSchemaError) as ctx:
            append_paper_trade(self.path, paper_row(surprise="x"))
        self.assertIn("nieznane pola", str(ctx.exception))
        self.assertEqual(self.path.read_bytes(), before)

    def test_optional_none_values_are_written_as_empty(self):
        append_paper_trade(self.path, paper_row(pool=None, entry_price=None, qty=None))
        _, rows = read_csv(self.path)
        self.assertEqual(rows[0]["pool"], "")
        self.assertEqual(rows[0]["entry_price"], "")
        self.assertEqual(rows[0]["qty"], "")

    def test_engine_write_trade_uses_canonical_appender(self):
        engine = SimpleNamespace(persist=True, trades=[])
        row = paper_row()
        with patch.object(dex_bot, "append_paper_trade", return_value=str(self.path)) as appender:
            dex_bot.Engine._write_trade(engine, row)
        appender.assert_called_once_with(dex_bot.TRADES_FILE, row)
        self.assertEqual(engine.trades, [row])

    def test_engine_without_persistence_does_not_write_file(self):
        engine = SimpleNamespace(persist=False, trades=[])
        with patch.object(dex_bot, "append_paper_trade") as appender:
            dex_bot.Engine._write_trade(engine, paper_row())
        appender.assert_not_called()
        self.assertEqual(len(engine.trades), 1)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "dex_trades.csv"
        write_csv(self.path, LEGACY_PAPER_TRADE_FIELDS,
                  [legacy_row(), legacy_row(ts="1001", reason="czas")])

    def test_legacy_header_is_recognised_with_explicit_defaults(self):
        report = migrate_paper_trades(self.path)
        self.assertEqual(report.status, "dry-run")
        self.assertEqual(report.source_header, LEGACY_PAPER_TRADE_FIELDS)
        self.assertEqual(report.rows_in, 2)
        self.assertEqual(report.rows_migrated, 2)
        self.assertEqual(report.rows_skipped, 0)
        self.assertEqual(report.errors, [])
        self.assertTrue(report.changed)

    def test_dry_run_is_default_and_creates_no_backup(self):
        before = self.path.read_bytes()
        report = migrate_paper_trades(self.path)
        self.assertEqual(report.status, "dry-run")
        self.assertEqual(report.backup_path, None)
        self.assertEqual(backups(self.path), [])
        self.assertEqual(self.path.read_bytes(), before)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["--file", str(self.path)]), 0)
        self.assertIn("status: dry-run", out.getvalue())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(backups(self.path), [])

    def test_apply_creates_backup_and_replaces_atomically(self):
        before = self.path.read_bytes()
        real_replace = os.replace
        with patch.object(paper_trades.os, "replace", wraps=real_replace) as replace:
            report = migrate_paper_trades(self.path, apply=True)
        self.assertEqual(report.status, "migrated")
        self.assertEqual(replace.call_count, 1)
        tmp_path, target = replace.call_args.args
        self.assertEqual(Path(tmp_path).parent, self.path.parent)
        self.assertEqual(str(target), str(self.path))
        self.assertEqual(list(Path(self.path).parent.glob("*.tmp")), [])

        backup = Path(report.backup_path)
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_bytes(), before)
        header, rows = read_csv(self.path)
        self.assertEqual(header, list(PAPER_TRADE_FIELDS))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["ts"], "1000")
        self.assertEqual(rows[0]["pnl_usd"], "-17.8487")
        self.assertEqual(rows[0]["reason"], "stop")
        self.assertEqual(rows[1]["reason"], "czas")
        for name in set(PAPER_TRADE_FIELDS) - set(LEGACY_PAPER_TRADE_FIELDS):
            self.assertEqual(rows[0][name], "", f"{name} must not be invented")

    def test_second_apply_is_idempotent(self):
        first = migrate_paper_trades(self.path, apply=True)
        after = self.path.read_bytes()
        second = migrate_paper_trades(self.path, apply=True)
        self.assertEqual(second.status, "already-current")
        self.assertEqual(second.rows_unchanged, 2)
        self.assertFalse(second.changed)
        self.assertEqual(second.backup_path, None)
        self.assertEqual(self.path.read_bytes(), after)
        self.assertEqual(len(backups(self.path)), 1)
        self.assertEqual(first.status, "migrated")

    def test_unsupported_header_aborts_without_touching_file(self):
        write_csv(self.path, ["a", "b", "c"], [{"a": "1", "b": "2", "c": "3"}])
        before = self.path.read_bytes()
        report = migrate_paper_trades(self.path, apply=True)
        self.assertEqual(report.status, "aborted")
        self.assertTrue(report.errors)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(backups(self.path), [])

    def test_broken_row_aborts_without_silent_shift(self):
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write("1002,momentum_fast,TOK,mint-1,-1.0\n")  # 5 zamiast 8 kolumn
        before = self.path.read_bytes()
        report = migrate_paper_trades(self.path, apply=True)
        self.assertEqual(report.status, "aborted")
        self.assertEqual(report.rows_migrated, 0)
        self.assertTrue(any("wiersz 4" in err for err in report.errors))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(backups(self.path), [])

    def _append_raw(self, values):
        with open(self.path, "a", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerow(values)

    def test_mixed_file_keeps_new_rows_unshifted(self):
        new = paper_row(trade_id="uuid-new", ts=2000, pool="")
        self._append_raw([new[name] for name in PAPER_TRADE_FIELDS])
        report = migrate_paper_trades(self.path, apply=True)
        self.assertEqual(report.status, "migrated")
        self.assertEqual(report.rows_migrated, 3)
        header, rows = read_csv(self.path)
        self.assertEqual(header, list(PAPER_TRADE_FIELDS))
        self.assertEqual([r["ts"] for r in rows], ["1000", "1001", "2000"])
        self.assertEqual(rows[2], {name: str(new[name]) for name in PAPER_TRADE_FIELDS})
        append_paper_trade(self.path, paper_row(trade_id="after"))
        self.assertEqual(read_csv(self.path)[1][-1]["trade_id"], "after")

    def test_mixed_row_in_unknown_order_aborts(self):
        new = paper_row()
        self._append_raw([new[name] for name in reversed(PAPER_TRADE_FIELDS)])
        before = self.path.read_bytes()
        report = migrate_paper_trades(self.path, apply=True)
        self.assertEqual(report.status, "aborted")
        self.assertEqual(self.path.read_bytes(), before)

    def test_apply_preserves_file_mode(self):
        os.chmod(self.path, 0o644)
        migrate_paper_trades(self.path, apply=True)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)

    def test_blank_lines_are_skipped_and_reported(self):
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write("\n")
        report = migrate_paper_trades(self.path, apply=True)
        self.assertEqual(report.status, "migrated")
        self.assertEqual(report.rows_skipped, 1)
        self.assertEqual(report.rows_migrated, 2)

    def test_cli_apply_flag_is_explicit(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--file", str(self.path), "--apply"])
        self.assertEqual(code, 0)
        self.assertIn("status: migrated", out.getvalue())
        self.assertEqual(len(backups(self.path)), 1)


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "dex_trades.csv"
        write_csv(self.path, LEGACY_PAPER_TRADE_FIELDS, [legacy_row()])

    def test_engine_reads_migrated_file_without_column_shift(self):
        migrate_paper_trades(self.path, apply=True)
        state = Path(self.tmp.name) / "dex_state.json"
        with patch.object(dex_bot, "TRADES_FILE", str(self.path)), \
             patch.object(dex_bot, "STATE_FILE", str(state)):
            engine = dex_bot.Engine(persist=True)
        self.assertEqual(len(engine.trades), 1)
        self.assertEqual(engine.trades[0]["ts"], "1000")
        self.assertEqual(engine.trades[0]["pnl_usd"], -17.8487)
        self.assertEqual(engine.trades[0]["pnl_pct"], -20.4)
        self.assertEqual(engine.trades[0]["arm"], "momentum_fast")

    def test_engine_still_reads_legacy_header_before_migration(self):
        state = Path(self.tmp.name) / "dex_state.json"
        with patch.object(dex_bot, "TRADES_FILE", str(self.path)), \
             patch.object(dex_bot, "STATE_FILE", str(state)):
            engine = dex_bot.Engine(persist=True)
        self.assertEqual(len(engine.trades), 1)
        self.assertEqual(engine.trades[0]["pnl_pct"], -20.4)

    def test_gui_history_and_chart_on_migrated_data(self):
        from gui import app

        migrate_paper_trades(self.path, apply=True)
        with patch.object(app, "TRADES_FILE", str(self.path)), \
             patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": True, "error": "offline"}):
            history = app._trade_history_payload({"mode": "paper"})
            chart = app._trade_chart_payload(trade_id=1, mode="paper")
            snapshot = app.paper_row(next(iter(app.read_csv(str(self.path)))))
        self.assertTrue(history["available"])
        self.assertEqual(history["totals"]["count"], 1)
        self.assertEqual(history["trades"][0]["trade_id"], 1)
        self.assertEqual(history["trades"][0]["arm"], "momentum_fast")
        self.assertEqual(history["trades"][0]["realized_pnl"], "-17.8487")
        self.assertEqual(history["trades"][0]["pool"], "")  # jawna reguła: brak danych = puste pole
        self.assertTrue(chart["available"])
        self.assertEqual(chart["trade"]["realized_pnl"], -17.8487)
        self.assertEqual(snapshot["pnl_usd"], -17.8487)
        self.assertIsNone(snapshot["trade_id"])

    def test_live_writer_is_not_connected_to_paper_schema(self):
        live_row = dict(ts=1000, arm="momentum_fast", name="TOK", mint="mint-1",
                        sol_in=0.05, sol_out=0.06, pnl_sol=0.01, reason="target",
                        sig="sig-1", router="jup", slippage_bps=100)
        live_path = Path(self.tmp.name) / "dex_live_trades.csv"
        with patch.object(dex_bot, "LIVE_TRADES_FILE", str(live_path)):
            dex_bot.Engine._write_live(object(), live_row)
            dex_bot.Engine._write_live(object(), live_row)
        with open(live_path, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            header = reader.fieldnames
            rows = list(reader)
        self.assertEqual(header, list(live_row))
        self.assertNotIn("trade_id", header)
        self.assertNotIn("pnl_usd", header)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["pnl_sol"], "0.01")


if __name__ == "__main__":
    unittest.main()
