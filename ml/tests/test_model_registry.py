import tempfile, unittest
from pathlib import Path

from ml.ml_base.model_registry import (
    register_model, get_model, list_models, get_champion, promote, rollback_model,
)


class TestModelRegistry(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "mr.sqlite3"

    def test_register_and_get(self):
        mid = register_model(version="1", family="fam", metrics={"rows": 10, "mints": 5},
                            db_path=self.db)
        m = get_model(mid, db_path=self.db)
        self.assertIsNotNone(m)
        self.assertEqual(m["status"], "candidate")
        self.assertEqual(m["family"], "fam")

    def test_promote_requires_gates(self):
        mid = register_model(version="1", family="fam",
                            metrics={"rows": 10, "mints": 5}, db_path=self.db)
        ok, msg = promote(mid, db_path=self.db, gates={"min_rows": 100, "min_mints": 50})
        self.assertFalse(ok)
        self.assertIn("rows", msg)

    def test_promote_and_rollback(self):
        mid1 = register_model(version="1", family="fam",
                             metrics={"rows": 200, "mints": 60, "mae": 1.0, "stable": True},
                             db_path=self.db)
        ok, msg = promote(mid1, db_path=self.db, gates={"min_rows": 100, "min_mints": 50})
        self.assertTrue(ok)
        self.assertEqual(get_champion(db_path=self.db, family="fam")["model_id"], mid1)

        mid2 = register_model(version="2", family="fam",
                             metrics={"rows": 200, "mints": 60, "mae": 0.9, "stable": True},
                             db_path=self.db)
        ok, msg = promote(mid2, db_path=self.db, gates={"min_rows": 100, "min_mints": 50})
        self.assertTrue(ok)
        self.assertEqual(get_champion(db_path=self.db, family="fam")["model_id"], mid2)

        restored, msg = rollback_model(family="fam", db_path=self.db)
        self.assertEqual(restored, mid1)
        self.assertEqual(get_champion(db_path=self.db, family="fam")["model_id"], mid1)

    def test_failure_does_not_promote(self):
        # candidate with enough rows but worse mae than champion
        mid1 = register_model(version="1", family="fam",
                             metrics={"rows": 200, "mints": 60, "mae": 1.0, "stable": True},
                             db_path=self.db)
        promote(mid1, db_path=self.db, gates={"min_rows": 100, "min_mints": 50})
        mid2 = register_model(version="2", family="fam",
                             metrics={"rows": 200, "mints": 60, "mae": 1.5, "stable": True},
                             db_path=self.db)
        ok, msg = promote(mid2, db_path=self.db, gates={"min_rows": 100, "min_mints": 50})
        self.assertFalse(ok)
        self.assertEqual(get_champion(db_path=self.db, family="fam")["model_id"], mid1)

    def test_missing_required_metrics_fail_closed(self):
        mid = register_model(version="1", family="fam",
                             metrics={"rows": 200, "mints": 60}, db_path=self.db)
        ok, msg = promote(mid, db_path=self.db,
                          gates={"min_rows": 100, "min_mints": 50, "max_drift": 0.2})
        self.assertFalse(ok)
        self.assertIn("drift", msg)
        self.assertIsNone(get_champion(db_path=self.db, family="fam"))

    def test_force_promote(self):
        mid = register_model(version="1", family="fam", metrics={"rows": 1}, db_path=self.db)
        ok, msg = promote(mid, db_path=self.db, force=True)
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
