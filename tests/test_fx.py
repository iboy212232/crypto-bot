import os
import unittest

import fx


class Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


def getter(data=None, fail=False):
    calls = []

    def g(url, params=None, timeout=None):
        calls.append(1)
        if fail:
            raise RuntimeError("down")
        return Resp(data)
    g.calls = calls
    return g


OK = {"solana": {"usd": 150.0, "eur": 140.0}}


class FxTests(unittest.TestCase):
    def setUp(self):
        fx._reset()

    def test_fetch_parses_usd_and_eur(self):
        r = fx.get_rates(now=1000.0, http_get=getter(OK))
        self.assertEqual((r["sol_usd"], r["sol_eur"], r["stale"]), (150.0, 140.0, False))

    def test_cache_within_60s(self):
        g = getter(OK)
        fx.get_rates(now=1000.0, http_get=g)
        fx.get_rates(now=1030.0, http_get=g)
        self.assertEqual(len(g.calls), 1)

    def test_failure_keeps_last_known_and_marks_age(self):
        fx.get_rates(now=1000.0, http_get=getter(OK))
        r = fx.get_rates(now=1061.0, http_get=getter(fail=True))
        self.assertEqual(r["sol_usd"], 150.0)
        self.assertGreaterEqual(r["age_sec"], 61)

    def test_stale_after_600s(self):
        fx.get_rates(now=1000.0, http_get=getter(OK))
        r = fx.get_rates(now=1700.0, http_get=getter(fail=True))
        self.assertTrue(r["stale"])

    def test_first_call_failure_gives_none(self):
        r = fx.get_rates(now=1000.0, http_get=getter(fail=True))
        self.assertIsNone(r["sol_usd"])
        self.assertIsNone(fx.convert(1, "USD", r))

    def test_eur_missing_usd_ok(self):
        r = fx.get_rates(now=1000.0, http_get=getter({"solana": {"usd": 150.0}}))
        self.assertEqual(r["sol_usd"], 150.0)
        self.assertIsNone(r["sol_eur"])
        self.assertIsNone(fx.convert(1, "EUR", r))

    def test_convert_sol_identity(self):
        r = fx.get_rates(now=1000.0, http_get=getter(fail=True))
        self.assertEqual(fx.convert(0.5, "sol", r), 0.5)
        self.assertEqual(fx.convert(2, "usd", {"sol_usd": 150.0}), 300.0)


if __name__ == "__main__":
    unittest.main()


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        fx._reset()

    def test_default_call_never_touches_network(self):
        from unittest.mock import patch
        with patch.object(fx, "_ensure_thread"), \
                patch.object(fx.requests, "get", side_effect=AssertionError("network")):
            r = fx.get_rates()
        self.assertIsNone(r["sol_usd"])

    def test_fetch_does_not_hold_lock(self):
        seen = []

        def g(url, params=None, timeout=None):
            seen.append(fx._lock.locked())
            return Resp(OK)
        fx.get_rates(now=1000.0, http_get=g)
        self.assertEqual(seen, [False])

    def test_background_thread_started_once(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {"FX_OFFLINE": ""}), patch.object(fx.threading, "Thread") as T:
            fx.get_rates()
            fx.get_rates()
        self.assertEqual(T.call_count, 1)
