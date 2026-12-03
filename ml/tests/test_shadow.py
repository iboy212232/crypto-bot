import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ml.ml_base.schema import SCHEMA_VERSION
from ml.ml_base.shadow import on_paper_decision, on_paper_outcome, readiness
from ml.ml_base.store import connect, label_outcome, record_decision, shadow_metrics
from test_store import FEATURES


def seed_labeled(db, count):
    for index in range(count):
        decision_id = record_decision(
            f"mint-{index}", FEATURES, ts=1000 + index, db_path=db
        )
        label_outcome(decision_id, float(index % 7), "close", db_path=db)
    return decision_id


class ShadowLearningTests(unittest.TestCase):
    def test_readiness_reports_exact_data_gap(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            result = readiness(db)
        self.assertEqual(result, {
            "labeled_rows": 0, "labeled_mints": 0, "rows_needed": 100,
            "mints_needed": 50, "ready": False,
        })

    def test_prediction_is_persisted_only_when_a_candidate_exists(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            decision_id = record_decision("mint-A", FEATURES, db_path=db)
            with patch("ml.ml_base.shadow.latest_candidate", return_value=None):
                self.assertIsNone(on_paper_decision(decision_id, FEATURES, db))
            with patch("ml.ml_base.shadow.latest_candidate",
                       return_value=(Path("candidate-a.joblib"), "candidate-a.joblib")), \
                 patch("ml.ml_base.shadow.predict_candidate", return_value={
                     "estimated_net_return_pct": 4.0,
                     "action": "RESEARCH_ONLY", "can_place_trade": False,
                 }) as predict:
                result = on_paper_decision(decision_id, FEATURES, db)
            self.assertEqual(result["action"], "RESEARCH_ONLY")
            predict.assert_called_once()
            metrics = shadow_metrics(db)
            self.assertEqual(metrics["predictions"], 1)
            self.assertEqual(metrics["by_candidate"]["candidate-a.joblib"]["labeled_predictions"], 0)

    def test_training_waits_for_gates_then_runs_at_ten_row_checkpoints(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            last_id = seed_labeled(db, 99)
            self.assertEqual(on_paper_outcome(last_id, db)["training"], "waiting_for_data")
            # Add the 100th independent labeled token to meet both current gates.
            last_id = seed_labeled(db, 1)
            with patch("ml.ml_base.shadow.Thread") as thread:
                thread.return_value.start.return_value = None
                first = on_paper_outcome(last_id, db)
                self.assertEqual(first["training"], "queued")
                last_id = seed_labeled(db, 5)
                middle = on_paper_outcome(last_id, db)
                self.assertEqual(middle["training"], "waiting_for_next_checkpoint")
                last_id = seed_labeled(db, 5)
                next_run = on_paper_outcome(last_id, db)
                self.assertEqual(next_run["training"], "queued")
            self.assertEqual(thread.call_count, 2)

    def test_live_or_unlabeled_decision_cannot_trigger_training(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            decision_id = record_decision("mint-A", FEATURES, db_path=db)
            with patch("ml.ml_base.shadow.Thread") as thread:
                self.assertIsNone(on_paper_outcome(decision_id, db))
                thread.assert_not_called()


if __name__ == "__main__":
    unittest.main()
