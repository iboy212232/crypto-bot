import json, tempfile, unittest
from pathlib import Path

from ml.ml_base.historical.contracts import ImportRequest
from ml.ml_base.historical.adapters.solarchive import SolArchiveAdapter
from ml.ml_base.historical.import_manager import run_import


class TestImportManager(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_dry_run_no_network(self):
        a = SolArchiveAdapter()
        req = ImportRequest(source_id="solarchive", dataset_type="transactions",
                            start="2020-10-01T00:00:00Z", end="2020-10-02T00:00:00Z",
                            dry_run=True, allow_network=False, target_dir=str(self.d))
        res = run_import(a, req)
        self.assertEqual(res.status, "DRY_RUN")

    def test_invalid_request(self):
        a = SolArchiveAdapter()
        req = ImportRequest(source_id="solarchive", dataset_type="transactions",
                            start="2020-10-02T00:00:00Z", end="2020-10-01T00:00:00Z",
                            target_dir=str(self.d))
        res = run_import(a, req)
        self.assertEqual(res.status, "SOURCE_ERROR")

    def test_run_with_mock_partition(self):
        def http_get(url):
            return 200, {}, json.dumps({"files": [{"file": "a.parquet", "size": 3}]}).encode()
        a = SolArchiveAdapter(http_get=http_get)
        req = ImportRequest(source_id="solarchive", dataset_type="transactions",
                            start="2020-10-01T00:00:00Z", end="2020-10-02T00:00:00Z",
                            dry_run=False, allow_network=True, max_partitions=1,
                            target_dir=str(self.d),
                            filters={"partitions": [{"id": "p1", "url": "http://x/index.json", "name": "part1"}]})
        res = run_import(a, req)
        self.assertIn(res.status, ("SUCCESS", "NO_DATA", "PARTIAL"))
        # manifest written
        mdir = self.d / "manifests"
        self.assertTrue(mdir.exists())
        self.assertGreaterEqual(len(list(mdir.glob("*.json"))), 1)

    def test_resume_skips_completed(self):
        def http_get(url):
            return 200, {}, json.dumps({"files": [{"file": "a.parquet", "size": 3}]}).encode()
        a = SolArchiveAdapter(http_get=http_get)
        req = ImportRequest(source_id="solarchive", dataset_type="transactions",
                            start="2020-10-01T00:00:00Z", end="2020-10-02T00:00:00Z",
                            dry_run=False, allow_network=True, max_partitions=1,
                            target_dir=str(self.d),
                            filters={"partitions": [{"id": "p1", "url": "http://x/index.json", "name": "part1"}]})
        run_import(a, req)
        # second run should skip completed partition
        calls = {"n": 0}
        orig_fetch = a.fetch_partition
        def counting_fetch(part, request):
            calls["n"] += 1
            return orig_fetch(part, request)
        a.fetch_partition = counting_fetch
        res2 = run_import(a, req)
        self.assertEqual(calls["n"], 0)


if __name__ == "__main__":
    unittest.main()
