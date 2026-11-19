import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from ml.ml_base.onchain import (
    ONCHAIN_VERSION,
    CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW, CONFIDENCE_UNKNOWN,
    SOURCE_GECKOTERMINAL, SOURCE_GMGM, SOURCE_RPC, SOURCE_ONCHAIN,
    DEFAULT_CACHE_TTL_SEC, DEFAULT_RATE_LIMIT_RPS,
    DEFAULT_CIRCUIT_FAILURE_THRESHOLD, DEFAULT_CIRCUIT_RESET_SEC,
    DEFAULT_RETRY_MAX, DEFAULT_RETRY_BASE_SEC, DEFAULT_FETCH_TIMEOUT_SEC,
    CircuitBreaker, RateLimiter, TTLCache, OnchainClient,
    OnchainSource, GeckoTerminalSource, GMGNSource, RPCSource,
    OnchainIntel, normalize_onchain_intel, fetch_onchain_intel,
    safe_fetch_onchain_intel, safe_onchain_intel, fetch_onchain,
    record_onchain_snapshot, save_onchain_snapshot, store_onchain_snapshot,
    get_onchain_snapshot, load_onchain_snapshot, latest_onchain_snapshot,
    onchain_summary, onchain_for_decision,
    OnchainIntelligence, OnchainIntelTracker, OnchainTracker,
)
from ml.ml_base.store import DEFAULT_DB, connect, record_rejection


class _FixtureFetcher:
    """Callable fetcher returning canned responses keyed by URL."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params, headers, timeout))
        return self.responses.get(url)


class CircuitBreakerTests(unittest.TestCase):
    def test_closed_allows(self):
        b = CircuitBreaker(failure_threshold=3, reset_timeout_sec=60)
        self.assertEqual(b.state, "closed")
        self.assertTrue(b.allow_request())
        b.record_success()
        self.assertEqual(b.state, "closed")

    def test_opens_after_failures(self):
        b = CircuitBreaker(failure_threshold=2, reset_timeout_sec=60)
        b.record_failure()
        self.assertEqual(b.state, "closed")
        b.record_failure()
        self.assertEqual(b.state, "open")
        self.assertFalse(b.allow_request())

    def test_half_open_after_reset(self):
        b = CircuitBreaker(failure_threshold=1, reset_timeout_sec=0.01)
        b.record_failure()
        self.assertEqual(b.state, "open")
        self.assertFalse(b.allow_request())
        time.sleep(0.02)
        self.assertTrue(b.allow_request())  # half-open allows one trial
        self.assertEqual(b.state, "half-open")
        b.record_success()
        self.assertEqual(b.state, "closed")

    def test_failure_in_half_open_reopens(self):
        b = CircuitBreaker(failure_threshold=1, reset_timeout_sec=0.01)
        b.record_failure()
        time.sleep(0.02)
        b.allow_request()  # half-open
        b.record_failure()
        self.assertEqual(b.state, "open")


class RateLimiterTests(unittest.TestCase):
    def test_acquire_immediately_when_tokens(self):
        rl = RateLimiter(rate_rps=100.0)
        self.assertEqual(rl.acquire(), 0.0)

    def test_acquire_waits_when_exhausted(self):
        rl = RateLimiter(rate_rps=1.0)
        rl.acquire()  # consume the single token
        wait = rl.acquire()
        self.assertGreater(wait, 0.0)


class TTLCacheTests(unittest.TestCase):
    def test_get_set_expire(self):
        c = TTLCache(ttl_sec=0.05, max_entries=100)
        c.set("k", "v")
        self.assertEqual(c.get("k"), "v")
        time.sleep(0.06)
        self.assertIsNone(c.get("k"))

    def test_eviction_under_pressure(self):
        c = TTLCache(ttl_sec=60, max_entries=3)
        c.set("a", 1)
        c.set("b", 2)
        c.set("c", 3)
        c.set("d", 4)  # should evict some
        self.assertEqual(c.get("d"), 4)


class OnchainClientTests(unittest.TestCase):
    def test_get_json_success_cached(self):
        responses = {"https://example.com/a": {"ok": True}}
        client = OnchainClient(fetcher=_FixtureFetcher(responses), cache_ttl_sec=60)
        r1 = client.get_json("https://example.com/a")
        r2 = client.get_json("https://example.com/a")
        self.assertEqual(r1, {"ok": True})
        self.assertEqual(r2, {"ok": True})
        self.assertEqual(len(client.fetcher.calls), 1)  # second served from cache

    def test_get_json_missing_returns_none(self):
        client = OnchainClient(fetcher=_FixtureFetcher({}))
        self.assertIsNone(client.get_json("https://example.com/missing"))

    def test_get_json_opens_circuit(self):
        # failure_threshold=1: first failure opens breaker, subsequent calls return None
        client = OnchainClient(fetcher=_FixtureFetcher({}),
                               breaker=CircuitBreaker(failure_threshold=1, reset_timeout_sec=60),
                               retry_max=1)
        self.assertIsNone(client.get_json("https://example.com/x"))
        self.assertEqual(client.breaker.state, "open")
        self.assertIsNone(client.get_json("https://example.com/x"))  # blocked by breaker


class OnchainSourceTests(unittest.TestCase):
    def test_base_returns_none(self):
        src = OnchainSource()
        self.assertEqual(src.name, "base")
        self.assertIsNone(src.fetch_token_intel("mint-A"))
        self.assertIsNone(src.fetch_pool_intel("pool-A"))
        self.assertIsNone(src.fetch_wallet_intel("wallet-A"))


class GeckoTerminalSourceTests(unittest.TestCase):
    def test_fetch_pool_intel_parsing(self):
        raw = {
            "data": {
                "attributes": {
                    "name": "TOKEN/SOL",
                    "base_token_price_usd": "0.001",
                    "reserve_in_usd": "50000",
                    "market_cap": "1000000",
                    "fdv": "2000000",
                    "price_change_percentage": {"m5": "5.0", "h1": "10.0", "h24": "20.0"},
                    "pool_created_at": "2026-01-01T00:00:00Z",
                    "transactions": {
                        "m5": {"buys": 10, "sells": 5, "buyers": 8, "sellers": 3},
                        "h24": {"buys": 100, "sells": 50, "volume": {"usd": "500000"}},
                    },
                },
                "relationships": {
                    "base_token": {"data": {"id": "solana_mintABC123"}},
                },
            }
        }
        fetcher = _FixtureFetcher({
            "https://api.geckoterminal.com/api/v2/networks/solana/pools/pool-1": raw,
        })
        src = GeckoTerminalSource(client=OnchainClient(fetcher=fetcher))
        intel = src.fetch_pool_intel("pool-1")
        self.assertIsNotNone(intel)
        self.assertEqual(intel["provider"], SOURCE_GECKOTERMINAL)
        self.assertEqual(intel["pool"], "pool-1")
        self.assertEqual(intel["mint"], "mintABC123")
        self.assertEqual(intel["name"], "TOKEN/SOL")
        self.assertAlmostEqual(intel["price_usd"], 0.001)
        self.assertAlmostEqual(intel["liquidity_usd"], 50000)
        self.assertAlmostEqual(intel["marketcap_usd"], 1000000)
        self.assertAlmostEqual(intel["fdv_usd"], 2000000)
        self.assertAlmostEqual(intel["price_change_m5_pct"], 5.0)
        self.assertEqual(intel["buys_24h"], 100)
        self.assertEqual(intel["sells_24h"], 50)
        self.assertAlmostEqual(intel["volume_24h_usd"], 500000)

    def test_fetch_pool_intel_empty_pool(self):
        src = GeckoTerminalSource()
        self.assertIsNone(src.fetch_pool_intel(""))
        self.assertIsNone(src.fetch_pool_intel(None))

    def test_fetch_pool_intel_fetch_failure(self):
        src = GeckoTerminalSource(client=OnchainClient(fetcher=_FixtureFetcher({})))
        self.assertIsNone(src.fetch_pool_intel("pool-1"))

    def test_fetch_token_intel_returns_none(self):
        src = GeckoTerminalSource()
        self.assertIsNone(src.fetch_token_intel("mint-A"))


class GMGNSourceTests(unittest.TestCase):
    def test_fetch_token_intel_parsing(self):
        info = {
            "kol_count": 3,
            "smart_money_count": 7,
            "bundler_rate": 0.15,
            "rug_ratio": 0.02,
            "holder_count": 500,
            "top_holder_pct": 12.5,
            "buy_fee_bps": 10,
            "sell_fee_bps": 10,
            "transfer_fee_bps": 0,
            "marketcap_usd": 900000,
            "fdv_usd": 1800000,
        }
        with patch("ml.ml_base.onchain.gmgn", create=True) as mock_gmgn:
            mock_gmgn.available.return_value = True
            mock_gmgn.token_info.return_value = info
            src = GMGNSource()
            intel = src.fetch_token_intel("mint-A")
            self.assertIsNotNone(intel)
            self.assertEqual(intel["provider"], SOURCE_GMGM)
            self.assertEqual(intel["mint"], "mint-A")
            self.assertEqual(intel["kol_count"], 3)
            self.assertEqual(intel["smart_money_count"], 7)
            self.assertAlmostEqual(intel["bundle_rate"], 0.15)
            self.assertAlmostEqual(intel["rug_ratio"], 0.02)
            self.assertEqual(intel["holder_count"], 500)
            self.assertAlmostEqual(intel["top_holder_pct"], 12.5)
            self.assertAlmostEqual(intel["buy_fee_bps"], 10)
            self.assertAlmostEqual(intel["sell_fee_bps"], 10)
            self.assertAlmostEqual(intel["transfer_fee_bps"], 0)
            self.assertAlmostEqual(intel["marketcap_usd"], 900000)

    def test_fetch_token_intel_unavailable(self):
        with patch("ml.ml_base.onchain.gmgn", create=True) as mock_gmgn:
            mock_gmgn.available.return_value = False
            src = GMGNSource()
            self.assertIsNone(src.fetch_token_intel("mint-A"))

    def test_fetch_wallet_intel_parsing(self):
        info = {
            "is_kol": True,
            "is_smart_money": False,
            "pnl_24h_pct": 25.0,
            "win_rate": 0.65,
            "labels": ["kol", "trader"],
        }
        with patch("ml.ml_base.onchain.gmgn", create=True) as mock_gmgn:
            mock_gmgn.available.return_value = True
            mock_gmgn.wallet_info.return_value = info
            src = GMGNSource()
            intel = src.fetch_wallet_intel("wallet-A")
            self.assertIsNotNone(intel)
            self.assertTrue(intel["is_kol"])
            self.assertFalse(intel["is_smart_money"])
            self.assertAlmostEqual(intel["pnl_24h_pct"], 25.0)
            self.assertAlmostEqual(intel["win_rate"], 0.65)
            self.assertEqual(intel["labels"], ["kol", "trader"])


class RPCSourceTests(unittest.TestCase):
    def test_fetch_token_intel_parsing(self):
        rpc_result = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "value": [
                    {"address": "addr1", "amount": "1000", "uiAmountString": "1000.0"},
                    {"address": "addr2", "amount": "100", "uiAmountString": "100.0"},
                ]
            },
        }
        # OnchainClient.get_json does GET; RPC uses _rpc_post (POST).  Patch _rpc_post.
        src = RPCSource(rpc_url="https://api.mainnet-beta.solana.com")
        with patch.object(src, "_rpc_post", return_value=rpc_result["result"]):
            intel = src.fetch_token_intel("mint-A")
            self.assertIsNotNone(intel)
            self.assertEqual(intel["provider"], SOURCE_RPC)
            self.assertEqual(intel["mint"], "mint-A")
            self.assertEqual(intel["holder_count"], 2)
            # top holder = 1000 / (1000+100) = 90.9%
            self.assertAlmostEqual(intel["top_holder_pct"], 90.909, places=1)

    def test_fetch_token_intel_rpc_error(self):
        src = RPCSource(rpc_url="https://api.mainnet-beta.solana.com")
        with patch.object(src, "_rpc_post", return_value=None):
            self.assertIsNone(src.fetch_token_intel("mint-A"))

    def test_fetch_pool_and_wallet_return_none(self):
        src = RPCSource()
        self.assertIsNone(src.fetch_pool_intel("pool-A"))
        self.assertIsNone(src.fetch_wallet_intel("wallet-A"))


class OnchainIntelTests(unittest.TestCase):
    def test_container_dict_and_attr(self):
        intel = OnchainIntel("mint-A", "pool-1", marketcap_usd=1000000, confidence=CONFIDENCE_HIGH)
        self.assertEqual(intel["mint"], "mint-A")
        self.assertEqual(intel.pool, "pool-1")
        self.assertEqual(intel.marketcap_usd, 1000000)
        self.assertEqual(intel.confidence, CONFIDENCE_HIGH)
        self.assertEqual(intel.onchain_version, ONCHAIN_VERSION)

    def test_to_dict_to_json(self):
        intel = OnchainIntel("mint-A", pool="pool-1", kol_count=3)
        d = intel.to_dict()
        self.assertEqual(d["mint"], "mint-A")
        self.assertEqual(d["kol_count"], 3)
        j = intel.to_json()
        self.assertIn("mint-A", j)

    def test_defaults(self):
        intel = OnchainIntel("mint-A")
        self.assertIsNone(intel.marketcap_usd)
        self.assertEqual(intel.confidence, CONFIDENCE_UNKNOWN)
        self.assertEqual(intel.sources, [])
        self.assertEqual(intel.kol_count, 0)
        self.assertEqual(intel.smart_money_count, 0)
        self.assertEqual(intel.bundle_count, 0)


class NormalizeOnchainIntelTests(unittest.TestCase):
    def test_merge_single_source(self):
        raws = [{"provider": SOURCE_GECKOTERMINAL, "marketcap_usd": 1000000,
                 "liquidity_usd": 50000, "mint": "mint-A", "pool": "pool-1"}]
        intel = normalize_onchain_intel("mint-A", "pool-1", raws)
        self.assertAlmostEqual(intel.marketcap_usd, 1000000)
        self.assertAlmostEqual(intel.liquidity_usd, 50000)
        self.assertEqual(intel.provider, SOURCE_GECKOTERMINAL)
        self.assertIn(SOURCE_GECKOTERMINAL, intel.sources)
        self.assertEqual(intel.confidence, CONFIDENCE_LOW)  # one source, many missing

    def test_merge_multiple_sources_union(self):
        raws = [
            {"provider": SOURCE_GECKOTERMINAL, "marketcap_usd": 1000000,
             "liquidity_usd": 50000},
            {"provider": SOURCE_GMGM, "kol_count": 3, "smart_money_count": 7,
             "bundler_rate": 0.1, "holder_count": 500},
        ]
        intel = normalize_onchain_intel("mint-A", "pool-1", raws)
        self.assertAlmostEqual(intel.marketcap_usd, 1000000)
        self.assertAlmostEqual(intel.liquidity_usd, 50000)
        self.assertEqual(intel.kol_count, 3)
        self.assertEqual(intel.smart_money_count, 7)
        self.assertAlmostEqual(intel.bundle_rate, 0.1)
        self.assertEqual(intel.holder_count, 500)
        self.assertEqual(set(intel.sources), {SOURCE_GECKOTERMINAL, SOURCE_GMGM})
        self.assertEqual(intel.confidence, CONFIDENCE_MEDIUM)

    def test_empty_raws_unknown_confidence(self):
        intel = normalize_onchain_intel("mint-A", None, [])
        self.assertEqual(intel.confidence, CONFIDENCE_UNKNOWN)
        self.assertEqual(intel.mint, "mint-A")
        self.assertIsNone(intel.pool)


class FetchOnchainIntelTests(unittest.TestCase):
    def test_fetch_with_mock_sources(self):
        class FakeSrc(OnchainSource):
            name = "fake"
            def fetch_token_intel(self, mint):
                return {"provider": "fake", "marketcap_usd": 42, "mint": mint}
            def fetch_pool_intel(self, pool):
                return {"provider": "fake", "liquidity_usd": 100}

        intel = fetch_onchain_intel("mint-A", "pool-1", sources=[FakeSrc()])
        self.assertAlmostEqual(intel.marketcap_usd, 42)
        self.assertAlmostEqual(intel.liquidity_usd, 100)
        self.assertEqual(intel.provider, "fake")
        self.assertEqual(intel.confidence, CONFIDENCE_LOW)

    def test_fetch_empty_mint(self):
        intel = fetch_onchain_intel("")
        self.assertEqual(intel.confidence, CONFIDENCE_UNKNOWN)
        self.assertEqual(intel.mint, "")

    def test_all_providers_fail(self):
        class FailingSrc(OnchainSource):
            name = "fail"
            def fetch_token_intel(self, mint):
                raise RuntimeError("boom")
            def fetch_pool_intel(self, pool):
                raise RuntimeError("boom")

        intel = fetch_onchain_intel("mint-A", sources=[FailingSrc()])
        self.assertEqual(intel.confidence, CONFIDENCE_UNKNOWN)
        self.assertEqual(intel.mint, "mint-A")


class SafeFetchTests(unittest.TestCase):
    def test_safe_never_raises(self):
        class ExplodingSrc(OnchainSource):
            name = "explode"
            def fetch_token_intel(self, mint):
                raise RuntimeError("kaboom")

        intel = safe_fetch_onchain_intel("mint-A", sources=[ExplodingSrc()])
        self.assertIsInstance(intel, OnchainIntel)
        self.assertEqual(intel.confidence, CONFIDENCE_UNKNOWN)

    def test_aliases(self):
        self.assertIs(safe_onchain_intel, safe_fetch_onchain_intel)
        self.assertIs(fetch_onchain, safe_fetch_onchain_intel)


class PersistenceTests(unittest.TestCase):
    def _db(self):
        d = tempfile.mkdtemp()
        return Path(d) / "onchain.sqlite3"

    def test_record_and_get(self):
        db = self._db()
        intel = OnchainIntel("mint-A", "pool-1", marketcap_usd=1000000,
                             fdv_usd=2000000, holder_count=500,
                             top_holder_pct=10.0, kol_count=3,
                             smart_money_count=7, bundle_count=2,
                             bundle_rate=0.1, rug_ratio=0.02,
                             buy_fee_bps=10, sell_fee_bps=10,
                             transfer_fee_bps=0, liquidity_usd=50000,
                             volume_24h_usd=500000, confidence=CONFIDENCE_HIGH,
                             provider=SOURCE_GECKOTERMINAL,
                             sources=[SOURCE_GECKOTERMINAL])
        sid = record_onchain_snapshot(intel, db_path=db)
        self.assertIsInstance(sid, str)
        row = get_onchain_snapshot(sid, db_path=db)
        self.assertIsNotNone(row)
        self.assertEqual(row["mint"], "mint-A")
        self.assertEqual(row["pool"], "pool-1")
        self.assertAlmostEqual(row["marketcap_usd"], 1000000)
        self.assertAlmostEqual(row["fdv_usd"], 2000000)
        self.assertEqual(row["holder_count"], 500)
        self.assertAlmostEqual(row["top_holder_pct"], 10.0)
        self.assertEqual(row["kol_count"], 3)
        self.assertEqual(row["smart_money_count"], 7)
        self.assertEqual(row["bundle_count"], 2)
        self.assertAlmostEqual(row["bundle_rate"], 0.1)
        self.assertEqual(row["confidence"], CONFIDENCE_HIGH)
        self.assertEqual(row["provider"], SOURCE_GECKOTERMINAL)
        sources = json.loads(row["sources_json"])
        self.assertEqual(sources, [SOURCE_GECKOTERMINAL])

    def test_record_dict_input(self):
        db = self._db()
        sid = record_onchain_snapshot(
            {"mint": "mint-B", "marketcap_usd": 500000, "confidence": CONFIDENCE_LOW},
            db_path=db,
        )
        row = get_onchain_snapshot(sid, db_path=db)
        self.assertEqual(row["mint"], "mint-B")
        self.assertAlmostEqual(row["marketcap_usd"], 500000)

    def test_latest_onchain_snapshot(self):
        db = self._db()
        record_onchain_snapshot(
            OnchainIntel("mint-C", confidence=CONFIDENCE_LOW, timestamp=100.0), db_path=db)
        record_onchain_snapshot(
            OnchainIntel("mint-C", confidence=CONFIDENCE_HIGH, timestamp=200.0), db_path=db)
        latest = latest_onchain_snapshot("mint-C", db_path=db)
        self.assertIsNotNone(latest)
        self.assertAlmostEqual(latest["ts"], 200.0)
        self.assertEqual(latest["confidence"], CONFIDENCE_HIGH)

    def test_latest_missing_returns_none(self):
        db = self._db()
        self.assertIsNone(latest_onchain_snapshot("nope", db_path=db))

    def test_onchain_summary(self):
        db = self._db()
        record_onchain_snapshot(
            OnchainIntel("mint-1", confidence=CONFIDENCE_HIGH), db_path=db)
        record_onchain_snapshot(
            OnchainIntel("mint-2", confidence=CONFIDENCE_LOW), db_path=db)
        record_onchain_snapshot(
            OnchainIntel("mint-3", confidence=CONFIDENCE_UNKNOWN), db_path=db)
        s = onchain_summary(db_path=db)
        self.assertEqual(s["total"], 3)
        self.assertEqual(s["high_confidence_count"], 1)
        self.assertEqual(s["low_confidence_count"], 1)
        self.assertEqual(s["unknown_confidence_count"], 1)
        self.assertIsNotNone(s["latest"])

    def test_aliases(self):
        self.assertIs(save_onchain_snapshot, record_onchain_snapshot)
        self.assertIs(store_onchain_snapshot, record_onchain_snapshot)
        self.assertIs(load_onchain_snapshot, get_onchain_snapshot)


class OnchainForDecisionTests(unittest.TestCase):
    def test_onchain_for_decision_persists(self):
        db = self._db_for_decision()
        class FakeSrc(OnchainSource):
            name = "fake"
            def fetch_token_intel(self, mint):
                return {"provider": "fake", "marketcap_usd": 777}
        result = onchain_for_decision("mint-D", "pool-D",
                                      sources=[FakeSrc()], db_path=db, persist=True)
        self.assertAlmostEqual(result["marketcap_usd"], 777)
        latest = latest_onchain_snapshot("mint-D", db_path=db)
        self.assertIsNotNone(latest)
        self.assertAlmostEqual(latest["marketcap_usd"], 777)

    def test_onchain_for_decision_no_persist(self):
        db = self._db_for_decision()
        class FakeSrc(OnchainSource):
            name = "fake2"
            def fetch_token_intel(self, mint):
                return {"provider": "fake2", "marketcap_usd": 555}
        result = onchain_for_decision("mint-E", sources=[FakeSrc()], db_path=db, persist=False)
        self.assertAlmostEqual(result["marketcap_usd"], 555)
        self.assertIsNone(latest_onchain_snapshot("mint-E", db_path=db))

    def _db_for_decision(self):
        d = tempfile.mkdtemp()
        return Path(d) / "decision.sqlite3"


class OnchainIntelligenceClassTests(unittest.TestCase):
    def test_oop_fetch_and_record(self):
        db = self._db_oop()
        class FakeSrc(OnchainSource):
            name = "oop"
            def fetch_token_intel(self, mint):
                return {"provider": "oop", "marketcap_usd": 123}
        eng = OnchainIntelligence(sources=[FakeSrc()], db_path=db, persist=True)
        intel = eng.fetch("mint-F", "pool-F")
        self.assertAlmostEqual(intel.marketcap_usd, 123)
        eng.record(intel)  # fetch() does not persist; record explicitly
        latest = eng.latest("mint-F")
        self.assertIsNotNone(latest)
        s = eng.summary()
        self.assertEqual(s["total"], 1)

    def test_oop_safe_fetch_never_raises(self):
        db = self._db_oop2()
        class Exploding(OnchainSource):
            name = "exp"
            def fetch_token_intel(self, mint):
                raise RuntimeError("nope")
        eng = OnchainIntelligence(sources=[Exploding()], db_path=db, persist=True)
        intel = eng.safe_fetch("mint-G")
        self.assertEqual(intel.confidence, CONFIDENCE_UNKNOWN)

    def test_aliases(self):
        self.assertIs(OnchainIntelTracker, OnchainIntelligence)
        self.assertIs(OnchainTracker, OnchainIntelligence)

    def _db_oop(self):
        d = tempfile.mkdtemp()
        return Path(d) / "oop.sqlite3"

    def _db_oop2(self):
        d = tempfile.mkdtemp()
        return Path(d) / "oop2.sqlite3"


class IntegrationWithRejectionsTests(unittest.TestCase):
    def test_onchain_does_not_interfere_with_rejections(self):
        db = self._db_int()
        rid = record_rejection(
            mint="mint-H", pool="pool-H", source="geckoterminal",
            stage="cheap_ok", reason_code="LIQUIDITY_TOO_LOW",
            reason_text="low liq", provider="geckoterminal",
            metadata={"liq": 100}, db_path=db,
        )
        intel = OnchainIntel("mint-H", "pool-H", marketcap_usd=999, confidence=CONFIDENCE_MEDIUM)
        sid = record_onchain_snapshot(intel, db_path=db)
        self.assertIsInstance(sid, str)
        con = connect(db)
        try:
            n_rej = con.execute("SELECT COUNT(*) FROM rejections").fetchone()[0]
            n_on = con.execute("SELECT COUNT(*) FROM onchain_snapshots").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(n_rej, 1)
        self.assertEqual(n_on, 1)

    def _db_int(self):
        d = tempfile.mkdtemp()
        return Path(d) / "int.sqlite3"


if __name__ == "__main__":
    unittest.main()
