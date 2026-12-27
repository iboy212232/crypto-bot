import threading
import unittest

from ml.ml_base.market_cache import SourceBackoff, TTLCache


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class TTLCacheTests(unittest.TestCase):
    def test_hit_within_ttl_and_refetch_after(self):
        clock = Clock()
        cache = TTLCache(now=clock)
        calls = []
        fetch = lambda: calls.append(1) or "v"
        self.assertEqual(cache.get_or_fetch("k", 30, fetch), "v")
        self.assertEqual(cache.get_or_fetch("k", 30, fetch), "v")
        self.assertEqual(len(calls), 1)
        clock.t += 31
        cache.get_or_fetch("k", 30, fetch)
        self.assertEqual(len(calls), 2)
        self.assertEqual(cache.stats["hit"], 1)

    def test_none_is_not_cached(self):
        cache = TTLCache(now=Clock())
        calls = []
        fetch = lambda: calls.append(1) or None
        cache.get_or_fetch("k", 30, fetch)
        cache.get_or_fetch("k", 30, fetch)
        self.assertEqual(len(calls), 2)

    def test_exception_is_swallowed_and_counted(self):
        cache = TTLCache(now=Clock())

        def boom():
            raise RuntimeError("x")
        self.assertIsNone(cache.get_or_fetch("k", 30, boom))
        self.assertEqual(cache.stats["error"], 1)

    def test_concurrent_calls_share_one_fetch(self):
        cache = TTLCache()
        started, release, calls = threading.Event(), threading.Event(), []

        def slow():
            calls.append(1)
            started.set()
            release.wait(5)
            return "v"
        out = []
        t1 = threading.Thread(target=lambda: out.append(cache.get_or_fetch("k", 30, slow)))
        t1.start()
        started.wait(5)
        t2 = threading.Thread(target=lambda: out.append(cache.get_or_fetch("k", 30, slow)))
        t2.start()
        release.set()
        t1.join(5)
        t2.join(5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(out, ["v", "v"])

    def test_eviction_bounds_size(self):
        cache = TTLCache(now=Clock(), max_items=3)
        for i in range(10):
            cache.get_or_fetch(i, 30, lambda: "v")
        self.assertLessEqual(len(cache._data), 3)


class BackoffTests(unittest.TestCase):
    def test_blocked_until_expiry(self):
        clock = Clock()
        b = SourceBackoff(now=clock)
        self.assertFalse(b.blocked("gt"))
        b.penalize("gt", 60)
        self.assertTrue(b.blocked("gt"))
        clock.t += 61
        self.assertFalse(b.blocked("gt"))


if __name__ == "__main__":
    unittest.main()


class ObserverSourceOrderTests(unittest.TestCase):
    def _resp(self, status, payload=None):
        from unittest import mock
        r = mock.Mock()
        r.status_code = status
        r.json.return_value = payload or {}
        return r

    def test_dexscreener_first_and_cached(self):
        from unittest import mock
        from ml.ml_base import rejection_observer as ro
        ds = {"pairs": [{"priceUsd": "0.5", "liquidity": {"usd": 12345}}]}
        with mock.patch.object(ro.requests, "get", return_value=self._resp(200, ds)) as get:
            obs = ro.RejectionObserver(db_path=":memory:")
            self.assertEqual(obs._fetch_price("m", "pool1")[:2], (0.5, 12345.0))
            obs._fetch_price("m", "pool1")
        self.assertEqual(get.call_count, 1)  # a second response from the cache
        self.assertIn("dexscreener", get.call_args[0][0])

    def test_gecko_fallback_and_backoff_after_429(self):
        from unittest import mock
        from ml.ml_base import rejection_observer as ro
        gt = {"data": {"attributes": {"base_token_price_usd": "1.5", "reserve_in_usd": "999"}}}
        seq = [self._resp(200, {"pairs": []}), self._resp(200, gt)]
        with mock.patch.object(ro.requests, "get", side_effect=seq):
            obs = ro.RejectionObserver(db_path=":memory:")
            self.assertEqual(obs._fetch_price("m", "p")[:2], (1.5, 999.0))
        with mock.patch.object(ro.requests, "get", return_value=self._resp(429)) as get:
            obs = ro.RejectionObserver(db_path=":memory:")
            obs._fetch_price("m", "pa")
            obs._fetch_price("m", "pb")  # GT in backoff, DS empty -> without further GT queries
            urls = [c[0][0] for c in get.call_args_list]
        self.assertEqual(sum("geckoterminal" in u for u in urls), 1)
