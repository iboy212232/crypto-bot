"""PAPER history in the ledger: read at startup, write, dashboard and /api/trades.

Data comes in through a CSV import (as on the server) or through the engine. Every test
has its own temporary ledger (``use_temp_ledger``); the real history is not opened.
Parser CSV (``LoaderTests``) still handles the import.
"""

import csv
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import dex_bot
from gui import app
from paper_trades import LEGACY_PAPER_TRADE_FIELDS, PAPER_TRADE_FIELDS, load_paper_trades
from tests.ledger_helpers import confirmed, intent, live, use_temp_ledger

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
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "dex_trades.csv"
        self.ledger = use_temp_ledger(self)

    def write(self, header, rows):
        with open(self.path, "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows([header, *rows])
        return self.path

    def import_rows(self, header, rows):
        """Writes a CSV in the old format, parses it and imports it into the ledger (like the tool)."""
        with open(self.path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        loaded = load_paper_trades(self.path)
        repo = dex_bot.open_trade_ledger()
        return repo.import_legacy_paper(loaded.rows, loaded.ordinals, str(self.path), "sha",
                                        rows_rejected=len(loaded.errors))


class EngineStartupTests(HistoryTestCase):
    def test_paper_open_is_restored_and_reserves_cash_without_json(self):
        state = self.dir / "state.json"
        wallet = self.dir / "wallet.jsonl"
        pos = dict(arm="momentum_fast", name="TOK", mint="mint", pool="pool", ref=1.0,
                   entry=1.02, qty=9.0, usd=10.0, t0=1000.0, peak=1.1, liq0=5000.0,
                   paper_tp=0.25, real=False)
        with patch.multiple(dex_bot, STATE_FILE=str(state), WALLET_FILE=str(wallet), DEMO_START_USD=100):
            engine = dex_bot.Engine()
            self.assertTrue(engine._ledger_open_paper(pos))
            self.assertFalse(state.exists())
            restarted = dex_bot.Engine()
            self.assertEqual(restarted.pos["pool|momentum_fast"], dict(pos, awaiting_price=True, decision_id=None))
            self.assertIn("pool", restarted.watch)
            self.assertIn("pool|momentum_fast", restarted.done)
            self.assertEqual(restarted._free_cash(), 90)

    def test_closed_paper_is_not_restored_from_stale_json(self):
        state = self.dir / "state.json"
        pos = dict(arm="momentum_fast", name="TOK", mint="mint", pool="pool", ref=1.0,
                   entry=1.0, qty=10.0, usd=10.0, t0=1000.0, peak=1.0, liq0=5000.0, real=False)
        key = "pool|momentum_fast"
        with patch.multiple(dex_bot, STATE_FILE=str(state), TRAILS_FILE=str(self.dir / "trails"),
                            memory=None):
            engine = dex_bot.Engine(now=lambda: 1100)
            self.assertTrue(engine._ledger_open_paper(pos))
            engine.pos[key] = pos
            self.assertTrue(engine._save())
            with patch.object(engine, "_save", return_value=False):
                engine._close_position(key, pos, {"price": 1.1, "liq": 5000}, "target", 2)
            self.assertIn(key, json.loads(state.read_text())["pos"])
            restarted = dex_bot.Engine()
            self.assertNotIn(key, restarted.pos)
            self.assertIn(key, restarted.done)
            self.assertEqual(len(restarted.trades), 1)

    def test_price_outages_keep_paper_visible_until_valuation_returns(self):
        state = self.dir / "state.json"
        key = "pool|momentum_fast"
        pos = dict(arm="momentum_fast", name="TOK", mint="mint", pool="pool", ref=1.0,
                   entry=1.0, qty=10.0, usd=10.0, t0=1000.0, peak=1.0, liq0=5000.0, real=False,
                   last_price=0.25)
        fresh = dict(pool="pool", mint="mint", name="TOK", price=1.2, liq=5000, age=60, sells=5)
        other = dict(fresh, pool="other")
        src = Mock()
        src.multi.side_effect = [[], [other], [dict(fresh, price=0)], [fresh]]
        with (
            patch.multiple(dex_bot, STATE_FILE=str(state), TRAILS_FILE=str(self.dir / "trails"),
                           memory=None, ai_advisor=None),
            patch.object(dex_bot, "entry_signal", return_value=False),
            patch.object(dex_bot, "_record_rejection_and_schedule"),
        ):
            engine = dex_bot.Engine(now=lambda: 10000)
            self.assertTrue(engine._ledger_open_paper(pos))
            engine.pos[key] = pos
            engine.watch.update({pool: {"p": {"pool": pool}, "safe": (True, "ok")}
                                 for pool in ("pool", "other")})
            for _ in range(3):
                engine.tick(src)
                self.assertTrue(json.loads(state.read_text())["pos"][key]["awaiting_price"])
                self.assertEqual(len(engine.ledger.load_open_positions()), 1)
                self.assertEqual(engine.trades, [])
            engine.tick(src)
            self.assertNotIn(key, engine.pos)
            self.assertEqual(engine.ledger.load_open_positions(), [])
            self.assertEqual(len(engine.trades), 1)
            self.assertGreater(engine.trades[0]["exit_price"], 1.0)

    def test_restored_paper_keeps_price_tracking_after_safety_rejection(self):
        state = self.dir / "state.json"
        key = "pool|momentum_fast"
        pos = dict(arm="momentum_fast", name="TOK", mint="mint", pool="pool", ref=1.0,
                   entry=1.0, qty=10.0, usd=10.0, t0=1000.0, peak=1.0, liq0=100_000, real=False)
        price = dict(pool="pool", mint="mint", name="TOK", price=1.0, liq=100_000,
                     age=10, sells=10, buyers=10)
        for reject_x in (False, True):
            state.unlink(missing_ok=True)
            with (
                self.subTest(reject_x=reject_x),
                patch.multiple(dex_bot, STATE_FILE=str(state), TRAILS_FILE=str(self.dir / "trails"),
                               memory=None, ai_advisor=None, X_VERIFY_REQUIRED=reject_x),
                patch.object(dex_bot, "_record_rejection_and_schedule"),
                patch.object(dex_bot.x_verify, "verify_token", return_value=(False, "X: private account")),
            ):
                engine = dex_bot.Engine(now=lambda: 1001)
                self.assertTrue(engine._ledger_open_paper(dict(pos)))
                restarted = dex_bot.Engine(now=lambda: 1001)
                src = Mock()
                src.multi.side_effect = [[price], [dict(price, price=2.0)]]
                src.safe.return_value = (True, "ok") if reject_x else (False, "RugCheck danger: rug")
                with patch.object(restarted, "_entries") as entries:
                    restarted.tick(src)
                    self.assertIn(key, restarted.pos)
                    self.assertIn("pool", restarted.watch)
                    self.assertIn("REJ|pool", restarted.done)
                    restarted.tick(src)
                    entries.assert_not_called()
                self.assertNotIn(key, restarted.pos)
                self.assertEqual(restarted.ledger.load_open_positions(), [])

    def test_restore_legacy_paper_journal_with_a_matching_snapshot(self):
        state = self.dir / "state.json"
        pos = dict(arm="momentum_fast", name="TOK", mint="mint", pool="pool", ref=1.0,
                   entry=1.02, qty=9.0, usd=10.0, t0=1000.0, peak=1.4, liq0=5000.0,
                   real=False, position_id="old-position")
        repo = dex_bot.open_trade_ledger()
        repo.open_position(dex_bot.PositionOpen(
            position_id="old-position", mode="PAPER", arm=pos["arm"], mint=pos["mint"],
            pool=pos["pool"], entry_ts=pos["t0"], entry_price=pos["entry"], qty=9.0, size_usd=10.0))
        state.write_text(json.dumps({"pos": {"pool|momentum_fast": pos}, "done": []}))
        with patch.object(dex_bot, "STATE_FILE", str(state)):
            engine = dex_bot.Engine()
        self.assertEqual(engine.pos["pool|momentum_fast"]["ref"], 1.0)
        self.assertEqual(engine.pos["pool|momentum_fast"]["peak"], 1.4)

    def test_missing_paper_journal_entry_stops_startup(self):
        state = self.dir / "state.json"
        state.write_text(json.dumps({
            "pos": {"pool|momentum_fast": {"pool": "pool", "position_id": "missing"}},
            "done": [],
        }))
        with patch.object(dex_bot, "STATE_FILE", str(state)):
            with self.assertRaises(dex_bot.LedgerError):
                dex_bot.Engine()
        self.assertIn("pool|momentum_fast", json.loads(state.read_text())["pos"])

    def test_zero_stake_paper_is_abandoned_without_result(self):
        state = self.dir / "state.json"
        key = "pool|momentum_fast"
        pos = dict(arm="momentum_fast", name="TOK", mint="mint", pool="pool", ref=1.0,
                   entry=1.0, qty=0.0, usd=0.0, t0=1000.0, peak=1.0, liq0=5000.0, real=False)
        with patch.object(dex_bot, "STATE_FILE", str(state)):
            engine = dex_bot.Engine(now=lambda: 1100)
            self.assertTrue(engine._ledger_open_paper(pos))
            engine.pos[key] = pos
            engine._close_position(key, pos, {"price": 1.1, "liq": 5000}, "target", 2)
        self.assertNotIn(key, engine.pos)
        self.assertEqual(engine.ledger.position_status(pos["position_id"]), "ABANDONED")
        self.assertEqual(engine.ledger.history_rows("PAPER"), [])

    def test_missing_state_blocks_live_entries_when_ledger_has_a_position(self):
        repo = dex_bot.open_trade_ledger()
        repo.open_position(live())
        repo.prepare_execution("L1", intent("buy"))
        repo.update_execution("buy", confirmed("buy", token_amount=1000))

        with patch.object(dex_bot, "STATE_FILE", str(self.dir / "missing-state.json")):
            engine = dex_bot.Engine()

        self.assertEqual(engine.pos, {})
        self.assertTrue(engine.recovery_required)
        self.assertFalse(engine._live_risk_ok())

    def test_missing_state_is_normal_for_a_fresh_ledger(self):
        with patch.object(dex_bot, "STATE_FILE", str(self.dir / "missing-state.json")):
            engine = dex_bot.Engine()

        self.assertFalse(engine.recovery_required)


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
        self.assertIn("row 3", res.errors[0])   # line number in the file
        self.assertIn("row 5", res.errors[1])
        self.assertEqual(res.ordinals, [1, 3, 5])   # ids kept despite errors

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
        self.assertIn("unsupported header", res.errors[0])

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


class EngineHistoryTests(HistoryTestCase):
    def engine(self):
        with patch.object(dex_bot, "STATE_FILE", str(self.dir / "no_state.json")):
            return dex_bot.Engine(persist=True)

    def test_startup_history_comes_from_ledger_and_skips_bad_rows(self):
        bad = canonical(2000)
        bad[PAPER_TRADE_FIELDS.index("pnl_pct")] = "x"
        self.import_rows(LEGACY_PAPER_TRADE_FIELDS,
                         [legacy(1000), canonical(1500), bad, canonical(2001)])
        eng = self.engine()
        self.assertEqual([t["ts"] for t in eng.trades], [1000, 1500, 2001])
        self.assertTrue(all(isinstance(t["pnl_pct"], float) for t in eng.trades))
        self.assertEqual(eng.trades[1]["pnl_usd"], 5.0)

    def test_open_then_close_writes_one_trade_to_ledger(self):
        eng = self.engine()
        pos = dict(arm="momentum_fast", name="TOK", mint="m1", pool="p1", ref=1.0, entry=1.0,
                   qty=10.0, usd=10.0, t0=1000.0, peak=1.0, liq0=5000.0, real=False)
        self.assertTrue(eng._ledger_open_paper(pos))
        self.assertTrue(pos["position_id"])
        row = dict(position_id=pos["position_id"], ts=1100, arm="momentum_fast", name="TOK",
                   mint="m1", pool="p1", entry_ts=1000, entry_price=1.0, exit_price=1.1,
                   qty=10.0, usd=10.0, pnl_usd=1.0, pnl_pct=10.0, reason="target", hold_min=1.7)
        eng._write_trade(row)
        self.assertTrue(row["trade_id"])
        self.assertEqual(len(dex_bot.open_trade_ledger().history_rows("PAPER")), 1)
        self.assertFalse(self.path.exists())                  # no CSV at all

    def test_open_with_ml_decision_is_linked_exactly(self):
        eng = self.engine()
        pos = dict(arm="momentum_fast", name="TOK", mint="m1", pool="p1", ref=1.0, entry=1.0,
                   qty=10.0, usd=10.0, t0=1000.0, peak=1.0, liq0=5000.0, real=False,
                   decision_id="dec-1")
        self.assertTrue(eng._ledger_open_paper(pos))
        eng._write_trade(dict(position_id=pos["position_id"], ts=1100, arm="momentum_fast",
                              name="TOK", mint="m1", pool="p1", entry_ts=1000, entry_price=1.0,
                              exit_price=1.1, qty=10.0, usd=10.0, pnl_usd=1.0, pnl_pct=10.0,
                              reason="target", hold_min=1.7))
        exported = eng.ledger.export_training_rows()
        self.assertEqual([(t["decision_id"], t["link_confidence"]) for t in exported],
                         [("dec-1", "exact")])

    def test_close_retry_after_failure_does_not_duplicate(self):
        eng = self.engine()
        pos = dict(arm="momentum_fast", name="TOK", mint="m1", pool="p1", ref=1.0, entry=1.0,
                   qty=10.0, usd=10.0, t0=1000.0, peak=1.0, liq0=5000.0, real=False)
        eng._ledger_open_paper(pos)
        row = dict(position_id=pos["position_id"], ts=1100, arm="momentum_fast", name="TOK",
                   mint="m1", pool="p1", entry_ts=1000, entry_price=1.0, exit_price=1.1,
                   qty=10.0, usd=10.0, pnl_usd=1.0, pnl_pct=10.0, reason="target", hold_min=1.7)
        eng._write_trade(dict(row))
        eng._write_trade(dict(row))                           # repeat after a crash
        self.assertEqual(len(dex_bot.open_trade_ledger().history_rows("PAPER")), 1)
        self.assertEqual(len(eng.trades), 1)

    def test_close_without_position_id_is_refused(self):
        eng = self.engine()
        with self.assertRaises(Exception):
            eng._write_trade(dict(ts=1100, name="x", exit_price=1.0, pnl_usd=0.0,
                                  pnl_pct=0.0, reason="stop", hold_min=1.0))
        self.assertEqual(eng.trades, [])


class PanelTests(HistoryTestCase):
    def patch_panel(self):
        for p in (patch.object(app, "STATE_FILE", str(self.dir / "no_state.json")),
                  patch.object(app, "LIVE_TRADES_FILE", str(self.dir / "no_live.csv")),
                  patch.object(app, "MEMORY_FILE", str(self.dir / "no_memory.json"))):
            p.start()
            self.addCleanup(p.stop)

    def test_snapshot_timestamps_stats_from_ledger(self):
        self.import_rows(LEGACY_PAPER_TRADE_FIELDS,
                         [legacy(1000, pnl_pct="-20.4", pnl_usd="-10"),
                          canonical(2000, pnl_pct="10", pnl_usd="5"),
                          canonical(3000, pnl_pct="2", pnl_usd="1")])
        self.patch_panel()
        snap = app.snapshot()
        paper = snap["paper"]
        self.assertEqual(paper["n"], 3)
        self.assertEqual([t["ts"] for t in paper["trades"]], [3000.0, 2000.0, 1000.0])
        self.assertTrue(all(t["time"] for t in paper["trades"]))
        self.assertEqual(paper["pnl_usd"], -4.0)                  # -10 + 5 + 1
        self.assertAlmostEqual(paper["win"], 66.7, places=1)     # 2 of 3 positive

    def test_today_pnl_and_return_on_deposits(self):
        now = int(time.time())
        self.import_rows(LEGACY_PAPER_TRADE_FIELDS,
                         [canonical(1000, pnl_pct="-50", pnl_usd="-30"),
                          canonical(now, pnl_pct="-10", pnl_usd="-2")])
        self.patch_panel()
        (self.dir / "dex_wallet.jsonl").write_text('{"usd": 1000}\n', encoding="utf-8")
        with patch.object(app, "config_get", side_effect=lambda key, default="": default):
            paper = app.snapshot()["paper"]
        self.assertEqual(paper["today_pnl_usd"], -2.0)
        self.assertEqual(paper["return_pct"], -1.6)              # -32 / (1000 + 1000)

    def test_overdue_paper_after_restart_without_fresh_price(self):
        self.patch_panel()
        pos = dict(t0=time.time() - 1200, arm="momentum_fast", awaiting_price=True,
                   ref=1, entry=1, wait_reason="missing_price")
        Path(app.STATE_FILE).write_text(json.dumps({"pos": {"pool|momentum_fast": pos}}))
        item = app.snapshot(include_copy=False)["positions"][0]
        self.assertGreaterEqual(item["overdue_sec"], 300)
        self.assertEqual(item["wait_reason"], "missing_price")
        self.assertIsNone(item["pnl_pct"])

    def test_archived_pnl_remains_in_panel_and_engine_cash(self):
        self.import_rows(LEGACY_PAPER_TRADE_FIELDS, [legacy(1000, pnl_usd="-20")])
        self.patch_panel()
        with patch.object(app, "config_get", side_effect=lambda key, default="": default):
            before = app.snapshot()["paper"]["cash_usd"]
            dex_bot.open_trade_ledger().prune_paper(2000, self.dir / "archive", apply=True)
            after = app.snapshot()["paper"]
        self.assertEqual(before, 980.0)
        self.assertEqual(after["cash_usd"], before)
        self.assertEqual(after["lifetime_pnl_usd"], -20.0)
        self.assertEqual(after["return_pct"], -2.0)
        self.assertEqual(after["n"], 0)
        with patch.object(dex_bot, "STATE_FILE", str(self.dir / "no_state.json")), \
                patch.object(dex_bot, "WALLET_FILE", str(self.dir / "no_wallet.jsonl")), \
                patch.object(dex_bot, "DEMO_START_USD", 1000):
            self.assertEqual(dex_bot.Engine()._free_cash(), before)

    def test_history_api_sorts_newest_first_before_paging(self):
        self.import_rows(LEGACY_PAPER_TRADE_FIELDS,
                         [legacy(1000), canonical(2000), legacy(1500), canonical(3000), canonical(2500)])
        self.patch_panel()
        page1 = app._trade_history_payload({"limit": "2", "offset": "0"})
        self.assertEqual([t["exit_time"] for t in page1["trades"]], [3000.0, 2500.0])
        page2 = app._trade_history_payload({"limit": "2", "offset": "2"})
        self.assertEqual([t["exit_time"] for t in page2["trades"]], [2000.0, 1500.0])
        self.assertEqual(page1["pagination"]["total"], 5)
        self.assertEqual(page1["totals"], {"count": 5, "realized_pnl": -20.6, "win_rate": 60.0})
        wins = app._trade_history_payload({"limit": "1", "outcome": "win"})
        self.assertEqual(wins["totals"], {"count": 3, "realized_pnl": 15.0, "win_rate": 100.0})
        for key in ("available", "mode", "filters", "pagination", "trades", "totals"):
            self.assertIn(key, page1)

    def test_history_api_keeps_import_order_for_equal_timestamps(self):
        self.import_rows(PAPER_TRADE_FIELDS, [canonical(2000, arm="a"), canonical(2000, arm="b")])
        self.patch_panel()
        res = app._trade_history_payload({"limit": "10"})
        self.assertEqual([t["arm"] for t in res["trades"]], ["a", "b"])

    def test_history_routes_reject_invalid_pagination_before_reading_trades(self):
        request = object.__new__(app.Handler)
        request.headers = {"Host": "localhost"}
        request._json = Mock()
        with patch.object(app, "GUI_AUTH_TOKEN", ""), patch.object(app, "_trade_history_payload") as payload:
            for path in ("/api/trades", "/api/trade-history", "/api/trade_history"):
                for query in ("limit=abc", "offset=1.5", "limit=", "limit=0", "offset=-1"):
                    with self.subTest(path=path, query=query):
                        request._json.reset_mock()
                        request.path = f"{path}?{query}"
                        request.do_GET()
                        request._json.assert_called_once()
                        self.assertEqual(request._json.call_args.args[1], 400)
            payload.assert_not_called()

    def test_chart_resolves_trade_by_ledger_id(self):
        self.import_rows(LEGACY_PAPER_TRADE_FIELDS, [legacy(1000), legacy(1001)])
        self.patch_panel()
        trade_id = dex_bot.open_trade_ledger().history_rows("PAPER")[1]["trade_id"]
        with patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": False, "error": "none"}):
            payload = app._trade_chart_payload(trade_id=trade_id, mode="paper")
        self.assertTrue(payload["available"])
        self.assertEqual(payload["trade"]["mint"], "legmint1001")


if __name__ == "__main__":
    unittest.main()
