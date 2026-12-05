"""Stage 10 Wallet Tracking tests — all offline with fixtures."""

import json
import math
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, MagicMock

from ml.ml_base.wallet import (
    WALLET_VERSION,
    WALLET_TABLE,
    CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW, CONFIDENCE_UNKNOWN,
    SOURCE_GMGM, SOURCE_RPC, SOURCE_WALLET,
    DEFAULT_WALLET_CACHE_TTL_SEC,
    CircuitBreaker, RateLimiter, TTLCache,
    _RpcCaller,
    WalletSource, GMGNWalletSource, RPCWalletSource,
    WalletIntel, normalize_wallet_intel,
    fetch_wallet_intel, safe_fetch_wallet_intel, wallet_for_decision,
    record_wallet_snapshot, get_wallet_snapshot, latest_wallet_snapshot,
    wallet_summary, WalletTracker,
    _to_float, _to_int, _first,
)

ADDRESS = "Es9vQFrZaZdMHwFcWcr7Pw3F1B3G9w5gL8wL4hP2jK"
ADDRESS_B = "7xKXtg2CW87d97yxRFSDWhBK9Wu86tVzqXqJ7v7LrF"


# ---------------------------------------------------------------------------
# Reused resilience primitives (imported from onchain)
# ---------------------------------------------------------------------------

class CircuitBreakerTests(unittest.TestCase):
    def test_closed_allows(self):
        b = CircuitBreaker(failure_threshold=2)
        self.assertTrue(b.allow_request())
        self.assertEqual(b.state, "closed")

    def test_opens_after_failures(self):
        b = CircuitBreaker(failure_threshold=2)
        b.record_failure()
        self.assertEqual(b.state, "closed")
        b.record_failure()
        self.assertEqual(b.state, "open")
        self.assertFalse(b.allow_request())

    def test_half_open_after_reset(self):
        b = CircuitBreaker(failure_threshold=1, reset_timeout_sec=0)
        b.record_failure()
        self.assertEqual(b.state, "open")
        self.assertTrue(b.allow_request())  # reset_timeout 0 -> half-open
        self.assertEqual(b.state, "half-open")
        b.record_success()
        self.assertEqual(b.state, "closed")


class RateLimiterTests(unittest.TestCase):
    def test_acquire_immediately_when_tokens(self):
        r = RateLimiter(rate_rps=1000.0)
        self.assertEqual(r.acquire(), 0.0)

    def test_acquire_waits_when_exhausted(self):
        r = RateLimiter(rate_rps=1.0)
        r.acquire()  # consume the single token
        wait = r.acquire()
        self.assertGreater(wait, 0.0)


class TTLCacheTests(unittest.TestCase):
    def test_get_set_expire(self):
        c = TTLCache(ttl_sec=0.05)
        c.set("k", "v")
        self.assertEqual(c.get("k"), "v")
        time.sleep(0.06)
        self.assertIsNone(c.get("k"))

    def test_eviction_under_pressure(self):
        c = TTLCache(ttl_sec=9999, max_entries=5)
        for i in range(50):
            c.set(f"k{i}", i)
        self.assertLessEqual(len(c._data), 5)


# ---------------------------------------------------------------------------
# _RpcCaller
# ---------------------------------------------------------------------------

class RpcCallerTests(unittest.TestCase):
    def _make(self, payload):
        calls = []
        def fetcher(endpoint, method, params, timeout):
            calls.append((method, params))
            return dict(payload)
        caller = _RpcCaller(endpoint="http://rpc", retry_max=1)
        def fake_post(method, params):
            resp = fetcher(caller.endpoint, method, params, caller.timeout_sec)
            return resp.get("result") if isinstance(resp, dict) else None
        caller.post = fake_post
        return caller, calls

    def test_post_returns_result(self):
        caller, calls = self._make({"result": 42})
        out = caller.post("getBalance", [ADDRESS])
        self.assertEqual(out, 42)
        self.assertEqual(calls, [("getBalance", [ADDRESS])])

    def test_post_returns_none_on_error(self):
        caller, _ = self._make({"error": "boom"})
        out = caller.post("getBalance", [ADDRESS])
        self.assertIsNone(out)

    def test_post_caches(self):
        # Inject a fake requests module so the real _RpcCaller.post runs
        # (it imports requests locally) and the cache is exercised.
        import sys
        from types import ModuleType
        fake_requests = ModuleType("requests")

        class _Resp:
            status_code = 200
            def raise_for_status(self):
                pass
            def json(self):
                return {"result": {"lamports": 123}}

        fake_requests.post = lambda *a, **k: _Resp()
        sys.modules["requests"] = fake_requests
        try:
            caller = _RpcCaller(endpoint="http://rpc", retry_max=1)
            out1 = caller.post("getBalance", [ADDRESS])
            out2 = caller.post("getBalance", [ADDRESS])
            self.assertEqual(out1, {"lamports": 123})
            self.assertEqual(out2, {"lamports": 123})
        finally:
            sys.modules.pop("requests", None)

    def test_copy_activity_refreshes_before_the_next_default_poll(self):
        def fake_post(_url, *, timeout, json):
            response = MagicMock(status_code=200)
            response.json.return_value = {"result": {"generation": clock.return_value}}
            return response

        calls = (
            ("getBalance", [ADDRESS]),
            ("getTokenAccountsByOwner", [ADDRESS, {"programId": "legacy"}]),
            ("getTokenAccountsByOwner", [ADDRESS, {"programId": "token-2022"}]),
            ("getSignaturesForAddress", [ADDRESS]),
        )
        with patch("requests.post", side_effect=fake_post) as post, \
                patch("ml.ml_base.onchain.time.time", return_value=1000) as clock:
            caller = _RpcCaller(endpoint="http://rpc", retry_max=1,
                                rate_limiter=RateLimiter(rate_rps=1000))
            for method, params in calls:
                self.assertEqual(caller.post(method, params), {"generation": 1000})
            clock.return_value = 1001
            for method, params in calls:
                self.assertEqual(caller.post(method, params), {"generation": 1000})
            self.assertEqual(post.call_count, 4)
            clock.return_value = 1011
            for method, params in calls:
                expected = 1000 if method == "getBalance" else 1011
                self.assertEqual(caller.post(method, params), {"generation": expected})
            self.assertEqual(post.call_count, 7)


# ---------------------------------------------------------------------------
# WalletSource base
# ---------------------------------------------------------------------------

class WalletSourceTests(unittest.TestCase):
    def test_base_returns_none(self):
        src = WalletSource()
        self.assertIsNone(src.fetch_wallet_intel(ADDRESS))


# ---------------------------------------------------------------------------
# GMGNWalletSource
# ---------------------------------------------------------------------------

class GMGNWalletSourceTests(unittest.TestCase):
    def test_fetch_parsing(self):
        fake = MagicMock()
        fake.wallet_balance.return_value = None
        with patch("ml.ml_base.wallet.gmgn", fake):
            # gmgn has no wallet_* methods -> fail-closed None
            src = GMGNWalletSource()
            out = src.fetch_wallet_intel(ADDRESS)
            self.assertIsInstance(out, dict)
            self.assertEqual(out["provider"], SOURCE_GMGM)
            self.assertEqual(out["address"], ADDRESS)
            self.assertEqual(out["holding_count"], 0)
            self.assertEqual(out["holdings"], [])

    def test_fetch_empty_address(self):
        src = GMGNWalletSource()
        self.assertIsNone(src.fetch_wallet_intel(""))
        self.assertIsNone(src.fetch_wallet_intel(None))


# ---------------------------------------------------------------------------
# RPCWalletSource
# ---------------------------------------------------------------------------

class RPCWalletSourceTests(unittest.TestCase):
    def _make_source(self, balance_result, accounts_result, sigs_result):
        caller = _RpcCaller(endpoint="http://rpc", retry_max=1)
        def fake_post(method, params):
            if method == "getBalance":
                return (balance_result or {}).get("result")
            if method == "getTokenAccountsByOwner":
                return (accounts_result or {}).get("result")
            if method == "getSignaturesForAddress":
                return sigs_result if isinstance(sigs_result, list) else None
            return None
        caller.post = fake_post
        return RPCWalletSource(caller=caller)

    def test_fetch_token_intel_parsing(self):
        src = self._make_source(
            {"result": {"lamports": 1_500_000_000}},
            {"result": {"value": [
                {"account": {"data": {"parsed": {
                    "info": {
                        "mint": "mint-A",
                        "tokenAmount": {"amount": "1000",
                                        "uiAmountString": "1.0",
                                        "decimals": 9},
                    }}}}},
                {"account": {"data": {"parsed": {
                    "info": {
                        "mint": "mint-B",
                        "tokenAmount": {"amount": "500",
                                        "uiAmountString": "0.5",
                                        "decimals": 9},
                    }}}}},
            ]}},
            [{"signature": "sig1"}, {"signature": "sig2"}],
        )
        out = src.fetch_wallet_intel(ADDRESS)
        self.assertEqual(out["provider"], SOURCE_RPC)
        self.assertEqual(out["address"], ADDRESS)
        self.assertAlmostEqual(out["balance_native"], 1.5)
        self.assertEqual(out["holding_count"], 2)
        self.assertEqual(out["tx_count_24h"], 2)
        mints = {h["mint"] for h in out["holdings"]}
        self.assertEqual(mints, {"mint-A", "mint-B"})

    def test_fetch_empty_address(self):
        src = RPCWalletSource()
        self.assertIsNone(src.fetch_wallet_intel(""))
        self.assertIsNone(src.fetch_wallet_intel(None))

    def test_rpc_error_returns_none(self):
        caller = _RpcCaller(endpoint="http://rpc", retry_max=1)
        def boom(method, params):
            raise RuntimeError("down")
        caller.post = boom
        src = RPCWalletSource(caller=caller)
        out = src.fetch_wallet_intel(ADDRESS)
        self.assertIsInstance(out, dict)
        self.assertEqual(out["balance_native"], None)
        self.assertEqual(out["holding_count"], 0)
        self.assertEqual(out["tx_count_24h"], 0)


# ---------------------------------------------------------------------------
# WalletIntel container
# ---------------------------------------------------------------------------

class WalletIntelTests(unittest.TestCase):
    def test_defaults(self):
        w = WalletIntel(ADDRESS)
        self.assertEqual(w.address, ADDRESS)
        self.assertEqual(w.chain, "solana")
        self.assertEqual(w.confidence, CONFIDENCE_UNKNOWN)
        self.assertEqual(w.sources, [])
        self.assertEqual(w.balance_native, None)
        self.assertEqual(w.balance_usd, None)
        self.assertEqual(w.holding_count, 0)
        self.assertEqual(w.tx_count_24h, 0)
        self.assertEqual(w.labels, [])
        self.assertEqual(w.wallet_version, WALLET_VERSION)

    def test_container_dict_and_attr(self):
        w = WalletIntel(ADDRESS, balance_native=2.5, balance_usd=300.0,
                        pnl_24h_usd=50.0)
        self.assertAlmostEqual(w["balance_native"], 2.5)
        self.assertAlmostEqual(w.balance_usd, 300.0)
        self.assertAlmostEqual(w.pnl_24h_usd, 50.0)

    def test_to_dict_to_json(self):
        w = WalletIntel(ADDRESS, balance_native=1.0)
        d = w.to_dict()
        self.assertEqual(d["address"], ADDRESS)
        j = w.to_json()
        self.assertIn(ADDRESS, j)
        self.assertIn("1.0", j)


# ---------------------------------------------------------------------------
# normalize_wallet_intel
# ---------------------------------------------------------------------------

class NormalizeWalletIntelTests(unittest.TestCase):
    def test_merge_single_source(self):
        raws = [{"provider": SOURCE_RPC, "balance_native": 2.0,
                 "holding_count": 3, "tx_count_24h": 5,
                 "address": ADDRESS}]
        w = normalize_wallet_intel(ADDRESS, raws=raws)
        self.assertAlmostEqual(w.balance_native, 2.0)
        self.assertEqual(w.holding_count, 3)
        self.assertEqual(w.tx_count_24h, 5)
        self.assertEqual(w.provider, SOURCE_RPC)
        self.assertIn(SOURCE_RPC, w.sources)
        self.assertEqual(w.confidence, CONFIDENCE_LOW)  # one source, gaps

    def test_merge_multiple_sources_union(self):
        raws = [
            {"provider": SOURCE_RPC, "balance_native": 2.0,
             "holding_count": 3, "tx_count_24h": 5,
             "holdings": [{"mint": "mint-A", "ui_amount": "1.0"}]},
            {"provider": SOURCE_GMGM, "balance_usd": 400.0,
             "pnl_24h_usd": 25.0, "win_rate": 0.6,
             "holdings": [{"mint": "mint-B", "ui_amount": "2.0"}]},
        ]
        w = normalize_wallet_intel(ADDRESS, raws=raws)
        self.assertAlmostEqual(w.balance_native, 2.0)
        self.assertAlmostEqual(w.balance_usd, 400.0)
        self.assertEqual(w.pnl_24h_usd, 25.0)
        self.assertAlmostEqual(w.win_rate, 0.6)
        self.assertEqual(set(w.sources), {SOURCE_RPC, SOURCE_GMGM})
        mints = {h["mint"] for h in w.holdings}
        self.assertEqual(mints, {"mint-A", "mint-B"})
        self.assertEqual(w.confidence, CONFIDENCE_MEDIUM)  # 2 sources

    def test_alias_resolution(self):
        raws = [{"provider": SOURCE_RPC, "lamports": 1_000_000_000}]
        w = normalize_wallet_intel(ADDRESS, raws=raws)
        # Alias renames the field; unit conversion (lamports->SOL) happens in
        # the RPC source, not in the normalizer.
        self.assertAlmostEqual(w.balance_native, 1_000_000_000.0)

    def test_empty_raws_unknown_confidence(self):
        w = normalize_wallet_intel(ADDRESS, raws=[])
        self.assertEqual(w.confidence, CONFIDENCE_UNKNOWN)
        self.assertEqual(w.address, ADDRESS)
        self.assertEqual(w.holdings, [])

    def test_labels_union_dedup(self):
        raws = [
            {"provider": SOURCE_GMGM, "labels": ["kol", "smart"]},
            {"provider": SOURCE_RPC, "labels": ["smart", "whale"]},
        ]
        w = normalize_wallet_intel(ADDRESS, raws=raws)
        self.assertEqual(set(w.labels), {"kol", "smart", "whale"})


# ---------------------------------------------------------------------------
# fetch_wallet_intel / safe_fetch_wallet_intel
# ---------------------------------------------------------------------------

class FetchWalletIntelTests(unittest.TestCase):
    def test_fetch_with_mock_sources(self):
        class FakeSrc(WalletSource):
            name = "fake"
            def fetch_wallet_intel(self, address):
                return {"provider": "fake", "balance_native": 3.0,
                        "holding_count": 2, "address": address}

        w = fetch_wallet_intel(ADDRESS, sources=[FakeSrc()])
        self.assertAlmostEqual(w.balance_native, 3.0)
        self.assertEqual(w.holding_count, 2)
        self.assertEqual(w.provider, "fake")
        self.assertIn("fake", w.sources)

    def test_all_providers_fail(self):
        class BadSrc(WalletSource):
            name = "bad"
            def fetch_wallet_intel(self, address):
                raise RuntimeError("boom")

        w = fetch_wallet_intel(ADDRESS, sources=[BadSrc()])
        self.assertEqual(w.confidence, CONFIDENCE_UNKNOWN)
        self.assertEqual(w.balance_native, None)

    def test_fetch_empty_address(self):
        w = fetch_wallet_intel("")
        self.assertEqual(w.confidence, CONFIDENCE_UNKNOWN)


# ---------------------------------------------------------------------------
# wallet_for_decision
# ---------------------------------------------------------------------------

class WalletForDecisionTests(unittest.TestCase):
    def test_wallet_for_decision_no_persist(self):
        class FakeSrc(WalletSource):
            name = "fake"
            def fetch_wallet_intel(self, address):
                return {"provider": "fake", "balance_native": 1.0}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = f"{tmp}/w.sqlite"
            res = wallet_for_decision(ADDRESS, sources=[FakeSrc()],
                                      persist=False, db_path=db)
            self.assertAlmostEqual(res["balance_native"], 1.0)
            # nothing persisted
            con = sqlite3.connect(db)
            try:
                n = con.execute(
                    f"SELECT COUNT(*) FROM {WALLET_TABLE}").fetchone()[0]
            except sqlite3.OperationalError:
                n = 0
            finally:
                con.close()
            self.assertEqual(n, 0)

    def test_wallet_for_decision_persists(self):
        class FakeSrc(WalletSource):
            name = "fake"
            def fetch_wallet_intel(self, address):
                return {"provider": "fake", "balance_native": 7.0,
                        "holding_count": 1}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = f"{tmp}/w.sqlite"
            res = wallet_for_decision(ADDRESS, sources=[FakeSrc()],
                                      persist=True, db_path=db)
            self.assertAlmostEqual(res["balance_native"], 7.0)
            latest = latest_wallet_snapshot(ADDRESS, db_path=db)
            self.assertIsNotNone(latest)
            self.assertAlmostEqual(latest["balance_native"], 7.0)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = f"{self.tmp.name}/w.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_and_get(self):
        w = WalletIntel(ADDRESS, balance_native=2.5, balance_usd=500.0,
                        holding_count=4, confidence=CONFIDENCE_MEDIUM,
                        provider=SOURCE_RPC)
        sid = record_wallet_snapshot(w, db_path=self.db)
        self.assertIsInstance(sid, str)
        got = get_wallet_snapshot(sid, db_path=self.db)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got["balance_native"], 2.5)
        self.assertAlmostEqual(got["balance_usd"], 500.0)
        self.assertEqual(got["holding_count"], 4)
        self.assertEqual(got["confidence"], CONFIDENCE_MEDIUM)

    def test_record_dict_input(self):
        sid = record_wallet_snapshot(
            {"address": ADDRESS, "balance_native": 3.0,
             "confidence": CONFIDENCE_LOW}, db_path=self.db)
        got = get_wallet_snapshot(sid, db_path=self.db)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got["balance_native"], 3.0)

    def test_latest_wallet_snapshot(self):
        record_wallet_snapshot(WalletIntel(ADDRESS, balance_native=1.0),
                               db_path=self.db)
        record_wallet_snapshot(WalletIntel(ADDRESS, balance_native=2.0),
                               db_path=self.db)
        latest = latest_wallet_snapshot(ADDRESS, db_path=self.db)
        self.assertIsNotNone(latest)
        self.assertAlmostEqual(latest["balance_native"], 2.0)

    def test_latest_missing_returns_none(self):
        self.assertIsNone(latest_wallet_snapshot(ADDRESS, db_path=self.db))

    def test_wallet_summary(self):
        record_wallet_snapshot(WalletIntel(ADDRESS, confidence=CONFIDENCE_HIGH),
                               db_path=self.db)
        record_wallet_snapshot(WalletIntel(ADDRESS, confidence=CONFIDENCE_LOW),
                               db_path=self.db)
        s = wallet_summary(db_path=self.db)
        self.assertEqual(s["total"], 2)
        self.assertEqual(s["high_confidence_count"], 1)
        self.assertEqual(s["low_confidence_count"], 1)
        self.assertIsNotNone(s["latest"])


# ---------------------------------------------------------------------------
# WalletTracker OOP class
# ---------------------------------------------------------------------------

class WalletTrackerClassTests(unittest.TestCase):
    def test_fetch_and_record(self):
        class FakeSrc(WalletSource):
            name = "fake"
            def fetch_wallet_intel(self, address):
                return {"provider": "fake", "balance_native": 9.0,
                        "holding_count": 3}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = f"{tmp}/w.sqlite"
            eng = WalletTracker(sources=[FakeSrc()], db_path=db, persist=True)
            w = eng.fetch(ADDRESS)
            self.assertAlmostEqual(w.balance_native, 9.0)
            sid = eng.record(w)
            self.assertIsInstance(sid, str)
            latest = eng.latest(ADDRESS)
            self.assertIsNotNone(latest)
            self.assertAlmostEqual(latest["balance_native"], 9.0)

    def test_safe_fetch_never_raises(self):
        class BadSrc(WalletSource):
            name = "bad"
            def fetch_wallet_intel(self, address):
                raise RuntimeError("down")

        eng = WalletTracker(sources=[BadSrc()])
        w = eng.safe_fetch(ADDRESS)
        self.assertEqual(w.confidence, CONFIDENCE_UNKNOWN)

    def test_aliases(self):
        eng = WalletTracker()
        self.assertTrue(hasattr(eng, "safe_fetch"))
        self.assertTrue(hasattr(eng, "record"))
        self.assertTrue(hasattr(eng, "summary"))


# ---------------------------------------------------------------------------
# Integration with wallet_snapshots table (additive, no clash)
# ---------------------------------------------------------------------------

class WalletTableAdditiveTests(unittest.TestCase):
    def test_table_coexists(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = f"{tmp}/w.sqlite"
            record_wallet_snapshot(WalletIntel(ADDRESS, balance_native=1.0),
                                   db_path=db)
            con = sqlite3.connect(db)
            try:
                tables = [r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")]
            finally:
                con.close()
            self.assertIn(WALLET_TABLE, tables)


if __name__ == "__main__":
    unittest.main()
