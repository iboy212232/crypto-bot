import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import joblib
    import pandas
except ImportError:
    joblib = pandas = None

from ml.ml_base.schema import SCHEMA_VERSION
from test_store import FEATURES


@unittest.skipIf(joblib is None or pandas is None, "install optional ML requirements")
class PredictionTests(unittest.TestCase):
    def test_prediction_is_always_research_only(self):
        from ml.ml_base.predict import predict_candidate

        class FakeModel:
            def predict(self, frame):
                return [1.25]

        artifact = {"model": FakeModel(), "schema_version": SCHEMA_VERSION, "report": {}}
        with patch("joblib.load", return_value=artifact):
            result = predict_candidate("not-read", FEATURES)
        self.assertEqual(result["estimated_net_return_pct"], 1.25)
        self.assertEqual(result["candidate_id"], "not-read")
        self.assertEqual(result["action"], "RESEARCH_ONLY")
        self.assertFalse(result["can_place_trade"])

    def test_incompatible_schema_is_rejected(self):
        from ml.ml_base.predict import predict_candidate

        with patch("joblib.load", return_value={"schema_version": 1}):
            with self.assertRaisesRegex(ValueError, "incompatible"):
                predict_candidate("not-read", FEATURES)

    def test_latest_candidate_skips_incompatible_and_rejected_artifacts(self):
        from ml.ml_base.predict import latest_candidate

        accepted = {
            "schema_version": SCHEMA_VERSION,
            "report": {"candidate_only": True, "auto_deploy": False,
                       "mae": 2.0, "baseline_mae": 3.0, "created_at": 20},
        }
        artifacts = {
            "candidate_old.joblib": accepted,
            "candidate_rejected.joblib": {
                **accepted, "report": {**accepted["report"], "mae": 4.0}
            },
            "candidate_schema.joblib": {**accepted, "schema_version": 1},
            "candidate_new.joblib": {
                **accepted, "report": {**accepted["report"], "created_at": 30}
            },
        }
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            for name in artifacts:
                (Path(directory) / name).touch()
            with patch("joblib.load", side_effect=lambda p: artifacts[Path(p).name]):
                candidate = latest_candidate(directory)
        self.assertEqual(
            candidate, (Path(directory) / "candidate_new.joblib", "candidate_new.joblib")
        )

    def test_latest_candidate_returns_none_when_directory_has_no_candidate(self):
        from ml.ml_base.predict import latest_candidate

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            self.assertIsNone(latest_candidate(directory))


if __name__ == "__main__":
    unittest.main()
