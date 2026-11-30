"""Historia PAPER: odczyt tolerancyjny, Engine._load, zapis, panel i /api/trades.

Wszystkie testy działają na plikach tymczasowych. Prawdziwy dex_trades.csv
i stan bota nie są otwierane.
"""

import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dex_bot
import paper_trades
from gui import app
from paper_trades import LEGACY_PAPER_TRADE_FIELDS, PAPER_TRADE_FIELDS, load_paper_trades

LEGACY_ROW = ["{ts}", "{arm}", "{name}", "{mint}", "{pnl_usd}", "{pnl_pct}", "{reason}", "{hold_min}"]


def canonical(ts, arm="momentum_fast", pnl_pct="10.0", pnl_usd="5.0", reason="target", trade_id=None):
    row = {name: "" for name in PAPER_TRADE_FIELDS}
    row.update(trade_id=trade_id or f"id-{ts}", ts=str(ts), arm=arm, name=f"TOK{ts}",
               mint=f"mint{ts}", pool=f"pool{ts}", entry_ts=str(ts - 100),
               entry_price="1.0", exit_price="1.1", qty="10", usd="10",
               pnl_usd=pnl_usd, pnl_pct=pnl_pct, reason=reason, hold_min="5.0")
    return [row[name] for name in PAPER_TRADE_FIELDS]


def legacy(ts, arm="momentum_fast", pnl_pct="-20.4", pnl_usd="-17.8", reason="stop"):
    return [str(ts), arm, f"LEG{ts}", f"legmint{ts}", pnl_usd, pnl_pct, reason, "5.0"]


class HistoryTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "dex_trades.csv"

    def write(self, header, rows):
        with open(self.path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        return self.path


class LoaderTests(HistoryTestCase):
    def test_legacy_only_file(self):
        self.write(LEGACY_PAPER_TRADE_FIELDS, [legacy(1000), legacy(1001)])
        res = load_paper_trades(self.path)
        self.assertEqual(len(res.rows), 2)
        self.assertEqual(res.legacy_count, 2)
        self.assertEqual(res.errors, [])
        self.assertEqual(res.rows[0]["ts"], "1000")
        self.assertEqual(res.rows[0]["trade_id"], "")

    def test_canonical_only_file(self):
        self.write(PAPER_TRADE_FIELDS, [canonical(2000), canonical(2001)])
        res = load_paper_trades(self.path)
        self.assertEqual((res.canonical_count, res.legacy_count), (2, 0))
        self.assertEqual(res.rows[1]["trade_id"], "id-2001")

    def test_mixed_file_reads_both_formats_by_column_count(self):
        self.write(LEGACY_PAPER_TRADE_FIELDS, [legacy(1000), canonical(2000), legacy(1001), canonical(2001)])
        res = load_paper_trades(self.path)
        self.assertEqual([r["ts"] for r in res.rows], ["1000", "2000", "1001", "2001"])
        self.assertEqual((res.legacy_count, res.canonical_count), (2, 2))
        self.assertEqual(res.errors, [])
        self.assertEqual(res.rows[1]["name"], "TOK2000")

    def test_bad_row_between_valid_rows_keeps_neighbours(self):
        bad = canonical(2000)
        bad[PAPER_TRADE_FIELDS.index("ts")] = "not-a-number"
        self.write(LEGACY_PAPER_TRADE_FIELDS,
                   [legacy(1000), bad, legacy(1001), ["short", "row"], canonical(2001)])
        res = load_paper_trades(self.path)
        self.assertEqual([r["ts"] for r in res.rows], ["1000", "1001", "2001"])
        self.assertEqual(len(res.errors), 2)
        self.assertIn("wiersz 3", res.errors[0])   # numer linii w pliku
        self.assertIn("wiersz 5", res.errors[1])
        self.assertEqual(res.ordinals, [1, 3, 5])   # id zachowane mimo błędów

    def test_missing_optional_hold_min_is_accepted(self):
        row = ["1000", "a", "tok", "mint1", "1", "2", "target", ""]
        self.write(LEGACY_PAPER_TRADE_FIELDS, [row])
        res = load_paper_trades(self.path)
        self.assertEqual(len(res.rows), 1)
        self.assertEqual(res.errors, [])

    def test_zero_timestamp_is_rejected(self):
        self.write(PAPER_TRADE_FIELDS, [canonical(0)])
        res = load_paper_trades(self.path)
        self.assertEqual(res.rows, [])
        self.assertIn("ts", res.errors[0])

    def test_unknown_header_returns_nothing_and_reports(self):
        self.write(["a", "b"], [["1", "2"]])
        res = load_paper_trades(self.path)
        self.assertEqual(res.rows, [])
        self.assertIn("nieobsługiwany nagłówek", res.errors[0])

    def test_missing_file_is_empty_without_error(self):
        res = load_paper_trades(self.dir / "nope.csv")
        self.assertEqual((res.rows, res.errors), ([], []))

    def test_blank_lines_are_not_counted_as_rows(self):
        with open(self.path, "w", newline="", encoding="utf-8") as fh:
            fh.write(",".join(LEGACY_PAPER_TRADE_FIELDS) + "\n")
            fh.write(",".join(map(str, legacy(1000))) + "\n\n")
            fh.write(",".join(map(str, legacy(1001))) + "\n")
        res = load_paper_trades(self.path)
        self.assertEqual(res.ordinals, [1, 2])


class EngineLoadAndWriteTests(HistoryTestCase):
    def engine(self):
        patches = [
            patch.object(dex_bot, "TRADES_FILE", str(self.path)),
            patch.object(dex_bot, "STATE_FILE", str(self.dir / "no_state.json")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return dex_bot.Engine(persist=True)

    def test_reload_keeps_all_valid_rows_after_bad_one(self):
        bad = canonical(2000)
        bad[PAPER_TRADE_FIELDS.index("pnl_pct")] = "x"
        self.write(LEGACY_PAPER_TRADE_FIELDS,
                   [legacy(1000), canonical(1500), bad, canonical(2001)])
        eng = self.engine()
        self.assertEqual([t["ts"] for t in eng.trades], ["1000", "1500", "2001"])
        self.assertTrue(all(isinstance(t["pnl_pct"], float) for t in eng.trades))
        self.assertEqual(eng.trades[1]["pnl_usd"], 5.0)

    def test_reload_of_legacy_file_keeps_old_behaviour(self):
        self.write(LEGACY_PAPER_TRADE_FIELDS, [legacy(1000, pnl_pct="-20.4")])
        eng = self.engine()
        self.assertEqual(len(eng.trades), 1)
        self.assertEqual(eng.trades[0]["pnl_pct"], -20.4)

    def test_write_trade_appends_canonical_row_to_canonical_file(self):
        self.write(PAPER_TRADE_FIELDS, [canonical(2000)])
        eng = self.engine()
        row = dict(zip(PAPER_TRADE_FIELDS, canonical(3000)))
        eng._write_trade(row)
        with open(self.path, newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0], list(PAPER_TRADE_FIELDS))
        self.assertEqual(rows[-1][PAPER_TRADE_FIELDS.index("ts")], "3000")
        self.assertTrue(all(len(r) == 15 for r in rows))
        self.assertFalse(Path(f"{self.path}.unwritten.jsonl").exists())

    def test_write_trade_on_legacy_file_parks_row_instead_of_losing_it(self):
        self.write(LEGACY_PAPER_TRADE_FIELDS, [legacy(1000)])
        before = self.path.read_bytes()
        eng = self.engine()
        row = dict(zip(PAPER_TRADE_FIELDS, canonical(3000)))
        with self.assertLogs(dex_bot.log, level="ERROR"):
            eng._write_trade(row)
        self.assertEqual(self.path.read_bytes(), before)   # plik nietknięty
        parked = [json.loads(l) for l in Path(f"{self.path}.unwritten.jsonl").read_text().splitlines()]
        self.assertEqual(parked[0]["row"]["ts"], "3000")
        self.assertIn("nieobsługiwany nagłówek", parked[0]["error"])
        self.assertEqual(eng.trades[-1]["ts"], "3000")     # w pamięci bota


class PanelTests(HistoryTestCase):
    def patch_panel(self):
        for p in (patch.object(app, "TRADES_FILE", str(self.path)),
                  patch.object(app, "STATE_FILE", str(self.dir / "no_state.json")),
                  patch.object(app, "LIVE_TRADES_FILE", str(self.dir / "no_live.csv")),
                  patch.object(app, "MEMORY_FILE", str(self.dir / "no_memory.json"))):
            p.start()
            self.addCleanup(p.stop)

    def test_snapshot_timestamps_stats_and_invalid_count(self):
        bad = canonical(2500)
        bad[PAPER_TRADE_FIELDS.index("pnl_usd")] = "oops"
        self.write(LEGACY_PAPER_TRADE_FIELDS,
                   [legacy(1000, pnl_pct="-20.4", pnl_usd="-10"), canonical(2000, pnl_pct="10", pnl_usd="5"),
                    bad, canonical(3000, pnl_pct="2", pnl_usd="1")])
        self.patch_panel()
        snap = app.snapshot()
        paper = snap["paper"]
        self.assertEqual(paper["n"], 3)
        self.assertEqual(paper["invalid_rows"], 1)
        self.assertEqual([t["ts"] for t in paper["trades"]], [3000.0, 2000.0, 1000.0])
        self.assertTrue(all(t["time"] for t in paper["trades"]))   # żadnego ts=0
        self.assertEqual(paper["pnl_usd"], -4.0)                  # -10 + 5 + 1
        self.assertAlmostEqual(paper["win"], 66.7, places=1)     # 2 z 3 dodatnie

    def test_history_api_sorts_newest_first_before_paging(self):
        # Plik zapisany od najstarszego: dawniej strona 1 zawierała najstarsze.
        self.write(LEGACY_PAPER_TRADE_FIELDS,
                   [legacy(1000), canonical(2000), legacy(1500), canonical(3000), canonical(2500)])
        self.patch_panel()
        page1 = app._trade_history_payload({"limit": "2", "offset": "0"})
        self.assertEqual([t["exit_time"] for t in page1["trades"]], ["3000", "2500"])
        page2 = app._trade_history_payload({"limit": "2", "offset": "2"})
        self.assertEqual([t["exit_time"] for t in page2["trades"]], ["2000", "1500"])
        self.assertEqual(page1["pagination"]["total"], 5)
        self.assertEqual(page1["totals"]["count"], 5)
        self.assertEqual(page1["invalid_rows"], 0)
        for key in ("available", "mode", "filters", "pagination", "trades", "totals"):
            self.assertIn(key, page1)                             # kompatybilność kształtu

    def test_history_api_keeps_stable_order_for_equal_timestamps(self):
        self.write(PAPER_TRADE_FIELDS, [canonical(2000, arm="a"), canonical(2000, arm="b")])
        self.patch_panel()
        res = app._trade_history_payload({"limit": "10"})
        self.assertEqual([t["arm"] for t in res["trades"]], ["a", "b"])

    def test_chart_resolves_legacy_row_by_ordinal(self):
        bad = canonical(2000)
        bad[PAPER_TRADE_FIELDS.index("ts")] = "bad"
        self.write(LEGACY_PAPER_TRADE_FIELDS, [legacy(1000), bad, legacy(1001)])
        self.patch_panel()
        with patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": False, "error": "none"}):
            payload = app._trade_chart_payload(trade_id=3, mode="paper")
        self.assertTrue(payload["available"])
        self.assertEqual(payload["trade"]["mint"], "legmint1001")


if __name__ == "__main__":
    unittest.main()
