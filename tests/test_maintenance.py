"""Kopie: ledger przez repo.backup, manifest, weryfikacja, retencja, plan odtworzenia."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from settings_admin import maintenance as m
from tests.ledger_helpers import LedgerTestCase, closed, live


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

    def test_tampered_file_fails_verification(self):
        folder = self.root / m.create(self.root, self.srcs)["name"]
        with open(folder / "ml_events.sqlite3", "ab") as fh:
            fh.write(b"x")
        self.assertIn("ml_events.sqlite3: suma SHA-256 się nie zgadza", m.verify(folder))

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
        (self.root / "moje-notatki").mkdir()
        names = [m.create(self.root, self.srcs, keep=2)["name"] for _ in range(4)]
        left = [b["name"] for b in m.list_backups(self.root)]
        self.assertEqual(sorted(left), sorted(names[-2:]))
        self.assertTrue((self.root / "moje-notatki").is_dir())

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
