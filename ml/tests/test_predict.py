import unittest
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
        with patch("ml.ml_base.predict.joblib.load", return_value=artifact):
            result = predict_candidate("not-read", FEATURES)
        self.assertEqual(result["estimated_net_return_pct"], 1.25)
        self.assertEqual(result["action"], "RESEARCH_ONLY")
        self.assertFalse(result["can_place_trade"])

    def test_incompatible_schema_is_rejected(self):
        from ml.ml_base.predict import predict_candidate

        with patch("ml.ml_base.predict.joblib.load", return_value={"schema_version": 1}):
            with self.assertRaisesRegex(ValueError, "incompatible"):
                predict_candidate("not-read", FEATURES)


if __name__ == "__main__":
    unittest.main()
