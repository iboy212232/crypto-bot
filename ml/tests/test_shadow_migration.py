import sqlite3
import tempfile
import unittest
from pathlib import Path

from ml.ml_base import db, store


class ShadowPredictionMigrationTests(unittest.TestCase):
    """An older database (shadow_predictions without the new columns) should work after a plain connect()."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ml.sqlite3"
        conn = db.connect(self.path)
        conn.execute("DROP TABLE shadow_predictions")
        conn.execute("""CREATE TABLE shadow_predictions (
            decision_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
            estimated_return_pct REAL NOT NULL)""")
        conn.commit()
        conn.close()
        db._SCHEMA_READY.clear()   # a new process: the schema (and migrations) run from scratch

    def columns(self):
        raw = sqlite3.connect(self.path)
        try:
            return {row[1] for row in raw.execute("PRAGMA table_info(shadow_predictions)")}
        finally:
            raw.close()

    def test_connect_adds_missing_shadow_columns(self):
        self.assertNotIn("uncertainty", self.columns())
        conn = db.connect(self.path)
        conn.close()
        self.assertTrue({"uncertainty", "probability_positive", "model_id",
                         "prediction_timestamp"} <= self.columns())

    def test_shadow_metrics_works_on_legacy_database(self):
        db.connect(self.path).close()
        result = store.shadow_metrics(self.path)
        self.assertEqual((result["predictions"], result["labeled_predictions"]), (0, 0))
