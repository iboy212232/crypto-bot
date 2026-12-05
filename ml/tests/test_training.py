import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

try:
    import pandas
except ImportError:
    pandas = None

HAS_SKLEARN = find_spec("sklearn") is not None

from ml.ml_base.train import chronological_split, load_frame, train
from ml.ml_base.store import connect, record_decision, label_outcome
from test_store import FEATURES


@unittest.skipIf(pandas is None, "install optional ML requirements")
class TrainingTests(unittest.TestCase):
    def test_empty_dataset_has_stable_schema_and_refuses_training(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "empty.sqlite3"
            frame = load_frame(db)
            self.assertIn("mint", frame.columns)
            self.assertIn("labelled_at", frame.columns)
            with self.assertRaisesRegex(ValueError, "Not enough independent data"):
                train(db)

    def test_split_is_chronological_and_mint_disjoint(self):
        rows = [
            {"mint": f"mint-{i}", "ts": i, "target": float(i)}
            for i in range(50)
        ]
        rows.extend([
            {"mint": "mint-0", "ts": 100, "target": 2.0},
            {"mint": "mint-49", "ts": 101, "target": 3.0},
        ])
        frame = pandas.DataFrame(rows)
        train_rows, test_rows = chronological_split(frame)
        self.assertFalse(set(train_rows.mint) & set(test_rows.mint))
        self.assertLess(train_rows.ts.max(), test_rows.ts.min())

    def test_same_timestamp_mints_stay_in_one_side(self):
        rows = [{"mint": f"mint-{i}", "ts": i // 5, "target": 1.0} for i in range(50)]
        frame = pandas.DataFrame(rows)
        train_rows, test_rows = chronological_split(frame)
        self.assertFalse(set(train_rows.ts) & set(test_rows.ts))
        self.assertFalse(set(train_rows.mint) & set(test_rows.mint))

    def test_old_schema_rows_are_not_used_for_training(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            decision_id = record_decision("old-mint", FEATURES, db_path=db)
            label_outcome(decision_id, 2.0, "target", db_path=db)
            con = connect(db)
            try:
                con.execute("UPDATE decisions SET schema_version=1")
                con.commit()
            finally:
                con.close()
            self.assertEqual(len(load_frame(db)), 0)

    def test_holdout_only_trains_on_outcomes_available_before_test_start(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            for mint, ts, labelled_at in [
                ("a", 1, 3),
                ("b", 2, 4),  # Label exactly at the test boundary.
                ("c", 3, 5),
                ("d", 3.5, None),
                ("e", 4, 6),
                ("f", 4, 7),
            ]:
                decision_id = record_decision(mint, FEATURES, ts=ts, db_path=db)
                if labelled_at is not None:
                    label_outcome(decision_id, 2.0, "close", labelled_at, db_path=db)

            frame = load_frame(db)
            self.assertEqual(frame.labelled_at.tolist(), [3, 4, 5, 6, 7])
            train_rows, test_rows = chronological_split(frame)
            self.assertEqual(train_rows.mint.tolist(), ["a"])
            self.assertEqual(test_rows.mint.tolist(), ["e", "f"])

    @unittest.skipUnless(HAS_SKLEARN, "install optional ML requirements")
    def test_candidate_is_saved_only_after_holdout_beats_baseline(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            output = Path(directory) / "models"
            for index in range(150):
                signal = float(index % 5)
                features = dict(FEATURES, change_m5_pct=signal)
                decision_id = record_decision(
                    f"mint-{index}", features, ts=1000 + index, db_path=db
                )
                label_outcome(
                    decision_id, (signal - 2) * 5, "close",
                    labelled_at=1000.5 + index, db_path=db,
                )
            report = train(db, output)
            self.assertLess(report["mae"], report["baseline_mae"])
            self.assertTrue(report["candidate_only"])
            self.assertEqual(len(list(output.glob("candidate_*.joblib"))), 1)

    @unittest.skipUnless(HAS_SKLEARN, "install optional ML requirements")
    def test_candidate_that_only_matches_baseline_is_rejected(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = Path(directory) / "events.sqlite3"
            output = Path(directory) / "models"
            for index in range(150):
                decision_id = record_decision(
                    f"mint-{index}", FEATURES, ts=1000 + index, db_path=db
                )
                label_outcome(
                    decision_id, 0.0, "close", labelled_at=1000.5 + index, db_path=db
                )
            with self.assertRaisesRegex(ValueError, "did not beat baseline"):
                train(db, output)
            self.assertFalse(output.exists())


class PredictionPolicyTests(unittest.TestCase):
    def test_skipped_losses_still_count_as_opportunities(self):
        import pandas as pd
        from ml.ml_base.train import positive_prediction_holdout

        test_frame = pd.DataFrame({"mint": ["a", "b", "c"], "target": [9, -6, 3]})
        score = positive_prediction_holdout(test_frame, [1, -1, 0])
        self.assertEqual(score["selected_rows"], 1)
        self.assertEqual(score["baseline_pct_per_opportunity"], 2)
        self.assertEqual(score["filtered_pct_per_opportunity"], 3)
        self.assertAlmostEqual(score["delta_vs_same_coverage_pct_per_opportunity"], 7 / 3)
        self.assertFalse(score["sufficient_sample"])


if __name__ == "__main__":
    unittest.main()
