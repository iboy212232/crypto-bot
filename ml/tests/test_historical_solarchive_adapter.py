import json, tempfile, unittest
from pathlib import Path

from ml.ml_base.historical.adapters.solarchive import SolArchiveAdapter
from ml.ml_base.historical.contracts import ImportRequest


class TestSolArchiveAdapter(unittest.TestCase):
    def test_describe(self):
        a = SolArchiveAdapter()
        d = a.describe()
        self.assertEqual(d.source_id, "solarchive")
        self.assertTrue(d.attribution_required)

    def test_check_access_mock(self):
        def http_get(url):
            return 200, {}, b"{}"
        a = SolArchiveAdapter(http_get=http_get)
        st = a.check_access()
        self.assertTrue(st.available)

    def test_plan_no_partitions(self):
        a = SolArchiveAdapter()
        req = ImportRequest(source_id="solarchive", dataset_type="transactions",
                            start="2020-10-01T00:00:00Z", end="2020-10-02T00:00:00Z")
        plan = a.plan(req)
        self.assertEqual(plan["partitions"], [])

    def test_parse_partition(self):
        a = SolArchiveAdapter()
        raw = json.dumps({"files": [{"file": "a.parquet", "size": 10, "checksum": "abc"}]}).encode()
        parsed = a.parse_partition(raw, {})
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["file"], "a.parquet")

    def test_fetch_partition_too_large(self):
        a = SolArchiveAdapter(http_get=lambda u: (200, {}, b"x" * 100))
        req = ImportRequest(source_id="solarchive", dataset_type="transactions",
                            start="2020-10-01T00:00:00Z", end="2020-10-02T00:00:00Z",
                            max_bytes=10)
        body, status = a.fetch_partition({"url": "http://x"}, req)
        self.assertEqual(status, "TOO_LARGE")

    def test_no_mass_download(self):
        # plan with max_partitions=1 returns at most 1
        a = SolArchiveAdapter()
        req = ImportRequest(source_id="solarchive", dataset_type="transactions",
                            start="2020-10-01T00:00:00Z", end="2020-10-02T00:00:00Z",
                            max_partitions=1, filters={"partitions": ["p1", "p2"]})
        plan = a.plan(req)
        self.assertEqual(len(plan["partitions"]), 1)


if __name__ == "__main__":
    unittest.main()
