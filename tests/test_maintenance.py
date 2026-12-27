"""Backups: the ledger through repo.backup, manifest, verification, retention, restore plan."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import paper_wallet
from settings_admin import maintenance as m
from ml.ml_base.ledger_schema import initialize_ledger
from tests.ledger_helpers import LedgerTestCase, closed, live, position


def plain_db(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t(x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()
    return Path(path)


class BackupTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        self.repo.open_position(live("L1"))
        self.root = self.dir / "backups"
        self.srcs = {"ledger.sqlite3": self.path, "ml_events.sqlite3": plain_db(self.dir / "ml.db")}

    def test_create_verifies_and_restores_the_data(self):
        manifest = m.create(self.root, self.srcs)
        folder = self.root / manifest["name"]
        self.assertEqual(m.verify(folder), [])
        con = sqlite3.connect(folder / "ledger.sqlite3")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM position_journal").fetchone()[0], 1)
        con.close()

    def test_schedule_is_off_by_default_and_due_follows_last_backup(self):
        self.assertFalse(m.start_scheduler(0))
        self.assertTrue(m.due(1, self.root))                      # no backups yet
        created = m.create(self.root, self.srcs)["created"]
        self.assertFalse(m.due(1, self.root, now=created + 3599))
        self.assertTrue(m.due(1, self.root, now=created + 3600))

    def test_default_backup_includes_model_files_with_checksums(self):
        from unittest.mock import patch
        model = self.dir / "candidate_1.joblib"
        model.write_bytes(b"model-bytes")
        with patch.object(m, "model_files", return_value=[model]),                 patch.object(m, "sources", return_value=self.srcs):
            manifest = m.create(self.root)
        folder = self.root / manifest["name"]
        self.assertIn("models/candidate_1.joblib", manifest["files"])
        self.assertEqual(m.verify(folder), [])
        self.assertEqual((folder / "models" / "candidate_1.joblib").read_bytes(), b"model-bytes")
        plan = m.restore_plan(manifest["name"], self.root)
        self.assertIn(str(model), [x["restore_to"] for x in plan["steps"]])
        (folder / "models" / "candidate_1.joblib").write_bytes(b"tampered")
        self.assertTrue(m.verify(folder))

    def test_default_backup_verifies_runtime_state_and_paper_deposits(self):
        state = self.dir / "bot-state.json"
        state.write_text('{"positions": {}}', encoding="utf-8")
        stage = self.dir / "live-stage.json"
        stage.write_text('{"stage": 1}', encoding="utf-8")
        deposits = self.dir / "paper-deposits.jsonl"
        self.assertTrue(paper_wallet.add_deposit(deposits, 42)[0])
        with patch.dict(os.environ, {"DEX_STATE_FILE": str(state), "DEX_WALLET_FILE": str(deposits),
                                     "DEX_LIVE_STAGE_FILE": str(stage)}), \
                patch.object(m, "sources", return_value=self.srcs), \
                patch.object(m, "model_files", return_value=[]):
            manifest = m.create(self.root)
            explicit = m.create(self.root, self.srcs)
        name = manifest["name"]
        folder = self.root / name
        self.assertEqual(set(explicit["files"]), set(self.srcs))
        self.assertEqual(m.verify(folder), [])
        steps = {step["file"]: step["restore_to"] for step in m.restore_plan(name, self.root)["steps"]}
        self.assertEqual(steps["dex_state.json"], str(state))
        self.assertEqual(steps["dex_live_stage.json"], str(stage))
        self.assertEqual(steps["dex_wallet.jsonl"], str(deposits))
        self.assertEqual((folder / "dex_state.json").read_bytes(), state.read_bytes())
        self.assertEqual((folder / "dex_live_stage.json").read_bytes(), stage.read_bytes())
        self.assertEqual(paper_wallet.deposits_total(folder / "dex_wallet.jsonl"), 42)
        (folder / "dex_wallet.jsonl").write_text("", encoding="utf-8")
        plan = m.restore_plan(name, self.root)
        self.assertFalse(plan["verified"])
        self.assertEqual(plan["steps"], [])

    def test_default_backup_includes_deposits_when_databases_and_state_are_missing(self):
        state = self.dir / "new-bot.json"
        deposits = self.dir / "dex_wallet.jsonl"
        self.assertTrue(paper_wallet.add_deposit(deposits, 42)[0])
        with patch.dict(os.environ, {"DEX_STATE_FILE": str(state), "DEX_WALLET_FILE": "",
                                     "DEX_LIVE_STAGE_FILE": ""}), \
                patch.object(m, "sources", return_value={}), \
                patch.object(m, "model_files", return_value=[]):
            manifest = m.create(self.root)
        self.assertEqual(set(manifest["files"]), {"dex_wallet.jsonl"})
        self.assertEqual(m.verify(self.root / manifest["name"]), [])

    def test_import_dry_run_reports_new_duplicates_and_changes_nothing(self):
        self.repo.open_position(position("p1"))
        self.repo.close_position(closed("p1"))
        manifest = m.create(self.root, self.srcs)
        self.assertEqual(manifest["inventory"]["paper_trades"], 1)
        self.assertIn(".env", manifest["secrets_excluded"])
        empty = self.dir / "empty.sqlite3"
        initialize_ledger(empty)
        fresh = m.import_dry_run(manifest["name"], self.root, target=empty)
        self.assertEqual((fresh["ledger"]["new"], fresh["ledger"]["duplicates"]), (1, 0))
        same = m.import_dry_run(manifest["name"], self.root, target=self.path)
        self.assertEqual((same["ledger"]["new"], same["ledger"]["duplicates"],
                          same["ledger"]["conflicts"]), (0, 1, []))
        self.assertFalse(same["applies"] or same["promotes_models"])
        with open(self.root / manifest["name"] / "ledger.sqlite3", "ab") as fh:
            fh.write(b"x")
        self.assertFalse(m.import_dry_run(manifest["name"], self.root, target=empty)["verified"])

    def test_tampered_file_fails_verification(self):
        folder = self.root / m.create(self.root, self.srcs)["name"]
        with open(folder / "ml_events.sqlite3", "ab") as fh:
            fh.write(b"x")
        self.assertIn("ml_events.sqlite3: the SHA-256 sum does not match", m.verify(folder))

    def test_failed_backup_leaves_no_partial_set(self):
        bad = dict(self.srcs, **{"ml_events.sqlite3": self.dir / "missing.db"})
        with self.assertRaises(Exception):
            m.create(self.root, bad)
        self.assertEqual(list(self.root.iterdir()) if self.root.exists() else [], [])

    def test_corrupt_source_removes_the_partial_folder(self):
        junk = self.dir / "junk.db"
        junk.write_bytes(b"not sqlite" * 50)
        with self.assertRaises(Exception):
            m.create(self.root, {"ml_events.sqlite3": junk})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_retention_keeps_newest_and_ignores_foreign_dirs(self):
        (self.root).mkdir()
        (self.root / "my-notes").mkdir()
        names = [m.create(self.root, self.srcs, keep=2)["name"] for _ in range(4)]
        left = [b["name"] for b in m.list_backups(self.root)]
        self.assertEqual(sorted(left), sorted(names[-2:]))
        self.assertTrue((self.root / "my-notes").is_dir())

    def test_restore_plan_describes_but_changes_nothing(self):
        name = m.create(self.root, self.srcs)["name"]
        before = self.path.read_bytes()
        plan = m.restore_plan(name, self.root)
        self.assertTrue(plan["verified"])
        self.assertEqual({s["file"] for s in plan["steps"]}, set(self.srcs))
        self.assertEqual(self.path.read_bytes(), before)

    def test_plan_for_unverified_set_has_no_steps(self):
        name = m.create(self.root, self.srcs)["name"]
        (self.root / name / "ml_events.sqlite3").unlink()
        plan = m.restore_plan(name, self.root)
        self.assertFalse(plan["verified"])
        self.assertEqual(plan["steps"], [])


if __name__ == "__main__":
    unittest.main()


class ResetPaperTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        from tests.ledger_helpers import position
        self.repo.open_position(position("P1"))
        self.repo.close_position(closed("P1"))
        self.repo.open_position(position("P2"))                 # open PAPER stays
        self.repo.open_position(live("L1"))                     # LIVE stays
        self.repo.mark_closing("L1")
        self.repo.close_position(closed("L1", exit_price=None, pnl_usd=None, pnl_pct=None,
                                        pnl_sol=0.01,
                                        writeoff_evidence={"type": "tokens_missing"}))
        self.repo.close()
        self.root = self.dir / "backups"
        self.kw = dict(ledger=self.path, root=self.root, srcs={"ledger.sqlite3": self.path})
        import os
        from unittest.mock import patch
        p = patch.dict(os.environ, {"DEX_LEDGER_ARCHIVE_DIR": str(self.dir / "arch"),
                                    "SETTINGS_DB": str(self.dir / "s.sqlite3")})
        p.start()
        self.addCleanup(p.stop)

    def test_preview_changes_nothing(self):
        out = m.reset_paper(**self.kw)
        self.assertEqual((out["applied"], out["will_delete"]), (False, 1))
        self.assertFalse(self.root.exists())

    def test_apply_needs_confirmation_and_makes_no_backup_without_it(self):
        with self.assertRaises(PermissionError):
            m.reset_paper(apply=True, **self.kw)
        self.assertFalse(self.root.exists())

    def test_apply_deletes_paper_keeps_live_and_open_paper_and_is_idempotent(self):
        with self.writer() as repo:
            repo.open_position(position("old"))
            repo.close_position(closed("old", exit_ts=1090, pnl_usd=2))
            repo.prune_paper(1095, self.dir / "arch", apply=True)
            self.assertEqual(repo.paper_realized_pnl(), 3)
        out = m.reset_paper(apply=True, confirm="RESET PAPER", **self.kw)
        self.assertEqual(out["deleted"], 1)
        self.assertEqual(out["keeps"], dict(paper_trades=0, live_trades=1, live_positions=1,
                                            open_paper_positions=1))
        self.assertEqual(m.verify(self.root / out["backup"]), [])
        with self.reader() as repo:
            self.assertEqual(repo.paper_realized_pnl(), 0)
        again = m.reset_paper(apply=True, confirm="RESET PAPER", **self.kw)
        self.assertEqual(again["deleted"], 0)

    def test_failed_backup_blocks_the_reset(self):
        bad = dict(self.kw, srcs={"ledger.sqlite3": self.dir / "missing.sqlite3"})
        with self.assertRaises(Exception):
            m.reset_paper(apply=True, confirm="RESET PAPER", **bad)
        self.assertEqual(m._counts(self.path)["paper_trades"], 1)

    def test_running_bot_lock_blocks_the_reset(self):
        from ml.ml_base.trade_repository import SqliteTradeRepository
        with SqliteTradeRepository(self.path):
            with self.assertRaises(Exception):
                m.reset_paper(apply=True, confirm="RESET PAPER", **self.kw)
        self.assertEqual(m._counts(self.path)["paper_trades"], 1)


class ResetMlEventsTests(unittest.TestCase):
    def setUp(self):
        import os
        from unittest.mock import patch
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "ml.db"
        con = sqlite3.connect(self.db)
        con.executescript("""
            CREATE TABLE decisions(decision_id TEXT PRIMARY KEY);
            CREATE TABLE decision_audits(decision_id TEXT REFERENCES decisions(decision_id));
            CREATE TABLE rejections(rejection_id TEXT);
            CREATE TABLE copy_live_module_state(state_key TEXT, status TEXT);
            CREATE TABLE model_registry(model_id TEXT);
            INSERT INTO decisions VALUES ('d1'),('d2');
            INSERT INTO decision_audits VALUES ('d1');
            INSERT INTO rejections VALUES ('r1');
            INSERT INTO copy_live_module_state VALUES ('kill_switch','ACTIVE');
            INSERT INTO model_registry VALUES ('m1');""")
        con.commit()
        con.close()
        self.ledger = self.dir / "trades.sqlite3"
        con = sqlite3.connect(self.ledger)
        con.executescript("CREATE TABLE trades(trade_id TEXT, decision_id TEXT);"
                          "INSERT INTO trades VALUES ('t1','d1'),('t2',NULL);")
        con.commit()
        con.close()
        self.root = self.dir / "backups"
        self.kw = dict(db=self.db, ledger=self.ledger, root=self.root,
                       srcs={"ml_events.sqlite3": self.db})
        p = patch.dict(os.environ, {"SETTINGS_DB": str(self.dir / "s.sqlite3"),
                                    "DATABASE_URL": ""})
        p.start()
        self.addCleanup(p.stop)

    def count(self, table):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            con.close()

    def test_preview_counts_and_reports_detached_ledger_links(self):
        out = m.reset_ml_events(**self.kw)
        self.assertEqual(out["will_delete"], {"decision_audits": 1, "decisions": 2, "rejections": 1})
        self.assertEqual(out["detached_ledger_trades"], 1)
        self.assertEqual(self.count("decisions"), 2)

    def test_apply_needs_confirmation(self):
        with self.assertRaises(PermissionError):
            m.reset_ml_events(apply=True, **self.kw)
        self.assertFalse(self.root.exists())

    def test_apply_keeps_kill_switch_models_and_ledger(self):
        out = m.reset_ml_events(apply=True, confirm="RESET ML EVENTS", **self.kw)
        self.assertEqual((self.count("decisions"), self.count("decision_audits"),
                          self.count("rejections")), (0, 0, 0))
        self.assertEqual((self.count("copy_live_module_state"), self.count("model_registry")), (1, 1))
        con = sqlite3.connect(self.ledger)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM trades").fetchone()[0], 2)
        con.close()
        self.assertEqual(m.verify(self.root / out["backup"]), [])
        self.assertEqual(m.reset_ml_events(apply=True, confirm="RESET ML EVENTS",
                                           **self.kw)["deleted"], {"decision_audits": 0,
                                                                   "decisions": 0, "rejections": 0})

    def test_evaluations_and_adaptive_scopes_keep_active_profile_and_state(self):
        con = sqlite3.connect(self.db)
        con.executescript("""
            CREATE TABLE model_evaluations(evaluation_id TEXT);
            CREATE TABLE adaptive_recommendations(recommendation_id TEXT);
            CREATE TABLE adaptive_switches(switch_id TEXT);
            CREATE TABLE adaptive_state(key TEXT, value TEXT);
            CREATE TABLE adaptive_profiles(profile_id TEXT, status TEXT, activated_at REAL);
            INSERT INTO model_evaluations VALUES ('e1'),('e2');
            INSERT INTO adaptive_recommendations VALUES ('r1');
            INSERT INTO adaptive_switches VALUES ('s1');
            INSERT INTO adaptive_state VALUES ('k','v');
            INSERT INTO adaptive_profiles VALUES ('old','ROLLED_BACK',NULL),('live','ACTIVE',1.0),
                                                 ('rec','RECOMMENDED',NULL);""")
        con.commit()
        con.close()
        prev = m.reset_ml_events(scope="adaptive", **self.kw)
        self.assertEqual(prev["will_delete"], {"adaptive_recommendations": 1, "adaptive_switches": 1,
                                               "adaptive_profiles": 1})
        with self.assertRaises(PermissionError):         # a phrase of a different scope does not work
            m.reset_ml_events(apply=True, confirm="RESET ML EVENTS", scope="adaptive", **self.kw)
        m.reset_ml_events(apply=True, confirm="RESET ML ADAPTIVE", scope="adaptive", **self.kw)
        m.reset_ml_events(apply=True, confirm="RESET ML EVALUATIONS", scope="evaluations", **self.kw)
        self.assertEqual((self.count("model_evaluations"), self.count("adaptive_state"),
                          self.count("adaptive_profiles"), self.count("decisions")), (0, 1, 2, 2))
        with self.assertRaises(ValueError):
            m.reset_ml_events(scope="models", **self.kw)

    def test_failed_backup_blocks_the_reset(self):
        bad = dict(self.kw, srcs={"ml_events.sqlite3": self.dir / "missing.db"})
        with self.assertRaises(Exception):
            m.reset_ml_events(apply=True, confirm="RESET ML EVENTS", **bad)
        self.assertEqual(self.count("decisions"), 2)

    def test_postgres_is_refused(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"DATABASE_URL": "postgres://x"}):
            with self.assertRaises(RuntimeError):
                m.reset_ml_events(**self.kw)


class FixOutliersTests(LedgerTestCase):
    def test_only_impossible_losses_are_corrected_and_original_is_kept(self):
        from tools import fix_paper_outliers as f
        self.repo.open_position(position("ok"))
        self.repo.close_position(closed("ok", pnl_usd=-3.0, pnl_pct=-30.0))
        self.repo.open_position(position("bad"))
        self.repo.close_position(closed("bad", pnl_usd=-9e7, pnl_pct=-6.1e11))
        self.repo.close()
        self.assertEqual(f.main(["--ledger", str(self.path)]), 0)          # preview: changes nothing
        con = sqlite3.connect(self.path)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM trade_corrections").fetchone()[0], 0)
        con.close()
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"BACKUP_DIR": str(self.dir / "bk"), "SETTINGS_DB": str(self.dir / "s.db")}):
            f.main(["--ledger", str(self.path), "--apply"])
            f.main(["--ledger", str(self.path), "--apply"])                  # a repeat does nothing
        con = sqlite3.connect(self.path)
        rows = con.execute("SELECT pnl_pct FROM trades ORDER BY exit_ts, trade_id").fetchall()
        self.assertEqual(sorted(r[0] for r in rows), [-100.0, -30.0])
        self.assertEqual(con.execute("SELECT COUNT(*) FROM trade_corrections").fetchone()[0], 1)
        con.close()


class ExitSpikeTests(LedgerTestCase):
    def test_spike_win_is_zeroed(self):
        from tools import fix_paper_outliers as f
        self.repo.open_position(position("s"))
        self.repo.close_position(closed("s", pnl_usd=3e5, pnl_pct=2e6, exit_price=70.0))
        self.repo.close()
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"BACKUP_DIR": str(self.dir / "bk"), "SETTINGS_DB": str(self.dir / "s.db")}):
            f.main(["--ledger", str(self.path), "--apply"])
        con = sqlite3.connect(self.path)
        self.assertEqual(con.execute("SELECT pnl_usd, pnl_pct FROM trades").fetchone(), (0.0, 0.0))
