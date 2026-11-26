import tempfile, unittest
from pathlib import Path

from ml.ml_base.historical.contracts import ImportRequest, ImportResult, NormalizedRecord


class TestHistoricalContracts(unittest.TestCase):
    def test_import_request_validation(self):
        r = ImportRequest(source_id="s", dataset_type="txs", start="2020-10-01T00:00:00Z", end="2020-10-02T00:00:00Z")
        ok, errs = r.validate()
        self.assertTrue(ok, errs)
        r2 = ImportRequest(source_id="s", dataset_type="txs", start="2020-10-02T00:00:00Z", end="2020-10-01T00:00:00Z")
        ok, errs = r2.validate()
        self.assertFalse(ok)
        r3 = ImportRequest(source_id="s", dataset_type="txs", start="2020-10-01T00:00:00Z", end="2020-10-02T00:00:00Z", max_records=5000, sample=True)
        ok, errs = r3.validate()
        self.assertFalse(ok)

    def test_normalized_record_defaults(self):
        nr = NormalizedRecord(record_id="r1", source_id="s", dataset_type="txs")
        d = nr.to_dict()
        self.assertEqual(d["schema_version"], 1)
        self.assertEqual(d["quality_flags"], [])

    def test_import_result_to_dict(self):
        ir = ImportResult(status="DRY_RUN", source_id="s", dataset_type="txs", requested_range="a..b")
        d = ir.to_dict()
        self.assertEqual(d["status"], "DRY_RUN")


if __name__ == "__main__":
    unittest.main()
