"""Ledger: schema, contract, lifecycle, conflicts, corrections, reads, ML, outbox."""

import json
import os
import sqlite3
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from ml.ml_base import ledger_schema
from ml.ml_base.trade_repository import (
    Filters,
    InvalidTransition,
    LedgerConflict,
    LedgerError,
    LedgerNotInitialized,
    LedgerSchemaError,
    LedgerValidationError,
    SqliteTradeRepository,
    TradeClosed,
    UnknownEvent,
    UnknownPosition,
    default_ledger_path,
    initialize_ledger,
)
from tests.ledger_helpers import LedgerTestCase, closed, live, position


class SchemaTests(LedgerTestCase):
    def test_initialize_is_idempotent_and_keeps_data(self):
        tid = self.trade("p1")
        self.assertFalse(initialize_ledger(self.path))
        self.assertEqual(self.repo.get(tid).trade_id, tid)

    def test_schema_has_required_objects_and_wal(self):
        names = {r[0] for r in self.sql("SELECT name FROM sqlite_master")}
        for required in (ledger_schema.REQUIRED_TABLES, ledger_schema.REQUIRED_INDEXES,
                         ledger_schema.REQUIRED_TRIGGERS):
            self.assertTrue(required <= names, required - names)
        self.assertEqual(self.sql("PRAGMA journal_mode")[0][0], "wal")
        self.assertEqual(self.repo.check_consistency(), [])

    def test_connections_use_full_sync_and_foreign_keys(self):
        con = ledger_schema.open_sqlite(self.path)
        try:
            self.assertEqual(con.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(con.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        finally:
            con.close()

    def test_opening_missing_ledger_never_creates_it(self):
        missing = self.dir / "nope.sqlite3"
        with self.assertRaises(LedgerNotInitialized):
            SqliteTradeRepository(missing)
        self.assertEqual(list(self.dir.glob("nope*")), [])

    def test_refuses_foreign_database_without_touching_it(self):
        foreign = self.dir / "ml_events.sqlite3"
        con = sqlite3.connect(foreign)
        con.execute("CREATE TABLE decisions(decision_id TEXT)")
        con.commit()
        con.close()
        before = foreign.read_bytes()
        with self.assertRaises(LedgerSchemaError):
            initialize_ledger(foreign)
        with self.assertRaises(LedgerNotInitialized):
            SqliteTradeRepository(foreign)
        self.assertEqual(foreign.read_bytes(), before)

    def test_refuses_non_sqlite_file(self):
        junk = self.dir / "junk"
        junk.write_text("trade_id,ts\n" * 50)
        before = junk.read_bytes()
        with self.assertRaises(LedgerSchemaError):
            initialize_ledger(junk)
        with self.assertRaises(LedgerError):
            SqliteTradeRepository(junk)
        self.assertEqual(junk.read_bytes(), before)

    def test_version_one_ledger_is_rejected_not_migrated(self):
        self.repo.close()
        self.sql("UPDATE ledger_meta SET value=1 WHERE key='schema_version'")
        for action in (lambda: initialize_ledger(self.path),
                       lambda: SqliteTradeRepository(self.path)):
            with self.assertRaisesRegex(LedgerSchemaError, "1"):
                action()
        self.assertEqual(
            self.sql("SELECT value FROM ledger_meta WHERE key='schema_version'"), [(1,)])

    def test_missing_index_or_trigger_is_rejected(self):
        for statement, name in (("DROP INDEX ux_exec_position_side", "ux_exec_position_side"),
                                ("DROP TRIGGER trg_trades_identity", "trg_trades_identity")):
            path = self.dir / f"{name}.sqlite3"
            initialize_ledger(path)
            con = sqlite3.connect(path)
            con.execute(statement)
            con.commit()
            con.close()
            with self.assertRaisesRegex(LedgerSchemaError, name):
                SqliteTradeRepository(path)

    def test_interrupted_initialization_leaves_nothing(self):
        path = self.dir / "half.sqlite3"
        broken = dict(ledger_schema._INDEXES, ix_broken="CREATE INDEX ix_broken ON nope(x)")
        with patch.object(ledger_schema, "_INDEXES", broken):
            with self.assertRaises(LedgerSchemaError):
                initialize_ledger(path)
        con = sqlite3.connect(path)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0], 0)
        con.close()
        self.assertTrue(initialize_ledger(path))

    def test_default_path_follows_ml_volume_or_override(self):
        with patch.dict(os.environ, {"CRYPTBOT_DB_PATH": "/app/data/ml_events.sqlite3",
                                     "DEX_LEDGER_DB": ""}):
            self.assertEqual(default_ledger_path(), Path("/app/data/trades.sqlite3"))
        with patch.dict(os.environ, {"DEX_LEDGER_DB": "/x/y.db"}):
            self.assertEqual(default_ledger_path(), Path("/x/y.db"))

    def test_ledger_does_not_use_ml_database_url(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://invalid:1/none"}):
            self.trade("p1")
        tables = {r[0] for r in self.sql("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("decisions", tables)

    def test_import_batch_totals_are_enforced(self):
        sql = ("INSERT INTO import_batches VALUES (?, 'csv_paper', 'f', 'sha', 10, 0, ?, ?, "
               "'done', 1, 2)")
        self.sql(sql, ("ok", 7, 3))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(sql, ("bad", 7, 2))


class ContractTests(LedgerTestCase):
    def test_invalid_input_is_rejected_and_nothing_is_written(self):
        bad = [
            dict(mode="paper"), dict(arm=""), dict(mint=None), dict(position_id=" "),
            dict(entry_ts=0), dict(entry_ts=1_795_000_000_000), dict(entry_ts=None),
            dict(entry_price=float("nan")), dict(qty=float("inf")), dict(size_usd=-1),
            dict(size_usd=True), dict(entry_price="1.0"), dict(params={"x": float("nan")}),
            dict(state={"x": object()}), dict(link_confidence="exact"),
            dict(decision_id="d1"), dict(link_confidence="inferred", decision_id="d1"),
        ]
        version = self.repo.version()
        for changes in bad:
            with self.subTest(changes=changes), self.assertRaises(LedgerValidationError):
                self.repo.open_position(position(**changes))
        self.assertEqual(self.count("position_journal"), 0)
        self.assertEqual(self.repo.version(), version)

    def test_invalid_exit_keeps_position_open(self):
        self.repo.open_position(position())
        for changes in (dict(reason=""), dict(exit_ts=None), dict(pnl_pct=float("nan")),
                        dict(writeoff_evidence={}), dict(writeoff_evidence={"x": 1})):
            with self.subTest(changes=changes), self.assertRaises(LedgerValidationError):
                self.repo.close_position(closed(**changes))
        self.assertEqual(self.repo.load_open_positions()[0].status, "OPEN")
        self.assertEqual(self.count("trades"), 0)

    def test_unusual_but_real_exit_values_are_not_lost(self):
        self.repo.open_position(position())
        tid = self.repo.close_position(
            closed(exit_ts=999.0, exit_price=-0.2, hold_min=-0.1, pnl_pct=-120.0)).trade_id
        self.assertEqual(self.repo.get(tid).exit_price, -0.2)

    def test_missing_numbers_stay_null(self):
        self.repo.open_position(position(entry_price=None, qty=None, size_usd=None,
                                         params=None, pool=None))
        tid = self.repo.close_position(
            TradeClosed(position_id="p1", exit_ts=1100.0, reason="no-tokens")).trade_id
        record = self.repo.get(tid)
        for name in ("entry_price", "qty", "size_usd", "exit_price", "pnl_usd", "pnl_pct",
                     "pnl_sol", "hold_min", "params", "pool", "closure"):
            self.assertIsNone(getattr(record, name), name)
        stats = self.repo.stats()
        self.assertEqual((stats.count, stats.rated, stats.win_rate, stats.pnl_usd),
                         (1, 0, None, None))

    def test_database_itself_enforces_link_rules(self):
        template = ("INSERT INTO trades(trade_id,seq,position_id,mode,arm,mint,link_confidence,"
                    "decision_id,exit_ts,reason,source,schema_version,created_at) "
                    "VALUES ('t',1,'p','PAPER','a','m',?,?,1,'r','x',2,1)")
        for values in (("exact", None), ("inferred", "d"), ("none", "d")):
            with self.subTest(values=values), self.assertRaises(sqlite3.IntegrityError):
                self.sql(template, values)

    def test_live_bot_trade_requires_closure_in_database(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("INSERT INTO trades(trade_id,seq,position_id,mode,arm,mint,exit_ts,reason,"
                     "source,schema_version,created_at) "
                     "VALUES ('t',1,'p','LIVE','a','m',1,'r','bot',2,1)")


class ImmutabilityTests(LedgerTestCase):
    def test_mode_cannot_change_through_repository(self):
        self.repo.open_position(position("p1"))
        self.repo.open_position(live("L1"))
        for changed in (live("p1"), position("L1", size_sol=0.05)):
            with self.subTest(mode=changed.mode):
                with self.assertRaisesRegex(LedgerConflict, "mode"):
                    self.repo.update_open_position(changed)
                with self.assertRaises(LedgerConflict):
                    self.repo.open_position(changed)
        modes = {e.position.position_id: e.position.mode
                 for e in self.repo.load_open_positions()}
        self.assertEqual(modes, {"p1": "PAPER", "L1": "LIVE"})

    def test_mode_and_identity_cannot_change_through_sql(self):
        self.trade("p1")
        for statement in (
                "UPDATE position_journal SET mode='LIVE'", "UPDATE trades SET mode='LIVE'",
                "UPDATE trades SET trade_id='other'", "UPDATE trades SET position_id='other'",
                "UPDATE position_journal SET trade_id='other'", "UPDATE trades SET seq=99"):
            with self.subTest(statement=statement):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                    self.sql(statement)
        self.assertEqual(self.sql("SELECT mode FROM trades"), [("PAPER",)])


class LifecycleTests(LedgerTestCase):
    def test_trade_id_is_assigned_at_open_and_stays(self):
        tid = self.repo.open_position(position())
        self.assertEqual(self.repo.open_position(position()), tid)
        self.assertEqual(self.restart().load_open_positions()[0].position.trade_id, tid)
        result = self.repo.close_position(closed())
        self.assertEqual((result.trade_id, result.created), (tid, True))
        record = self.repo.get(tid)
        self.assertEqual((record.arm, record.mint, record.entry_ts, record.source, record.seq),
                         ("momentum_fast", "mint-1", 1000.0, "bot", 1))
        self.assertEqual(record.params["max_min"], 15)

    def test_open_replay_is_noop_and_conflicting_replay_fails(self):
        self.repo.open_position(position(params={"levels": (1, 2)}))
        version = self.repo.version()
        self.repo.open_position(position(params={"levels": (1, 2)}))
        self.assertEqual(self.repo.version(), version)
        with self.assertRaises(LedgerConflict):
            self.repo.open_position(position(mint="other"))

    def test_trade_id_cannot_be_shared(self):
        self.repo.open_position(position("p1", trade_id="same"))
        with self.assertRaises(LedgerConflict):
            self.repo.open_position(position("p2", trade_id="same"))

    def test_closed_position_cannot_be_reopened(self):
        self.trade("p1")
        with self.assertRaises(InvalidTransition):
            self.repo.open_position(position())
        self.assertEqual(self.repo.load_open_positions(), [])

    def test_repeat_close_is_idempotent(self):
        self.repo.open_position(position())
        first = self.repo.close_position(closed())
        version = self.repo.version()
        self.restart()
        again = self.repo.close_position(closed())
        self.assertEqual((again.trade_id, again.created, again.differences),
                         (first.trade_id, False, ()))
        self.assertEqual(self.repo.version(), version)
        self.assertEqual((self.count("trades"), self.count("ledger_outbox"),
                          self.count("conflicts")), (1, 1, 0))

    def test_close_unknown_or_abandoned_position_fails(self):
        with self.assertRaises(UnknownPosition):
            self.repo.close_position(closed("ghost"))
        self.repo.open_position(position())
        self.repo.abandon_position("p1", "no confirmation")
        self.repo.abandon_position("p1", "no confirmation")
        with self.assertRaises(InvalidTransition):
            self.repo.close_position(closed())
        with self.assertRaises(InvalidTransition):
            self.repo.mark_closing("p1")
        self.assertEqual(self.count("trades"), 0)

    def test_closed_cannot_be_abandoned(self):
        self.trade("p1")
        with self.assertRaises(InvalidTransition):
            self.repo.abandon_position("p1", "x")

    def test_mark_closing_then_close(self):
        self.repo.open_position(position())
        self.assertEqual(self.repo.mark_closing("p1"), "CLOSING")
        self.assertEqual(self.repo.mark_closing("p1"), "CLOSING")
        self.assertTrue(self.repo.close_position(closed()).created)
        self.assertEqual(self.repo.mark_closing("p1"), "CLOSED")
        self.assertEqual(self.repo.check_consistency(), [])

    def test_update_links_decision_exactly_once(self):
        tid = self.repo.open_position(position())
        linked = position(decision_id="d1", link_confidence="exact")
        self.repo.update_open_position(linked)
        record = self.repo.load_open_positions()[0].position
        self.assertEqual((record.decision_id, record.trade_id), ("d1", tid))
        for bad in (replace(linked, decision_id="d2"), position(),
                    replace(linked, arm="buy_flow"), replace(linked, trade_id="new")):
            with self.subTest(bad=bad), self.assertRaises(LedgerConflict):
                self.repo.update_open_position(bad)
        self.repo.mark_closing("p1")
        with self.assertRaises(InvalidTransition):
            self.repo.update_open_position(linked)


class ConflictAndCorrectionTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        self.repo.open_position(position())
        self.tid = self.repo.close_position(closed()).trade_id
        self.variant = closed(exit_ts=1200.0, pnl_usd=-3.0, pnl_pct=-30.0, reason="stop")

    def test_divergent_reclose_keeps_first_result_and_records_variant(self):
        for _ in range(2):  # the second time it does not duplicate the conflict or the event
            result = self.repo.close_position(self.variant)
        self.assertFalse(result.created)
        self.assertEqual(result.differences, ("exit_ts", "pnl_pct", "pnl_usd", "reason"))
        self.assertEqual(self.repo.get(self.tid).pnl_usd, 1.0)
        (conflict,) = self.repo.conflicts()
        self.assertEqual((conflict["kind"], conflict["trade_id"]), ("close", self.tid))
        self.assertEqual(conflict["payload"]["pnl_usd"], -3.0)
        self.assertEqual(conflict["differences"]["pnl_usd"], {"stored": 1.0, "rejected": -3.0})
        kinds = [e["kind"] for e in self.repo.pending_events()]
        self.assertEqual(kinds, ["trade_closed", "conflict_recorded"])
        self.assertTrue(any("conflict" in r for r in self.repo.live_entry_blockers()))

    def test_resolution_is_recorded_and_cannot_be_changed(self):
        self.repo.close_position(self.variant)
        cid = self.repo.conflicts()[0]["conflict_id"]
        self.repo.resolve_conflict(cid, "the first write is correct")
        self.repo.resolve_conflict(cid, "the first write is correct")
        with self.assertRaises(LedgerConflict):
            self.repo.resolve_conflict(cid, "otherwise")
        with self.assertRaises(UnknownEvent):
            self.repo.resolve_conflict("ghost", "x")
        self.assertEqual(self.repo.conflicts(), [])
        self.assertEqual(len(self.repo.conflicts(unresolved_only=False)), 1)

    def test_correction_is_audited_idempotent_and_emits_event(self):
        self.repo.close_position(self.variant)
        cid = self.repo.conflicts()[0]["conflict_id"]
        args = ("fix-1", self.tid, {"pnl_usd": -3.0, "pnl_pct": -30.0}, "data from the chain")
        self.assertTrue(self.repo.correct_trade(*args, conflict_id=cid))
        version = self.repo.version()
        self.assertFalse(self.repo.correct_trade(*args, conflict_id=cid))
        self.assertEqual(self.repo.version(), version)
        self.assertEqual(self.repo.get(self.tid).pnl_usd, -3.0)
        before, reason = self.sql("SELECT before_json, reason FROM trade_corrections")[0]
        self.assertEqual(json.loads(before), {"pnl_pct": 10.0, "pnl_usd": 1.0})
        self.assertEqual(self.repo.conflicts(), [])
        event = self.repo.pending_events()[-1]
        self.assertEqual((event["kind"], event["event_id"]),
                         ("trade_corrected", "trade_corrected:fix-1"))
        self.assertEqual(event["payload"]["before"]["pnl_usd"], 1.0)

    def test_late_replay_of_original_close_after_correction_is_not_a_conflict(self):
        self.repo.correct_trade("fix-1", self.tid, {"pnl_usd": 2.0}, "r")
        self.repo.correct_trade("fix-2", self.tid, {"pnl_usd": 3.0}, "r")
        for replay in (closed(), closed(pnl_usd=3.0)):
            self.assertEqual(self.repo.close_position(replay).differences, ())
        self.assertEqual(self.repo.conflicts(), [])

    def test_correction_cannot_touch_identity_or_reuse_id(self):
        for changes in ({"mode": "LIVE"}, {"arm": "x"}, {}, {"pnl_usd": float("nan")}):
            with self.subTest(changes=changes), self.assertRaises(LedgerValidationError):
                self.repo.correct_trade("c", self.tid, changes, "r")
        self.repo.correct_trade("c", self.tid, {"pnl_usd": 2.0}, "r")
        with self.assertRaises(LedgerConflict):
            self.repo.correct_trade("c", self.tid, {"pnl_usd": 5.0}, "r")
        with self.assertRaises(UnknownPosition):
            self.repo.correct_trade("d", "ghost", {"pnl_usd": 5.0}, "r")
        self.assertEqual(self.count("trade_corrections"), 1)


class ReadTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        rows = (("a", 1100, "momentum_fast", 10.0, 1.0, "beta"),
                ("b", 1200, "buy_flow", -5.0, -0.5, "Alpha"),
                ("c", 1300, "momentum_fast", -20.0, -2.0, "alpha"),
                ("d", 1300, "momentum_fast", 0.0, 0.0, None),
                ("e", 1400, "momentum_fast", 30.0, None, "Gamma"))
        for pid, ts, arm, pct, usd, name in rows:
            self.trade(pid, exit_ts=float(ts), pnl_pct=pct, pnl_usd=usd,
                       opening=dict(arm=arm, mint=f"mint-{pid}", name=name, trade_id=f"t-{pid}"))

    def order(self, page):
        return [r.position_id for r in page.items]

    def walk(self, **kwargs):
        seen, cursor = [], None
        for _ in range(20):
            page = self.repo.page(limit=2, cursor=cursor, **kwargs)
            self.assertEqual(page.total, 5)
            seen += self.order(page)
            cursor = page.next_cursor
            if cursor is None:
                return seen
        self.fail("pagination never ends")

    def test_newest_first_keeps_write_order_for_equal_timestamps(self):
        self.assertEqual(self.walk(), ["e", "c", "d", "b", "a"])
        self.assertEqual(self.walk(descending=False), ["a", "b", "c", "d", "e"])

    def test_every_sort_column_pages_without_gaps_with_nulls_last(self):
        expected = {
            ("pnl_usd", True): ["a", "d", "b", "c", "e"],
            ("pnl_usd", False): ["c", "b", "d", "a", "e"],
            ("name", False): ["b", "c", "a", "e", "d"],
            ("name", True): ["e", "a", "b", "c", "d"],
            ("pnl_pct", True): ["e", "a", "d", "b", "c"],
            ("arm", False): ["b", "a", "c", "d", "e"],
        }
        for (column, descending), order in expected.items():
            with self.subTest(column=column, descending=descending):
                self.assertEqual(self.walk(sort=column, descending=descending), order)
        from ml.ml_base.trade_repository import SORT_COLUMNS
        for column in SORT_COLUMNS:
            for descending in (True, False):
                with self.subTest(column=column, descending=descending):
                    full = self.order(self.repo.page(sort=column, descending=descending,
                                                     limit=None))
                    self.assertEqual(sorted(full), ["a", "b", "c", "d", "e"])
                    self.assertEqual(self.walk(sort=column, descending=descending), full)

    def test_panel_table_columns_are_all_sortable(self):
        from ml.ml_base.trade_repository import SORT_COLUMNS
        panel = {"ts", "arm", "name", "pnl_pct", "pnl_usd", "reason", "hold_min",
                 "sol_in", "sol_out", "pnl_sol"}
        aliases = {"ts": "exit_ts", "sol_in": "size_sol"}
        self.assertTrue({aliases.get(c, c) for c in panel} <= set(SORT_COLUMNS))

    def test_offset_and_unlimited(self):
        self.assertEqual(self.order(self.repo.page(limit=2, offset=2)), ["d", "b"])
        self.assertEqual(self.repo.page(limit=None).total, 5)

    def test_cursor_is_bound_to_its_sort(self):
        cursor = self.repo.page(limit=2).next_cursor
        for kwargs in (dict(sort="name"), dict(descending=False), dict(offset=1)):
            with self.subTest(kwargs=kwargs), self.assertRaises(LedgerValidationError):
                self.repo.page(limit=2, cursor=cursor, **kwargs)

    def test_new_trade_does_not_shift_keyset_pages(self):
        first = self.repo.page(limit=2)
        self.trade("new", exit_ts=2000.0)
        rest = self.repo.page(limit=10, cursor=first.next_cursor)
        self.assertEqual(self.order(rest), ["d", "b", "a"])

    def test_filters(self):
        self.assertEqual(self.order(self.repo.page(Filters(arm="buy_flow"))), ["b"])
        self.assertEqual(self.order(self.repo.page(Filters(token="mint-c"))), ["c"])
        self.assertEqual(self.order(self.repo.page(Filters(token="Gamma"))), ["e"])
        self.assertEqual(self.order(self.repo.page(Filters(date_from=1200, date_to=1200))), ["b"])
        self.assertEqual(self.order(self.repo.page(Filters(outcome="win"))), ["e", "a"])
        self.assertEqual(self.order(self.repo.page(Filters(outcome="loss"))), ["c", "d", "b"])
        self.assertEqual(self.repo.page(Filters(mode="LIVE")).total, 0)
        self.assertEqual(self.repo.page(Filters(arm="x' OR 1=1 --")).total, 0)

    def test_invalid_query_arguments(self):
        for kwargs in (dict(sort="pnl; DROP TABLE trades"), dict(limit=0), dict(offset=-1),
                       dict(descending="yes"), dict(filters=Filters(outcome="maybe"))):
            with self.subTest(kwargs=kwargs), self.assertRaises(LedgerValidationError):
                self.repo.page(**kwargs)

    def test_stats(self):
        stats = self.repo.stats()
        self.assertEqual((stats.count, stats.wins, stats.win_rate), (5, 2, 40.0))
        self.assertAlmostEqual(stats.pnl_usd, -1.5)
        self.assertAlmostEqual(stats.avg_pnl_pct, 3.0)
        self.assertEqual(self.repo.stats(Filters(arm="nope")).count, 0)

    def test_champion_window_matches_engine_slice_order(self):
        self.assertEqual(self.repo.champion_window("momentum_fast", 2), [0.0, 30.0])
        self.assertEqual(self.repo.champion_window("momentum_fast", 60),
                         [10.0, -20.0, 0.0, 30.0])
        self.assertEqual(self.repo.champion_window("momentum_fast", 60, mode="LIVE"), [])

    def test_legacy_ordinal_is_unique_per_mode(self):
        self.sql("UPDATE trades SET legacy_ordinal=1 WHERE position_id='a'")
        self.assertEqual(self.repo.resolve_legacy(1).position_id, "a")
        self.assertIsNone(self.repo.resolve_legacy(1, mode="LIVE"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("UPDATE trades SET legacy_ordinal=1 WHERE position_id='b'")

    def test_read_only_repository_sees_new_writes_and_cannot_write(self):
        reader = self.reader()
        self.assertEqual(reader.page().total, 5)
        with self.assertRaises(LedgerError):
            reader.open_position(position("z"))
        version = reader.version()
        self.trade("later", exit_ts=1500.0)
        self.assertEqual(reader.page().total, 6)
        self.assertGreater(reader.version(), version)

    def test_backup_is_complete_and_never_overwrites(self):
        target = self.dir / "copy.sqlite3"
        self.reader().backup(target)
        self.assertEqual(SqliteTradeRepository(target, read_only=True).page().total, 5)
        before = target.read_bytes()
        with self.assertRaises(LedgerError):
            self.repo.backup(target)
        self.assertEqual(target.read_bytes(), before)


class TrainingAndOutboxTests(LedgerTestCase):
    def linked(self, pid, mode="PAPER", confidence="exact", exit_ts=2000.0):
        opening = dict(link_confidence=confidence,
                       decision_id=None if confidence == "none" else f"d-{pid}")
        if mode == "PAPER":
            return self.trade(pid, opening=opening, exit_ts=exit_ts)
        self.repo.open_position(live(pid, **opening))
        self.repo.mark_closing(pid)
        return self.repo.close_position(closed(
            pid, exit_ts=exit_ts, writeoff_evidence={"checked": "test"})).trade_id

    def test_export_contains_only_exact_paper(self):
        self.linked("paper-exact")
        self.linked("paper-none", confidence="none")
        self.linked("live-exact", mode="LIVE")
        rows = self.repo.export_training_rows()
        self.assertEqual([r["decision_id"] for r in rows], ["d-paper-exact"])
        self.assertEqual(self.repo.export_training_rows(since=3000.0), [])
        with self.assertRaises(TypeError):
            self.repo.export_training_rows(confidence="inferred")
        flags = {e["payload"]["trade_id"]: e["payload"]["training_eligible"]
                 for e in self.repo.pending_events()}
        self.assertEqual(sorted(flags.values()), [False, False, True])

    def test_inferred_candidates_never_reach_training(self):
        tid = self.linked("p", confidence="none")
        self.assertTrue(self.repo.add_link_candidate(tid, "guess", "mint+time", 0.7))
        self.assertFalse(self.repo.add_link_candidate(tid, "guess", "mint+time", 0.7))
        self.assertEqual(self.repo.link_candidates(tid)[0]["decision_id"], "guess")
        self.assertIsNone(self.repo.get(tid).decision_id)
        self.assertEqual(self.repo.export_training_rows(), [])
        exact = self.linked("q")
        with self.assertRaises(InvalidTransition):
            self.repo.add_link_candidate(exact, "other", "mint+time")
        with self.assertRaises(UnknownPosition):
            self.repo.add_link_candidate("ghost", "d", "m")

    def test_outbox_delivery_is_ordered_acknowledged_once_and_kept(self):
        for index in range(3):
            self.trade(f"p{index}", exit_ts=3000.0 - index)
        events = self.repo.pending_events()
        self.assertEqual([e["payload"]["position_id"] for e in events], ["p0", "p1", "p2"])
        first = events[0]["event_id"]
        self.repo.mark_event_failed(first, "ml db busy")
        retried = self.repo.pending_events()[0]
        self.assertEqual((retried["attempts"], retried["last_error"]), (1, "ml db busy"))
        self.assertTrue(self.restart().mark_event_delivered(first))
        self.assertFalse(self.repo.mark_event_delivered(first))
        self.repo.mark_event_failed(first, "late")
        self.assertEqual(len(self.repo.pending_events()), 2)
        self.assertEqual(self.count("ledger_outbox"), 3)  # we do not delete events
        for call in (lambda: self.repo.mark_event_delivered("ghost"),
                     lambda: self.repo.mark_event_failed("ghost", "x")):
            with self.assertRaises(UnknownEvent):
                call()


if __name__ == "__main__":
    unittest.main()
