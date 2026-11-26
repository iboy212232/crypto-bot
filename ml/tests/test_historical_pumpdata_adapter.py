import json, unittest

from ml.ml_base.historical.adapters.pumpdata import PumpdataAdapter
from ml.ml_base.historical.contracts import ImportRequest


class TestPumpdataAdapter(unittest.TestCase):
    def test_describe(self):
        a = PumpdataAdapter()
        d = a.describe()
        self.assertEqual(d.source_id, "pumpdata_fun")

    def test_plan_rate_limit(self):
        a = PumpdataAdapter(daily_used=300)
        req = ImportRequest(source_id="pumpdata_fun", dataset_type="pumpfun_trades",
                            start="2024-01-01T00:00:00Z", end="2024-01-02T00:00:00Z",
                            max_requests=5)
        plan = a.plan(req)
        self.assertEqual(plan["status"], "RATE_LIMITED")

    def test_fetch_paid_blocked(self):
        a = PumpdataAdapter(http_get=lambda u: (200, {}, b"{}"))
        req = ImportRequest(source_id="pumpdata_fun", dataset_type="pumpfun_trades",
                            start="2024-01-01T00:00:00Z", end="2024-01-02T00:00:00Z",
                            allow_network=True)
        body, status = a.fetch_lookup("/launch/abc", req)
        self.assertEqual(status, "UNAVAILABLE_REQUIRES_PAID_ACCESS")

    def test_fetch_free_ok(self):
        def http_get(u):
            return 200, {}, json.dumps({"ok": True}).encode()
        a = PumpdataAdapter(http_get=http_get)
        req = ImportRequest(source_id="pumpdata_fun", dataset_type="pumpfun_trades",
                            start="2024-01-01T00:00:00Z", end="2024-01-02T00:00:00Z",
                            allow_network=True)
        body, status = a.fetch_lookup("/free/launch/abc", req)
        self.assertEqual(status, "OK")
        self.assertEqual(body, {"ok": True})

    def test_fetch_402(self):
        a = PumpdataAdapter(http_get=lambda u: (402, {}, b""))
        req = ImportRequest(source_id="pumpdata_fun", dataset_type="pumpfun_trades",
                            start="2024-01-01T00:00:00Z", end="2024-01-02T00:00:00Z",
                            allow_network=True)
        body, status = a.fetch_lookup("/free/x", req)
        self.assertEqual(status, "UNAVAILABLE_REQUIRES_PAID_ACCESS")

    def test_fetch_429(self):
        a = PumpdataAdapter(http_get=lambda u: (429, {}, b""))
        req = ImportRequest(source_id="pumpdata_fun", dataset_type="pumpfun_trades",
                            start="2024-01-01T00:00:00Z", end="2024-01-02T00:00:00Z",
                            allow_network=True)
        body, status = a.fetch_lookup("/free/x", req)
        self.assertEqual(status, "RATE_LIMITED")

    def test_daily_limit_not_exceeded(self):
        a = PumpdataAdapter(http_get=lambda u: (200, {}, b"{}"), daily_used=299)
        req = ImportRequest(source_id="pumpdata_fun", dataset_type="pumpfun_trades",
                            start="2024-01-01T00:00:00Z", end="2024-01-02T00:00:00Z",
                            allow_network=True, max_requests=5)
        a.fetch_lookup("/free/x", req)
        self.assertEqual(a.daily_used, 300)
        body, status = a.fetch_lookup("/free/y", req)
        self.assertEqual(status, "RATE_LIMITED")


if __name__ == "__main__":
    unittest.main()
