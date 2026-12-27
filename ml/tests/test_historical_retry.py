import unittest

from ml.ml_base.historical.retry import is_transient, retry_call


class TestHistoricalRetry(unittest.TestCase):
    def test_transient_classification(self):
        self.assertTrue(is_transient(429))
        self.assertTrue(is_transient(500))
        self.assertTrue(is_transient(408))
        self.assertFalse(is_transient(400))
        self.assertFalse(is_transient(404))

    def test_retry_call_success(self):
        calls = {"n": 0}
        def func():
            calls["n"] += 1
            if calls["n"] < 2:
                return (False, 500, None, None)
            return (True, 200, "ok", None)
        ok, status, result, exc = retry_call(func, max_attempts=3, sleep_fn=lambda x: None)
        self.assertTrue(ok)
        self.assertEqual(result, "ok")
        self.assertEqual(calls["n"], 2)

    def test_retry_call_no_retry_on_4xx(self):
        calls = {"n": 0}
        def func():
            calls["n"] += 1
            return (False, 404, None, None)
        ok, status, result, exc = retry_call(func, max_attempts=3, sleep_fn=lambda x: None)
        self.assertFalse(ok)
        self.assertEqual(calls["n"], 1)

    def test_retry_call_max_attempts(self):
        calls = {"n": 0}
        def func():
            calls["n"] += 1
            return (False, 500, None, None)
        ok, status, result, exc = retry_call(func, max_attempts=3, sleep_fn=lambda x: None)
        self.assertFalse(ok)
        self.assertEqual(calls["n"], 3)

    def test_retry_call_honours_retry_after(self):
        waits = []
        def func():
            return (False, 429, None, None, {"Retry-After": "7"})
        retry_call(func, max_attempts=2, sleep_fn=waits.append)
        self.assertEqual(waits, [7.0])


if __name__ == "__main__":
    unittest.main()
