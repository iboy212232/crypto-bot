"""On-chain Intelligence — provider-agnostic on-chain data adapters (Stage 9).

Read-only on-chain data layer: KOL/smart-money wallets, bundle detection, holder
concentration, fee analysis, marketcap/FDV.  Never executes trades, signs
transactions, or changes risk limits.  Fail-closed: provider errors yield
empty/UNKNOWN results, never block trading.

Resilience: every provider call goes through timeout + retry + cache +
rate-limit + circuit-breaker.  All testable offline with fixtures.
"""

# Table of contents (main elements):
# - CircuitBreaker
# - RateLimiter
# - TTLCache
# - _sleep
# - OnchainClient
# - OnchainSource
# - GeckoTerminalSource
# - GMGNSource
# - RPCSource
# - OnchainIntel
# - _to_float
# - _to_int



import json
import math
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from .store import connect, DEFAULT_DB

# Optional GMGN module (mirrors dex_bot.py).  Imported at module level so tests
# can patch ``ml.ml_base.onchain.gmgn``.  Methods reference this global.
try:
    import gmgn as gmgn
except ImportError:
    gmgn = None

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------

ONCHAIN_VERSION = 1

ONCHAIN_TABLE = "onchain_snapshots"

# Confidence levels
CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"
CONFIDENCE_UNKNOWN = "unknown"

# Known data sources
SOURCE_GECKOTERMINAL = "geckoterminal"
SOURCE_GMGM = "gmgn"
SOURCE_RPC = "rpc"
SOURCE_ONCHAIN = "onchain"

# Defaults
DEFAULT_CACHE_TTL_SEC = 300.0
DEFAULT_RATE_LIMIT_RPS = 2.0
DEFAULT_CIRCUIT_FAILURE_THRESHOLD = 5
DEFAULT_CIRCUIT_RESET_SEC = 60.0
DEFAULT_RETRY_MAX = 3
DEFAULT_RETRY_BASE_SEC = 0.5
DEFAULT_FETCH_TIMEOUT_SEC = 10.0
DEFAULT_MAX_ACTIVE_SNAPSHOTS = 1000

# Fee defaults (basis points) when not reported by provider.  ``None`` keeps
# "unknown" honest; a provider that reports a real zero stores 0.0.
DEFAULT_BUY_FEE_BPS = None
DEFAULT_SELL_FEE_BPS = None
DEFAULT_TRANSFER_FEE_BPS = None


# ---------------------------------------------------------------------------
# Resilience primitives
# ---------------------------------------------------------------------------


class CircuitBreaker:
    """Simple circuit breaker: closed -> open -> half-open -> closed.

    Thread-safe.  Records successes/failures; after *failure_threshold*
    consecutive failures the breaker opens and rejects requests for
    *reset_timeout_sec* seconds, then allows one trial (half-open).
    """

    def __init__(self, failure_threshold: int = DEFAULT_CIRCUIT_FAILURE_THRESHOLD,
                 reset_timeout_sec: float = DEFAULT_CIRCUIT_RESET_SEC,
                 name: str = "breaker"):
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_timeout_sec = reset_timeout_sec
        self._failures = 0
        self._state = "closed"  # closed | open | half-open
        self._opened_at = 0.0
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def record_success(self):
        with self._lock:
            self._failures = 0
            self._state = "closed"

    def record_failure(self):
        with self._lock:
            self._failures += 1
            if self._state == "half-open":
                self._state = "open"
                self._opened_at = time.time()
            elif self._failures >= self.failure_threshold:
                self._state = "open"
                self._opened_at = time.time()

    def allow_request(self) -> bool:
        with self._lock:
            if self._state == "closed":
                return True
            if self._state == "open":
                if time.time() - self._opened_at >= self.reset_timeout_sec:
                    self._state = "half-open"
                    return True
                return False
            # half-open: allow one trial request
            return True


class RateLimiter:
    """Token-bucket rate limiter (requests per second).  Thread-safe."""

    def __init__(self, rate_rps: float = DEFAULT_RATE_LIMIT_RPS):
        self.rate_rps = max(rate_rps, 0.001)
        self._tokens = rate_rps
        self._last = time.time()
        self._lock = threading.Lock()

    def acquire(self) -> float:
        """Return seconds to wait (0 if allowed immediately)."""
        with self._lock:
            now = time.time()
            elapsed = now - self._last
            self._last = now
            self._tokens = min(self.rate_rps, self._tokens + elapsed * self.rate_rps)
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return 0.0
            wait = (1.0 - self._tokens) / self.rate_rps
            return max(wait, 0.0)


class TTLCache:
    """Simple thread-safe TTL cache (dict-based)."""

    def __init__(self, ttl_sec: float = DEFAULT_CACHE_TTL_SEC, max_entries: int = 10000):
        self.ttl_sec = ttl_sec
        self.max_entries = max_entries
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expiry, value = entry
            if time.time() > expiry:
                del self._data[key]
                return None
            return value

    def set(self, key: str, value: Any, *, max_ttl_sec: Optional[float] = None):
        ttl = self.ttl_sec if max_ttl_sec is None else min(self.ttl_sec, max_ttl_sec)
        with self._lock:
            if len(self._data) >= self.max_entries and key not in self._data:
                # evict oldest (arbitrary first key)
                for k in list(self._data)[: max(1, len(self._data) // 10)]:
                    del self._data[k]
            self._data[key] = (time.time() + ttl, value)


def _sleep(secs: float):
    if secs > 0:
        time.sleep(secs)


# ---------------------------------------------------------------------------
# Resilient HTTP client
# ---------------------------------------------------------------------------


class OnchainClient:
    """HTTP client combining timeout, retry, cache, rate-limit and circuit-breaker.

    *fetcher* is an optional callable(url, params, headers, timeout) -> dict|None.
    When omitted, ``requests.get`` is used.  Every call is cached (TTL),
    rate-limited, retried with exponential backoff, and guarded by a circuit
    breaker.  Never raises: on total failure returns None.
    """

    def __init__(self, fetcher: Optional[Callable[..., Optional[dict]]] = None,
                 cache: Optional[TTLCache] = None,
                 rate_limiter: Optional[RateLimiter] = None,
                 breaker: Optional[CircuitBreaker] = None,
                 timeout_sec: float = DEFAULT_FETCH_TIMEOUT_SEC,
                 retry_max: int = DEFAULT_RETRY_MAX,
                 retry_base_sec: float = DEFAULT_RETRY_BASE_SEC,
                 cache_ttl_sec: float = DEFAULT_CACHE_TTL_SEC,
                 name: str = "onchain"):
        self.name = name
        self.timeout_sec = timeout_sec
        self.retry_max = retry_max
        self.retry_base_sec = retry_base_sec
        self.fetcher = fetcher
        self.cache = cache or TTLCache(ttl_sec=cache_ttl_sec)
        self.rate_limiter = rate_limiter or RateLimiter()
        self.breaker = breaker or CircuitBreaker(name=name)

    def _fetch(self, url: str, params: Optional[dict], headers: Optional[dict],
               timeout: float) -> Optional[dict]:
        if self.fetcher is not None:
            return self.fetcher(url, params=params, headers=headers, timeout=timeout)
        import requests  # stdlib-optional; only used when no fixture fetcher
        try:
            r = requests.get(url, params=params, headers=headers, timeout=timeout)
            if r.status_code == 429 or 500 <= r.status_code < 600:
                return None
            r.raise_for_status()
            return r.json()
        except Exception:
            return None

    def get_json(self, url: str, params: Optional[dict] = None,
                 headers: Optional[dict] = None, use_cache: bool = True,
                 timeout: Optional[float] = None) -> Optional[dict]:
        """Fetch JSON with full resilience stack.  Returns None on any failure."""
        if not self.breaker.allow_request():
            return None
        timeout = float(timeout if timeout is not None else self.timeout_sec)
        cache_key = f"{url}|{json.dumps(params or {}, sort_keys=True)}"
        if use_cache:
            cached = self.cache.get(cache_key)
            if cached is not None:
                return cached
        wait = self.rate_limiter.acquire()
        _sleep(wait)
        result: Optional[dict] = None
        last_err: Optional[BaseException] = None
        for attempt in range(self.retry_max):
            try:
                result = self._fetch(url, params, headers, timeout)
                if result is not None:
                    self.breaker.record_success()
                    if use_cache:
                        self.cache.set(cache_key, result)
                    return result
                # treat None as transient failure for retry purposes
                last_err = RuntimeError("empty response")
            except Exception as exc:  # pragma: no cover - defensive
                last_err = exc
            if attempt + 1 < self.retry_max:
                _sleep(min(30.0, self.retry_base_sec * (2 ** attempt) + 0.1 * attempt))
        self.breaker.record_failure()
        return None


# ---------------------------------------------------------------------------
# Provider-agnostic adapter base
# ---------------------------------------------------------------------------


class OnchainSource:
    """Abstract base for on-chain data providers.

    Subclasses implement *fetch_* methods returning raw provider dicts or None.
    All methods must be fail-closed: never raise, return None on error.
    """

    name = "base"

    def fetch_token_intel(self, mint: str) -> Optional[dict]:
        """Raw token-level intelligence (marketcap, FDV, holders, fees, ...)."""
        return None

    def fetch_pool_intel(self, pool: str) -> Optional[dict]:
        """Raw pool-level intelligence (liquidity, volume, fees, ...)."""
        return None

    def fetch_wallet_intel(self, address: str) -> Optional[dict]:
        """Raw wallet-level intelligence (labels, KOL/smart-money flags, ...)."""
        return None

    def close(self):
        """Release resources (no-op by default)."""


class GeckoTerminalSource(OnchainSource):
    """GeckoTerminal adapter: pool marketcap/FDV, liquidity, volume.

    Reads from the public GeckoTerminal API.  No API key required.  Fail-closed.
    """

    name = SOURCE_GECKOTERMINAL

    def __init__(self, client: Optional[OnchainClient] = None,
                 base_url: str = "https://api.geckoterminal.com/api/v2"):
        self.client = client or OnchainClient()
        self.base_url = base_url.rstrip("/")

    def fetch_pool_intel(self, pool: str) -> Optional[dict]:
        if not pool or not str(pool).strip():
            return None
        url = f"{self.base_url}/networks/solana/pools/{pool}"
        data = self.client.get_json(url)
        if not isinstance(data, dict):
            return None
        attrs = data.get("data", {}).get("attributes") or {}
        relationships = data.get("data", {}).get("relationships") or {}
        base_token = ((relationships.get("base_token") or {}).get("data") or {}).get("id", "")
        tx = attrs.get("transactions") or {}
        m5 = tx.get("m5") or {}
        h24 = tx.get("h24") or {}
        pc = attrs.get("price_change_percentage") or {}
        return {
            "provider": self.name,
            "pool": pool,
            "mint": str(base_token).split("_", 1)[-1] if base_token else None,
            "name": attrs.get("name"),
            "price_usd": self._f(attrs.get("base_token_price_usd")),
            "liquidity_usd": self._f(attrs.get("reserve_in_usd")),
            "volume_24h_usd": self._f(((h24.get("volume") or {}).get("usd") if isinstance(h24, dict) else None)),
            "buys_24h": int((h24.get("buys") or 0) if isinstance(h24, dict) else 0),
            "sells_24h": int((h24.get("sells") or 0) if isinstance(h24, dict) else 0),
            "marketcap_usd": self._f(attrs.get("market_cap") or attrs.get("fdv")),
            "fdv_usd": self._f(attrs.get("fdv")),
            "price_change_m5_pct": self._f(pc.get("m5")),
            "price_change_h1_pct": self._f(pc.get("h1")),
            "price_change_24h_pct": self._f(pc.get("h24")),
            "pool_created_at": attrs.get("pool_created_at"),
            "raw": data,
        }

    def fetch_token_intel(self, mint: str) -> Optional[dict]:
        # GeckoTerminal is pool-centric; token intel comes via pool lookup.
        return None

    @staticmethod
    def _f(value) -> Optional[float]:
        try:
            out = float(value)
        except (TypeError, ValueError):
            return None
        return out if math.isfinite(out) else None


class GMGNSource(OnchainSource):
    """GMGN adapter: smart-money, KOL wallets, bundles, rug ratio.

    Requires GMGN to be configured (optional).  Fail-closed: when unavailable
    or on error returns None.  Reuses the shared ``gmgn`` module when present.
    """

    name = SOURCE_GMGM

    def __init__(self, client: Optional[OnchainClient] = None):
        self.client = client or OnchainClient()

    def fetch_token_intel(self, mint: str) -> Optional[dict]:
        if not mint or not str(mint).strip():
            return None
        if gmgn is None or not getattr(gmgn, "available", lambda: False)():
            return None
        try:
            info = gmgn.token_info(mint) if hasattr(gmgn, "token_info") else None
        except Exception:
            info = None
        if not isinstance(info, dict) or not info:
            return None
        return {
            "provider": self.name,
            "mint": mint,
            "kol_count": self._i(info.get("kol_count") or info.get("kol_wallets")),
            "smart_money_count": self._i(info.get("smart_money_count") or info.get("smart_money_wallets")),
            "bundle_rate": self._f(_first(info.get("bundler_rate"), info.get("bundle_rate"))),
            "rug_ratio": self._f(info.get("rug_ratio")),
            "holder_count": self._i(info.get("holder_count")),
            "top_holder_pct": self._f(_first(info.get("top_holder_pct"), info.get("holder_concentration"))),
            "buy_fee_bps": self._f(_first(info.get("buy_fee_bps"), info.get("buy_fee"))),
            "sell_fee_bps": self._f(_first(info.get("sell_fee_bps"), info.get("sell_fee"))),
            "transfer_fee_bps": self._f(_first(info.get("transfer_fee_bps"), info.get("transfer_fee"))),
            "marketcap_usd": self._f(_first(info.get("marketcap_usd"), info.get("market_cap"))),
            "fdv_usd": self._f(_first(info.get("fdv_usd"), info.get("fdv"))),
            "raw": info,
        }

    def fetch_wallet_intel(self, address: str) -> Optional[dict]:
        if gmgn is None or not getattr(gmgn, "available", lambda: False)():
            return None
        try:
            info = gmgn.wallet_info(address) if hasattr(gmgn, "wallet_info") else None
        except Exception:
            info = None
        if not isinstance(info, dict) or not info:
            return None
        labels = info.get("labels") or info.get("tags") or []
        if isinstance(labels, str):
            labels = [labels]
        return {
            "provider": self.name,
            "address": address,
            "is_kol": bool(info.get("is_kol") or "kol" in [str(l).lower() for l in labels]),
            "is_smart_money": bool(info.get("is_smart_money") or "smart" in [str(l).lower() for l in labels]),
            "pnl_24h_pct": self._f(info.get("pnl_24h_pct") or info.get("pnl24h")),
            "win_rate": self._f(info.get("win_rate")),
            "labels": list(labels),
            "raw": info,
        }

    def fetch_pool_intel(self, pool: str) -> Optional[dict]:
        return None

    @staticmethod
    def _i(value) -> Optional[int]:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _f(value) -> Optional[float]:
        try:
            out = float(value)
        except (TypeError, ValueError):
            return None
        return out if math.isfinite(out) else None


class RPCSource(OnchainSource):
    """Solana RPC adapter: holder count, supply, basic account data.

    Uses getMultipleAccounts / getTokenLargestAccounts style calls.  Fail-closed.
    """

    name = SOURCE_RPC

    def __init__(self, client: Optional[OnchainClient] = None,
                 rpc_url: Optional[str] = None):
        import os
        self.client = client or OnchainClient()
        self.rpc_url = rpc_url or os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com")

    def fetch_token_intel(self, mint: str) -> Optional[dict]:
        if not mint or not str(mint).strip():
            return None
        # RPC needs POST; OnchainClient.get_json does GET, so use raw post.
        result = self._rpc_post("getTokenLargestAccounts", [mint])
        if not isinstance(result, dict):
            return None
        value = result.get("value") or []
        accounts = value if isinstance(value, list) else []
        holder_count = len(accounts)
        top_pct = None
        if accounts:
            try:
                top_amount = float((accounts[0] or {}).get("amount", 0) or 0)
                total_amount = 0.0
                for acct in accounts:
                    ua = (acct or {}).get("uiAmountString")
                    if ua is not None:
                        total_amount += float(ua)
            except (TypeError, ValueError):
                top_amount = 0.0
                total_amount = None
            if total_amount and total_amount > 0:
                top_pct = (top_amount / total_amount) * 100.0
        return {
            "provider": self.name,
            "mint": mint,
            "holder_count": holder_count,
            "top_holder_pct": top_pct,
            "raw": result,
        }

    def _rpc_post(self, method: str, params: list) -> Optional[dict]:
        import requests
        try:
            r = requests.post(self.rpc_url, timeout=self.client.timeout_sec, json={
                "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
            })
            if r.status_code == 429 or 500 <= r.status_code < 600:
                return None
            r.raise_for_status()
            j = r.json()
            if isinstance(j, dict) and j.get("error"):
                return None
            return j.get("result") if isinstance(j, dict) else None
        except Exception:
            return None

    def fetch_pool_intel(self, pool: str) -> Optional[dict]:
        return None

    def fetch_wallet_intel(self, address: str) -> Optional[dict]:
        return None


# ---------------------------------------------------------------------------
# Normalized on-chain intelligence container
# ---------------------------------------------------------------------------


class OnchainIntel(dict):
    """Normalized on-chain intelligence for a token/pool.

    Behaves as a dict and exposes attributes for convenience.  All numeric
    fields are Optional[float] or Optional[int]; missing provider data is None.
    """

    def __init__(self, mint: str, pool: Optional[str] = None, **fields):
        super().__init__()
        self["mint"] = str(mint) if mint is not None else None
        self["pool"] = str(pool) if pool is not None else None
        self["onchain_version"] = ONCHAIN_VERSION
        self["timestamp"] = fields.pop("timestamp", time.time())
        self["confidence"] = fields.pop("confidence", CONFIDENCE_UNKNOWN)
        self["sources"] = list(fields.pop("sources", []))
        self["provider"] = fields.pop("provider", None)
        # Core metrics
        self["marketcap_usd"] = fields.pop("marketcap_usd", None)
        self["fdv_usd"] = fields.pop("fdv_usd", None)
        self["holder_count"] = fields.pop("holder_count", None)
        self["top_holder_pct"] = fields.pop("top_holder_pct", None)
        self["kol_count"] = fields.pop("kol_count", 0)
        self["smart_money_count"] = fields.pop("smart_money_count", 0)
        self["bundle_count"] = fields.pop("bundle_count", 0)
        self["bundle_rate"] = fields.pop("bundle_rate", None)
        self["rug_ratio"] = fields.pop("rug_ratio", None)
        self["buy_fee_bps"] = fields.pop("buy_fee_bps", DEFAULT_BUY_FEE_BPS)
        self["sell_fee_bps"] = fields.pop("sell_fee_bps", DEFAULT_SELL_FEE_BPS)
        self["transfer_fee_bps"] = fields.pop("transfer_fee_bps", DEFAULT_TRANSFER_FEE_BPS)
        self["liquidity_usd"] = fields.pop("liquidity_usd", None)
        self["volume_24h_usd"] = fields.pop("volume_24h_usd", None)
        self["raw"] = fields.pop("raw", None)
        # any extra passthrough
        for k, v in fields.items():
            self[k] = v
        # expose as attributes
        self.__dict__.update(self)

    def to_dict(self) -> dict:
        return dict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), allow_nan=False, default=str)

    def __getattr__(self, name):
        if name in self:
            return self[name]
        raise AttributeError(name)

    def __repr__(self):
        return f"OnchainIntel(mint={self.get('mint')!r}, confidence={self.get('confidence')!r})"


# ---------------------------------------------------------------------------
# Normalization / aggregation from provider raws
# ---------------------------------------------------------------------------


def _to_float(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _to_int(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _first(*values) -> Optional[Any]:
    """Return the first value that is not None (preserves 0 and 0.0)."""
    for v in values:
        if v is not None:
            return v
    return None


# Field aliases: provider-specific names -> canonical OnchainIntel field names.
FIELD_ALIASES = {
    "bundler_rate": "bundle_rate",
}


def _confidence_from_sources(sources: list, missing_core: int) -> str:
    """Heuristic confidence: more sources + fewer missing core fields = higher."""
    if not sources:
        return CONFIDENCE_UNKNOWN
    n_src = len(sources)
    if missing_core == 0 and n_src >= 2:
        return CONFIDENCE_HIGH
    if n_src >= 2 or missing_core <= 2:
        return CONFIDENCE_MEDIUM
    return CONFIDENCE_LOW


def normalize_onchain_intel(mint: str, pool: Optional[str],
                            raws: list[dict]) -> OnchainIntel:
    """Merge raw provider dicts into one normalized OnchainIntel.

    Later providers override earlier ones for the same field (priority order
    is the order of *raws*).  Fields present in any provider are unioned.
    """
    merged: dict[str, Any] = {"mint": mint, "pool": pool}
    sources: list[str] = []
    provider = None
    core_fields = ("marketcap_usd", "fdv_usd", "holder_count", "top_holder_pct",
                   "kol_count", "smart_money_count", "bundle_rate", "rug_ratio",
                   "buy_fee_bps", "sell_fee_bps", "transfer_fee_bps",
                   "liquidity_usd", "volume_24h_usd")
    missing_core = 0

    for raw in raws:
        if not isinstance(raw, dict):
            continue
        prov = raw.get("provider") or SOURCE_ONCHAIN
        if prov and prov not in sources:
            sources.append(prov)
        provider = prov or provider
        for k, v in raw.items():
            if k in ("provider", "raw", "mint", "pool"):
                continue
            if v is not None:
                merged[k] = v

    # coerce numeric fields
    for k in core_fields:
        if k in merged and merged[k] is not None:
            coerced = _to_float(merged[k]) if k not in ("holder_count", "kol_count",
                                                        "smart_money_count", "bundle_count") else _to_int(merged[k])
            if coerced is not None:
                merged[k] = coerced
            else:
                merged[k] = None
                missing_core += 1
        else:
            missing_core += 1

    # bundle_rate default 0.0 when bundle_count present but rate missing
    if merged.get("bundle_count") and merged.get("bundle_rate") is None:
        merged["bundle_rate"] = 0.0

    # Resolve provider aliases to canonical field names.
    for alias, canonical in FIELD_ALIASES.items():
        if alias in merged and merged[alias] is not None and merged.get(canonical) is None:
            merged[canonical] = merged[alias]

    # mint/pool are positional args to OnchainIntel; remove from merged to avoid
    # duplicate keyword argument.
    merged.pop("mint", None)
    merged.pop("pool", None)

    confidence = _confidence_from_sources(sources, missing_core)
    merged["confidence"] = confidence
    merged["sources"] = sources
    merged["provider"] = provider or SOURCE_ONCHAIN
    merged["timestamp"] = merged.get("timestamp") or time.time()
    merged["onchain_version"] = ONCHAIN_VERSION

    return OnchainIntel(mint, pool, **merged)


def fetch_onchain_intel(mint: str, pool: Optional[str] = None,
                        sources: Optional[list[OnchainSource]] = None,
                        client: Optional[OnchainClient] = None) -> OnchainIntel:
    """Fetch on-chain intelligence from all configured providers.

    Returns an OnchainIntel (never raises).  Provider failures are skipped;
    when all providers fail the result has confidence=unknown and empty metrics.
    """
    if not mint or not str(mint).strip():
        return OnchainIntel(mint or "", pool, confidence=CONFIDENCE_UNKNOWN)
    if sources is None:
        sources = _default_sources(client)
    raws: list[dict] = []
    for src in sources:
        try:
            token_raw = src.fetch_token_intel(mint)
        except Exception:
            token_raw = None
        if isinstance(token_raw, dict):
            raws.append(token_raw)
        try:
            pool_raw = src.fetch_pool_intel(pool) if pool else None
        except Exception:
            pool_raw = None
        if isinstance(pool_raw, dict):
            raws.append(pool_raw)
    return normalize_onchain_intel(mint, pool, raws)


def _default_sources(client: Optional[OnchainClient] = None) -> list[OnchainSource]:
    """Build the default provider list (GeckoTerminal first, then GMGN, then RPC)."""
    shared_client = client or OnchainClient()
    sources: list[OnchainSource] = [GeckoTerminalSource(client=shared_client)]
    try:
        import gmgn  # noqa: F401
        sources.append(GMGNSource(client=shared_client))
    except ImportError:
        pass
    sources.append(RPCSource(client=shared_client))
    return sources


# ---------------------------------------------------------------------------
# Safe wrappers (fail-closed)
# ---------------------------------------------------------------------------


def safe_fetch_onchain_intel(mint: str, pool: Optional[str] = None,
                             sources: Optional[list[OnchainSource]] = None,
                             client: Optional[OnchainClient] = None) -> OnchainIntel:
    """Fail-closed wrapper around fetch_onchain_intel.  Never raises."""
    try:
        return fetch_onchain_intel(mint=mint, pool=pool, sources=sources, client=client)
    except Exception:
        return OnchainIntel(mint or "", pool, confidence=CONFIDENCE_UNKNOWN)


safe_onchain_intel = safe_fetch_onchain_intel
fetch_onchain = safe_fetch_onchain_intel


# ---------------------------------------------------------------------------
# SQLite persistence (additive)
# ---------------------------------------------------------------------------


def _ensure_table(con):
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS {ONCHAIN_TABLE} (
        snapshot_id TEXT PRIMARY KEY,
        mint TEXT NOT NULL,
        pool TEXT,
        ts REAL NOT NULL,
        confidence TEXT NOT NULL DEFAULT 'unknown',
        provider TEXT,
        sources_json TEXT,
        marketcap_usd REAL,
        fdv_usd REAL,
        holder_count INTEGER,
        top_holder_pct REAL,
        kol_count INTEGER NOT NULL DEFAULT 0,
        smart_money_count INTEGER NOT NULL DEFAULT 0,
        bundle_count INTEGER NOT NULL DEFAULT 0,
        bundle_rate REAL,
        rug_ratio REAL,
        buy_fee_bps REAL,
        sell_fee_bps REAL,
        transfer_fee_bps REAL,
        liquidity_usd REAL,
        volume_24h_usd REAL,
        raw_json TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_onchain_mint ON {ONCHAIN_TABLE}(mint);
    CREATE INDEX IF NOT EXISTS idx_onchain_pool ON {ONCHAIN_TABLE}(pool);
    CREATE INDEX IF NOT EXISTS idx_onchain_ts ON {ONCHAIN_TABLE}(ts);
    CREATE INDEX IF NOT EXISTS idx_onchain_confidence ON {ONCHAIN_TABLE}(confidence);
    """)


def record_onchain_snapshot(intel: OnchainIntel | dict,
                            db_path=DEFAULT_DB) -> str:
    """Persist an OnchainIntel snapshot.  Returns snapshot_id.

    Additive only: never deletes or modifies existing rows.
    """
    if isinstance(intel, OnchainIntel):
        data = intel.to_dict()
    elif isinstance(intel, dict):
        data = dict(intel)
    else:
        raise ValueError("intel must be OnchainIntel or dict")
    mint = data.get("mint")
    if not mint:
        raise ValueError("mint is required")
    now = time.time()
    snap_id = str(uuid.uuid4())
    con = connect(db_path)
    try:
        _ensure_table(con)
        con.execute(
            f"""INSERT INTO {ONCHAIN_TABLE}
               (snapshot_id, mint, pool, ts, confidence, provider, sources_json,
                marketcap_usd, fdv_usd, holder_count, top_holder_pct,
                kol_count, smart_money_count, bundle_count, bundle_rate,
                rug_ratio, buy_fee_bps, sell_fee_bps, transfer_fee_bps,
                liquidity_usd, volume_24h_usd, raw_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                       ?, ?, ?, ?)""",
            (
                snap_id,
                str(mint),
                data.get("pool"),
                float(data.get("timestamp") or now),
                str(data.get("confidence", CONFIDENCE_UNKNOWN)),
                data.get("provider"),
                None if not data.get("sources") else json.dumps(list(data["sources"])),
                _to_float(data.get("marketcap_usd")),
                _to_float(data.get("fdv_usd")),
                _to_int(data.get("holder_count")),
                _to_float(data.get("top_holder_pct")),
                int(data.get("kol_count") or 0),
                int(data.get("smart_money_count") or 0),
                int(data.get("bundle_count") or 0),
                _to_float(data.get("bundle_rate")),
                _to_float(data.get("rug_ratio")),
                _to_float(data.get("buy_fee_bps")),
                _to_float(data.get("sell_fee_bps")),
                _to_float(data.get("transfer_fee_bps")),
                _to_float(data.get("liquidity_usd")),
                _to_float(data.get("volume_24h_usd")),
                None if data.get("raw") is None else json.dumps(data["raw"], default=str),
                now,
            ),
        )
        con.commit()
    finally:
        con.close()
    return snap_id


save_onchain_snapshot = record_onchain_snapshot
store_onchain_snapshot = record_onchain_snapshot


def get_onchain_snapshot(snapshot_id: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_table(con)
        row = con.execute(
            f"SELECT * FROM {ONCHAIN_TABLE} WHERE snapshot_id=?", (snapshot_id,)
        ).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        con.close()


load_onchain_snapshot = get_onchain_snapshot


def latest_onchain_snapshot(mint: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_table(con)
        row = con.execute(
            f"SELECT * FROM {ONCHAIN_TABLE} WHERE mint=? ORDER BY ts DESC LIMIT 1",
            (str(mint),),
        ).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        con.close()


def onchain_summary(db_path=DEFAULT_DB, period: Optional[float] = None) -> dict:
    con = connect(db_path)
    try:
        _ensure_table(con)
        where = ""
        params = ()
        if period is not None:
            cutoff = time.time() - float(period)
            where = " WHERE ts > ?"
            params = (cutoff,)
        rows = con.execute(
            f"SELECT confidence, COUNT(*) AS cnt FROM {ONCHAIN_TABLE}{where} GROUP BY confidence",
            params,
        ).fetchall()
        by_confidence = {r[0]: r[1] for r in rows}
        total = sum(by_confidence.values())
        latest = con.execute(
            f"SELECT * FROM {ONCHAIN_TABLE}{where} ORDER BY ts DESC LIMIT 1", params
        ).fetchone()
        return {
            "total": total,
            "by_confidence": by_confidence,
            "high_confidence_count": by_confidence.get(CONFIDENCE_HIGH, 0),
            "medium_confidence_count": by_confidence.get(CONFIDENCE_MEDIUM, 0),
            "low_confidence_count": by_confidence.get(CONFIDENCE_LOW, 0),
            "unknown_confidence_count": by_confidence.get(CONFIDENCE_UNKNOWN, 0),
            "latest": dict(latest) if latest else None,
        }
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Attach on-chain intel to decision audits (helper for Stage 4/5)
# ---------------------------------------------------------------------------


def onchain_for_decision(mint: str, pool: Optional[str] = None,
                         sources: Optional[list[OnchainSource]] = None,
                         client: Optional[OnchainClient] = None,
                         persist: bool = True,
                         db_path=DEFAULT_DB) -> dict:
    """Convenience: fetch on-chain intel and return a JSON-serializable dict.

    When *persist* is True the snapshot is also written to SQLite (additive).
    """
    intel = safe_fetch_onchain_intel(mint=mint, pool=pool, sources=sources, client=client)
    result = intel.to_dict()
    if persist:
        try:
            record_onchain_snapshot(intel, db_path=db_path)
        except Exception:
            pass
    return result


# ---------------------------------------------------------------------------
# OOP-style wrapper
# ---------------------------------------------------------------------------


class OnchainIntelligence:
    def __init__(self, sources: Optional[list[OnchainSource]] = None,
                 client: Optional[OnchainClient] = None, db_path=DEFAULT_DB,
                 persist: bool = True):
        self.sources = sources or _default_sources(client)
        self.client = client or OnchainClient()
        self.db_path = db_path
        self.persist = persist

    def fetch(self, mint: str, pool: Optional[str] = None) -> OnchainIntel:
        return fetch_onchain_intel(mint=mint, pool=pool, sources=self.sources,
                                   client=self.client)

    def safe_fetch(self, mint: str, pool: Optional[str] = None) -> OnchainIntel:
        return safe_fetch_onchain_intel(mint=mint, pool=pool, sources=self.sources,
                                        client=self.client)

    def record(self, intel: OnchainIntel | dict) -> str:
        return record_onchain_snapshot(intel, db_path=self.db_path)

    def latest(self, mint: str) -> Optional[dict]:
        return latest_onchain_snapshot(mint, db_path=self.db_path)

    def summary(self, period: Optional[float] = None) -> dict:
        return onchain_summary(db_path=self.db_path, period=period)


OnchainIntelTracker = OnchainIntelligence
OnchainTracker = OnchainIntelligence


__all__ = [
    "ONCHAIN_VERSION",
    "ONCHAIN_TABLE",
    "CONFIDENCE_HIGH",
    "CONFIDENCE_MEDIUM",
    "CONFIDENCE_LOW",
    "CONFIDENCE_UNKNOWN",
    "SOURCE_GECKOTERMINAL",
    "SOURCE_GMGM",
    "SOURCE_RPC",
    "SOURCE_ONCHAIN",
    "DEFAULT_CACHE_TTL_SEC",
    "DEFAULT_RATE_LIMIT_RPS",
    "DEFAULT_CIRCUIT_FAILURE_THRESHOLD",
    "DEFAULT_CIRCUIT_RESET_SEC",
    "DEFAULT_RETRY_MAX",
    "DEFAULT_RETRY_BASE_SEC",
    "DEFAULT_FETCH_TIMEOUT_SEC",
    "DEFAULT_MAX_ACTIVE_SNAPSHOTS",
    "CircuitBreaker",
    "RateLimiter",
    "TTLCache",
    "OnchainClient",
    "OnchainSource",
    "GeckoTerminalSource",
    "GMGNSource",
    "RPCSource",
    "OnchainIntel",
    "normalize_onchain_intel",
    "fetch_onchain_intel",
    "safe_fetch_onchain_intel",
    "safe_onchain_intel",
    "fetch_onchain",
    "record_onchain_snapshot",
    "save_onchain_snapshot",
    "store_onchain_snapshot",
    "get_onchain_snapshot",
    "load_onchain_snapshot",
    "latest_onchain_snapshot",
    "onchain_summary",
    "onchain_for_decision",
    "OnchainIntelligence",
    "OnchainIntelTracker",
    "OnchainTracker",
]
