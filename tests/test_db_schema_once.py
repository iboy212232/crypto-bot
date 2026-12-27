"""The database schema is created once per file in a process, not on every connection."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ml.ml_base import db


class SchemaOnceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ml.sqlite3"

    def connect_n(self, n):
        with patch.object(db, "init_schema", wraps=db.init_schema) as init:
            for _ in range(n):
                db.connect(self.path).close()
        return init.call_count

    def test_second_connection_skips_schema_setup(self):
        self.assertEqual(self.connect_n(3), 1)

    def test_replaced_file_gets_its_schema_again(self):
        self.assertEqual(self.connect_n(1), 1)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(f"{self.path}{suffix}"):
                os.remove(f"{self.path}{suffix}")
        self.assertEqual(self.connect_n(1), 1)
        con = db.connect(self.path)
        try:
            self.assertIsNotNone(con.execute(
                "SELECT 1 FROM sqlite_master WHERE name='decisions'").fetchone())
        finally:
            con.close()

    def test_file_emptied_in_place_gets_its_schema_again(self):
        # The same inode (the filesystem may reuse it after the file is deleted).
        self.assertEqual(self.connect_n(1), 1)
        inode = os.stat(self.path).st_ino
        open(self.path, "wb").close()
        self.assertEqual(os.stat(self.path).st_ino, inode)
        con = db.connect(self.path)
        try:
            self.assertIsNotNone(con.execute(
                "SELECT 1 FROM sqlite_master WHERE name='decisions'").fetchone())
        finally:
            con.close()

    def test_different_files_each_get_a_schema(self):
        other = self.path.with_name("other.sqlite3")
        with patch.object(db, "init_schema", wraps=db.init_schema) as init:
            db.connect(self.path).close()
            db.connect(other).close()
        self.assertEqual(init.call_count, 2)


if __name__ == "__main__":
    unittest.main()
