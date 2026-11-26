"""Wallet Tracking — provider-agnostic wallet data adapters (Stage 10).

Read-only wallet data layer: balances, token holdings, recent transactions,
PnL and labels.  Never executes trades, signs transactions, or changes risk
limits.  Fail-closed: provider errors yield empty/UNKNOWN results, never block
trading.

Resilience: every provider call goes through timeout + retry + cache +
rate-limit + circuit-breaker.  All testable offline with fixtures.

Builds on Stage 9 resilience primitives (CircuitBreaker, RateLimiter,
TTLCache, OnchainSource) imported from :mod:`ml.ml_base.onchain`.
"""

# Spis treści (główne elementy):
# - _RpcCaller
# - WalletSource
# - GMGNWalletSource
# - RPCWalletSource
# - WalletIntel
# - _merge_holdings
# - _confidence_from_sources
# - normalize_wallet_intel
# - _default_sources
# - fetch_wallet_intel
# - wallet_for_decision
# - _ensure_wallet_table



import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from .store import connect, DEFAULT_DB
from .onchain import (
    CircuitBreaker,
    RateLimiter,
    TTLCache,
    OnchainSource,
    SOURCE_GMGM,
    SOURCE_RPC,
    CONFIDENCE_HIGH,
    CONFIDENCE_MEDIUM,
    CONFIDENCE_LOW,
    CONFIDENCE_UNKNOWN,
    _to_float,
    _to_int,
    _first,
)

# Optional GMGN module (mirrors dex_bot.py / onchain.py).  Imported at module
# level so tests can patch ``ml.ml_base.wallet.gmgn``.  Methods reference this
# global.
try:
    import gmgn as gmgn
except ImportError:  # pragma: no cover - gmgn is optional
    gmgn = None

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------

WALLET_VERSION = 1

# Copy-trading data-quality / finality vocabulary.  A snapshot without usable
# provider data is explicitly UNAVAILABLE and must never become a baseline.
DATA_QUALITY_OK = "OK"
DATA_QUALITY_DEGRADED = "DEGRADED"
DATA_QUALITY_UNAVAILABLE = "UNAVAILABLE"
FINALITY_CONFIRMED = "confirmed"
FINALITY_UNKNOWN = "unknown"

WALLET_TABLE = "wallet_snapshots"
WALLET_BASELINES_TABLE = "wallet_baselines"

# Known data sources
SOURCE_WALLET = "wallet"

# Defaults
DEFAULT_WALLET_CACHE_TTL_SEC = 300.0
DEFAULT_WALLET_RATE_LIMIT_RPS = 2.0
DEFAULT_WALLET_CIRCUIT_FAILURE_THRESHOLD = 5
DEFAULT_WALLET_CIRCUIT_RESET_SEC = 60.0
DEFAULT_WALLET_RETRY_MAX = 3
DEFAULT_WALLET_RETRY_BASE_SEC = 0.5
DEFAULT_WALLET_FETCH_TIMEOUT_SEC = 10.0
DEFAULT_WALLET_MAX_ACTIVE_SNAPSHOTS = 1000

SOL_LAMPORTS = 1_000_000_000


# ---------------------------------------------------------------------------
# Resilient JSON-RPC POST helper (RPC sources need POST; OnchainClient is GET)
# ---------------------------------------------------------------------------


class _RpcCaller:
    """Thin resilient JSON-RPC POST wrapper.

    Combines cache (TTL) + rate-limit + circuit-breaker + retry + timeout.
    Never raises: returns None on total failure.
    """

    def __init__(self, endpoint: str = "http://127.0.0.1:8899",
                 cache: Optional[TTLCache] = None,
                 rate_limiter: Optional[RateLimiter] = None,
                 breaker: Optional[CircuitBreaker] = None,
                 timeout_sec: float = DEFAULT_WALLET_FETCH_TIMEOUT_SEC,
                 retry_max: int = DEFAULT_WALLET_RETRY_MAX,
                 retry_base_sec: float = DEFAULT_WALLET_RETRY_BASE_SEC,
                 name: str = "rpc"):
        self.endpoint = endpoint
        self.timeout_sec = timeout_sec
        self.retry_max = retry_max
        self.retry_base_sec = retry_base_sec
        self.cache = cache or TTLCache(ttl_sec=DEFAULT_WALLET_CACHE_TTL_SEC)
        self.rate_limiter = rate_limiter or RateLimiter(
            rate_rps=DEFAULT_WALLET_RATE_LIMIT_RPS)
        self.breaker = breaker or CircuitBreaker(
            failure_threshold=DEFAULT_WALLET_CIRCUIT_FAILURE_THRESHOLD,
            reset_timeout_sec=DEFAULT_WALLET_CIRCUIT_RESET_SEC, name=name)
        self._lock = threading.Lock()
        self._seq = 0

    def _next_id(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    def _sleep(self, secs: float):
        if secs > 0:
            time.sleep(secs)

    def post(self, method: str, params: list) -> Optional[dict]:
        """POST a JSON-RPC request with full resilience stack."""
        import requests  # stdlib-optional; only used when no fixture fetcher
        if not self.breaker.allow_request():
            return None
        timeout = float(self.timeout_sec)
        cache_key = f"{method}|{json.dumps(params or [], sort_keys=True)}"
        cached = self.cache.get(cache_key)
        if cached is not None:
            self.breaker.record_success()
            return cached
        wait = self.rate_limiter.acquire()
        self._sleep(wait)
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": method,
            "params": params,
        }
        last_err: Optional[BaseException] = None
        for attempt in range(self.retry_max):
            try:
                r = requests.post(self.endpoint, timeout=timeout, json=payload)
                if r.status_code == 429 or 500 <= r.status_code < 600:
                    raise RuntimeError(f"http {r.status_code}")
                r.raise_for_status()
                j = r.json()
                if not isinstance(j, dict):
                    raise RuntimeError("non-dict response")
                if j.get("error"):
                    raise RuntimeError(str(j.get("error")))
                result = j.get("result")
                self.breaker.record_success()
                self.cache.set(cache_key, result)
                return result
            except Exception as exc:  # noqa: BLE001 - defensive, never raise
                last_err = exc
                if attempt + 1 < self.retry_max:
                    self._sleep(
                        min(30.0, self.retry_base_sec * (2 ** attempt)
                            + 0.1 * attempt))
        self.breaker.record_failure()
        return None


# ---------------------------------------------------------------------------
# Provider-agnostic wallet adapter base
# ---------------------------------------------------------------------------


class WalletSource(OnchainSource):
    """Abstract base for wallet data providers.

    Subclasses implement *fetch_wallet_intel* returning a raw provider dict or
    None.  All methods must be fail-closed: never raise, return None on error.
    """

    name = SOURCE_WALLET

    def fetch_wallet_intel(self, address: str) -> Optional[dict]:
        """Raw wallet intelligence (balance, holdings, pnl, labels, ...)."""
        return None

    def close(self):
        """Release resources (no-op by default)."""


class GMGNWalletSource(WalletSource):
    """GMGN wallet adapter: balance, holdings, PnL, labels.

    Uses gmgn.wallet_* helpers when present; otherwise fail-closed (None).
    No API key required for public endpoints.  Fail-closed.
    """

    name = SOURCE_GMGM

    def __init__(self, client: Optional[_RpcCaller] = None):
        # client kept for interface symmetry with RPCWalletSource; GMGN uses
        # gmgn module directly, not RPC.
        self.client = client

    def fetch_wallet_intel(self, address: str) -> Optional[dict]:
        if not address or not str(address).strip():
            return None
        if gmgn is None:
            return None
        try:
            balance = None
            if hasattr(gmgn, "wallet_balance"):
                balance = gmgn.wallet_balance(address)
            holdings = None
            if hasattr(gmgn, "wallet_holdings"):
                holdings = gmgn.wallet_holdings(address)
            pnl = None
            if hasattr(gmgn, "wallet_pnl"):
                pnl = gmgn.wallet_pnl(address)
        except Exception:  # noqa: BLE001 - fail-closed
            balance = holdings = pnl = None
        if not isinstance(balance, dict):
            balance = {}
        if not isinstance(holdings, dict):
            holdings = {}
        if not isinstance(pnl, dict):
            pnl = {}
        labels = (_first(pnl.get("labels"), holdings.get("labels"),
                         balance.get("labels")) or [])
        if isinstance(labels, str):
            labels = [labels]
        result: dict[str, Any] = {
            "provider": self.name,
            "address": str(address),
            "balance_native": _to_float(balance.get("balance_native")
                                        or balance.get("balance")),
            "balance_usd": _to_float(balance.get("balance_usd")
                                     or balance.get("usd")),
            "pnl_24h_usd": _to_float(pnl.get("pnl_24h_usd")
                                     or pnl.get("pnl24h_usd")),
            "pnl_7d_usd": _to_float(pnl.get("pnl_7d_usd")
                                    or pnl.get("pnl7d_usd")),
            "pnl_24h_pct": _to_float(pnl.get("pnl_24h_pct")
                                     or pnl.get("pnl24h_pct")),
            "win_rate": _to_float(pnl.get("win_rate")),
            "holding_count": _to_int(holdings.get("holding_count")
                                     or len(holdings.get("tokens") or [])),
            "labels": list(labels),
            "raw": {"balance": balance, "holdings": holdings, "pnl": pnl},
        }
        raw_holdings = holdings.get("tokens") or holdings.get("items") or []
        if isinstance(raw_holdings, list):
            result["holdings"] = raw_holdings
        else:
            result["holdings"] = []
        return result

    def fetch_wallet_balance(self, address: str) -> Optional[dict]:
        return self.fetch_wallet_intel(address)

    def fetch_wallet_holdings(self, address: str) -> Optional[dict]:
        return self.fetch_wallet_intel(address)

    def fetch_wallet_pnl(self, address: str) -> Optional[dict]:
        return self.fetch_wallet_intel(address)

    def fetch_wallet_transactions(self, address: str) -> Optional[dict]:
        return None


def snapshot_digest(address: str, balance_native, tx_count: int,
                    holdings: list, signature: Optional[str] = None,
                    slot=None) -> str:
    """Stable digest of the observable wallet state (no secrets included).

    Used as a deterministic fallback identity for copy events when the
    provider does not expose a transaction signature.
    """
    canonical = {
        "address": str(address),
        "balance_native": _to_float(balance_native),
        "tx_count_24h": int(tx_count or 0),
        "holdings": sorted(
            ({"mint": str(h.get("mint")), "amount": str(h.get("amount"))}
             for h in holdings if isinstance(h, dict) and h.get("mint")),
            key=lambda item: (item["mint"], item["amount"]),
        ),
        "signature": signature,
        "slot": slot,
    }
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"),
                         default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RPCWalletSource(WalletSource):
    """Solana RPC adapter: balance, token accounts, recent signatures.

    Uses getBalance / getTokenAccountsByOwner / getSignaturesForAddress
    JSON-RPC calls.  Fail-closed.
    """

    name = SOURCE_RPC

    def __init__(self, caller: Optional[_RpcCaller] = None,
                 rpc_url: Optional[str] = None):
        import os
        self.caller = caller or _RpcCaller(endpoint=rpc_url or os.getenv(
            "SOLANA_RPC", "https://api.mainnet-beta.solana.com"),
            name="rpc-wallet")
        self.rpc_url = self.caller.endpoint

    def fetch_wallet_intel(self, address: str) -> Optional[dict]:
        if not address or not str(address).strip():
            return None
        address = str(address)
        balance_raw = self._post("getBalance", [address, {
            "commitment": FINALITY_CONFIRMED,
        }])
        balance_native = None
        balance_usd = None
        balance_ok = isinstance(balance_raw, dict)
        if balance_ok:
            lamports = balance_raw.get("lamports")
            balance_native = _to_float(lamports)
            if balance_native is not None:
                balance_native = balance_native / SOL_LAMPORTS
        holdings = []
        holding_count = 0
        accounts_raw_legacy = self._post("getTokenAccountsByOwner", [
            address, {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"},
            {"encoding": "jsonParsed", "commitment": FINALITY_CONFIRMED},
        ])
        accounts_raw_t22 = self._post("getTokenAccountsByOwner", [
            address, {"programId": "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"},
            {"encoding": "jsonParsed", "commitment": FINALITY_CONFIRMED},
        ])
        accounts_ok = any(
            isinstance(raw, dict) and isinstance(raw.get("value"), list)
            for raw in (accounts_raw_legacy, accounts_raw_t22)
        )
        seen_accounts = set()
        for accounts_raw in (accounts_raw_legacy, accounts_raw_t22):
            if not isinstance(accounts_raw, dict):
                continue
            value = accounts_raw.get("value") or []
            if not isinstance(value, list):
                continue
            for acct in value:
                if not isinstance(acct, dict):
                    continue
                pubkey = acct.get("pubkey")
                data = (acct.get("account") or {}).get("data") or {}
                if isinstance(data, dict):
                    parsed = data.get("parsed") or {}
                    info = parsed.get("info") or {}
                    token_amount = info.get("tokenAmount") or {}
                    key = (pubkey, info.get("mint"), token_amount.get("amount"))
                    if key in seen_accounts:
                        continue
                    seen_accounts.add(key)
                    holdings.append({
                        "mint": info.get("mint"),
                        "amount": token_amount.get("amount"),
                        "ui_amount": token_amount.get("uiAmountString"),
                        "decimals": token_amount.get("decimals"),
                        "program": parsed.get("type"),
                    })
        holding_count = len(holdings)
        # Recent signature count filtered to the last 24 hours where blockTime is available.
        tx_count_24h = 0
        sigs_raw = self._post("getSignaturesForAddress", [address, {
            "limit": 1000,
            "commitment": FINALITY_CONFIRMED,
        }])
        sigs_ok = isinstance(sigs_raw, list)
        now = time.time()
        cutoff = now - 86400
        usable_sigs = []
        if sigs_ok:
            usable_sigs = [
                s for s in sigs_raw
                if isinstance(s, dict)
                and s.get("err") is None
                and s.get("confirmationStatus", FINALITY_CONFIRMED)
                in (FINALITY_CONFIRMED, "finalized")
            ]
            has_blocktime = any(s.get("blockTime") is not None for s in usable_sigs)
            if has_blocktime:
                tx_count_24h = sum(
                    1 for s in usable_sigs
                    if isinstance(s.get("blockTime"), (int, float))
                    and s["blockTime"] >= cutoff
                )
            else:
                tx_count_24h = len(usable_sigs)
        latest_sig = usable_sigs[0] if usable_sigs else {}
        latest_signature = latest_sig.get("signature") if isinstance(latest_sig, dict) else None
        latest_slot = latest_sig.get("slot") if isinstance(latest_sig, dict) else None
        finality_status = FINALITY_CONFIRMED if sigs_ok and usable_sigs else FINALITY_UNKNOWN
        if balance_ok and accounts_ok and sigs_ok:
            data_quality = DATA_QUALITY_OK
        elif balance_ok or accounts_ok or sigs_ok:
            data_quality = DATA_QUALITY_DEGRADED
        else:
            data_quality = DATA_QUALITY_UNAVAILABLE
        digest = snapshot_digest(address, balance_native, tx_count_24h, holdings,
                                 latest_signature, latest_slot)
        accounts_raw = accounts_raw_legacy if isinstance(accounts_raw_legacy, dict) else {}
        return {
            "provider": self.name,
            "address": address,
            "data_quality": data_quality,
            "finality_status": finality_status,
            "provider_ok": data_quality == DATA_QUALITY_OK,
            "snapshot_digest": digest,
            "latest_signature": latest_signature,
            "latest_slot": latest_slot,
            "block_time": latest_sig.get("blockTime") if isinstance(latest_sig, dict) else None,
            "balance_native": balance_native,
            "balance_usd": None,  # RPC has no USD price; normalizer may fill
            "holding_count": holding_count,
            "holdings": holdings,
            "tx_count_24h": tx_count_24h,
            "recent_signature_count": tx_count_24h,
            "labels": [],
            "pnl_24h_usd": None,
            "pnl_7d_usd": None,
            "pnl_24h_pct": None,
            "win_rate": None,
            "raw": {
                "balance": balance_raw if isinstance(balance_raw, dict) else {},
                "accounts": accounts_raw,
                "signatures": sigs_raw if isinstance(sigs_raw, list) else [],
            },
        }

    def _post(self, method: str, params: list) -> Optional[dict]:
        """Fail-closed wrapper around the RPC caller (never propagates)."""
        try:
            return self.caller.post(method, params)
        except Exception:  # noqa: BLE001 - fail-closed
            return None


# ---------------------------------------------------------------------------
# Normalized wallet intelligence container
# ---------------------------------------------------------------------------


class WalletIntel(dict):
    """Normalized wallet intelligence.

    Behaves as a dict and exposes attributes for convenience.  All numeric
    fields are Optional[float] or Optional[int]; missing provider data is None.
    """

    def __init__(self, address: str, chain: str = "solana", **fields):
        super().__init__()
        self["address"] = str(address) if address is not None else None
        self["chain"] = chain
        self["wallet_version"] = WALLET_VERSION
        self["timestamp"] = fields.pop("timestamp", time.time())
        self["confidence"] = fields.pop("confidence", CONFIDENCE_UNKNOWN)
        self["sources"] = list(fields.pop("sources", []))
        self["provider"] = fields.pop("provider", None)
        # Balance
        self["balance_native"] = fields.pop("balance_native", None)
        self["balance_usd"] = fields.pop("balance_usd", None)
        # Holdings
        self["holding_count"] = fields.pop("holding_count", 0)
        self["holdings"] = list(fields.pop("holdings", []))
        # PnL
        self["pnl_24h_usd"] = fields.pop("pnl_24h_usd", None)
        self["pnl_7d_usd"] = fields.pop("pnl_7d_usd", None)
        self["pnl_24h_pct"] = fields.pop("pnl_24h_pct", None)
        self["win_rate"] = fields.pop("win_rate", None)
        # Activity / labels
        self["tx_count_24h"] = fields.pop("tx_count_24h", 0)
        self["labels"] = list(fields.pop("labels", []))
        # raw passthrough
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
        return (f"WalletIntel(address={self.get('address')!r}, "
                f"confidence={self.get('confidence')!r})")


# ---------------------------------------------------------------------------
# Normalization / aggregation from provider raws
# ---------------------------------------------------------------------------


def _merge_holdings(raws: list[dict]) -> list[dict]:
    """Union of token holdings across provider raws, deduped by mint."""
    seen: dict[str, dict] = {}
    for raw in raws:
        if not isinstance(raw, dict):
            continue
        for h in (raw.get("holdings") or []):
            if not isinstance(h, dict):
                continue
            mint = h.get("mint")
            if not mint:
                continue
            if mint not in seen:
                seen[str(mint)] = dict(h)
    return list(seen.values())


FIELD_ALIASES = {
    # provider-specific names -> canonical WalletIntel field names
    "lamports": "balance_native",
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


def normalize_wallet_intel(address: str, raws: list[dict],
                           chain: str = "solana") -> WalletIntel:
    """Merge raw provider dicts into one normalized WalletIntel.

    Later providers override earlier ones for the same field (priority order
    is the order of *raws*).  Fields present in any provider are unioned.
    """
    merged: dict[str, Any] = {"address": address, "chain": chain}
    sources: list[str] = []
    provider = None
    core_fields = ("balance_native", "balance_usd", "holding_count",
                   "pnl_24h_usd", "pnl_7d_usd", "win_rate", "tx_count_24h")
    missing_core = 0

    for raw in raws:
        if not isinstance(raw, dict):
            continue
        prov = raw.get("provider") or SOURCE_WALLET
        if prov and prov not in sources:
            sources.append(prov)
        provider = prov or provider
        for k, v in raw.items():
            if k in ("provider", "raw", "address", "chain"):
                continue
            if v is not None:
                merged[k] = v

    # Resolve provider aliases to canonical field names.
    for alias, canonical in FIELD_ALIASES.items():
        if alias in merged and merged[alias] is not None \
                and merged.get(canonical) is None:
            merged[canonical] = merged[alias]

    # Coerce numeric fields and count missing core.
    for k in core_fields:
        if k in merged and merged[k] is not None:
            coerced = _to_float(merged[k]) if k != "holding_count" \
                and k != "tx_count_24h" else _to_int(merged[k])
            if coerced is not None:
                merged[k] = coerced
            else:
                merged[k] = None
                missing_core += 1
        else:
            missing_core += 1

    # Union holdings across providers.
    merged["holdings"] = _merge_holdings(raws)
    if merged.get("holding_count") is None:
        merged["holding_count"] = len(merged["holdings"])

    # Labels union (preserve order, dedupe).
    labels: list[str] = []
    for raw in raws:
        if not isinstance(raw, dict):
            continue
        for lab in (raw.get("labels") or []):
            if lab is not None and lab not in labels:
                labels.append(str(lab))
    merged["labels"] = labels

    confidence = _confidence_from_sources(sources, missing_core)
    merged["confidence"] = confidence
    merged["stale"] = (not sources) or confidence == CONFIDENCE_UNKNOWN
    merged["sources"] = sources
    merged["provider"] = provider or SOURCE_WALLET
    merged["timestamp"] = merged.get("timestamp") or time.time()
    merged["wallet_version"] = WALLET_VERSION

    # address/chain are positional params to WalletIntel; pop from merged to
    # avoid duplicate keyword argument.
    merged.pop("address", None)
    merged.pop("chain", None)

    return WalletIntel(address, chain=chain, **merged)


# ---------------------------------------------------------------------------
# Public fetch API
# ---------------------------------------------------------------------------


def _default_sources(client: Optional[_RpcCaller] = None) -> list[WalletSource]:
    sources: list[WalletSource] = []
    sources.append(GMGNWalletSource())
    sources.append(RPCWalletSource(caller=client))
    return sources


def fetch_wallet_intel(address: str, chain: str = "solana",
                       sources: Optional[list[WalletSource]] = None,
                       caller: Optional[_RpcCaller] = None) -> WalletIntel:
    """Fetch wallet intelligence from all configured providers.

    Returns a WalletIntel (never raises).  Provider failures are skipped; when
    all providers fail the result has confidence=unknown and empty metrics.
    """
    if not address or not str(address).strip():
        return WalletIntel(address or "", chain=chain,
                           confidence=CONFIDENCE_UNKNOWN)
    if sources is None:
        sources = _default_sources(caller)
    raws: list[dict] = []
    for src in sources:
        try:
            raw = src.fetch_wallet_intel(str(address))
        except Exception:  # noqa: BLE001 - fail-closed
            raw = None
        if isinstance(raw, dict):
            raws.append(raw)
    return normalize_wallet_intel(address, chain=chain, raws=raws)


safe_fetch_wallet_intel = fetch_wallet_intel
fetch_wallet = safe_fetch_wallet_intel


# ---------------------------------------------------------------------------
# Convenience: fetch + optional persist
# ---------------------------------------------------------------------------


def wallet_for_decision(address: str, chain: str = "solana",
                        sources: Optional[list[WalletSource]] = None,
                        caller: Optional[_RpcCaller] = None,
                        persist: bool = True,
                        db_path=DEFAULT_DB) -> dict:
    """Convenience: fetch wallet intel and return a JSON-serializable dict.

    When *persist* is True the snapshot is also written to SQLite (additive).
    """
    intel = safe_fetch_wallet_intel(address=address, chain=chain,
                                    sources=sources, caller=caller)
    result = intel.to_dict()
    if persist:
        try:
            record_wallet_snapshot(intel, db_path=db_path)
        except Exception:  # noqa: BLE001 - persistence must not break decisions
            pass
    return result


# ---------------------------------------------------------------------------
# SQLite persistence (additive)
# ---------------------------------------------------------------------------


def _ensure_wallet_table(con):
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS {WALLET_TABLE} (
        snapshot_id TEXT PRIMARY KEY,
        address TEXT NOT NULL,
        chain TEXT NOT NULL DEFAULT 'solana',
        ts REAL NOT NULL,
        confidence TEXT NOT NULL DEFAULT 'unknown',
        provider TEXT,
        sources_json TEXT,
        balance_native REAL,
        balance_usd REAL,
        holding_count INTEGER NOT NULL DEFAULT 0,
        pnl_24h_usd REAL,
        pnl_7d_usd REAL,
        pnl_24h_pct REAL,
        win_rate REAL,
        tx_count_24h INTEGER NOT NULL DEFAULT 0,
        labels_json TEXT,
        holdings_json TEXT,
        raw_json TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_wallet_address ON {WALLET_TABLE}(address);
    CREATE INDEX IF NOT EXISTS idx_wallet_chain ON {WALLET_TABLE}(chain);
    CREATE INDEX IF NOT EXISTS idx_wallet_ts ON {WALLET_TABLE}(ts);
    CREATE INDEX IF NOT EXISTS idx_wallet_confidence ON {WALLET_TABLE}(confidence);
    """)
    # Additive copy-trading quality columns (safe on legacy databases).
    try:
        cols = {r[1] for r in con.execute(
            f"PRAGMA table_info({WALLET_TABLE})").fetchall()}
        for col, typ in (("data_quality", "TEXT"), ("finality_status", "TEXT"),
                         ("snapshot_digest", "TEXT"), ("provider_ok", "INTEGER"),
                         ("latest_signature", "TEXT"), ("latest_slot", "TEXT")):
            if col not in cols:
                con.execute(f"ALTER TABLE {WALLET_TABLE} ADD COLUMN {col} {typ}")
        con.execute(f"CREATE INDEX IF NOT EXISTS idx_wallet_data_quality "
                    f"ON {WALLET_TABLE}(data_quality)")
        con.commit()
    except Exception:
        pass


def _ensure_wallet_baseline_table(con):
    """Create baseline entities without committing an open caller transaction."""
    statements = (
        f"""CREATE TABLE IF NOT EXISTS {WALLET_BASELINES_TABLE} (
            baseline_id TEXT PRIMARY KEY,
            address TEXT NOT NULL,
            chain TEXT NOT NULL DEFAULT 'solana',
            baseline_ts REAL NOT NULL,
            holdings_json TEXT,
            source TEXT,
            max_age_sec REAL,
            created_at REAL NOT NULL DEFAULT (unixepoch())
        )""",
        f"""CREATE INDEX IF NOT EXISTS idx_wallet_baseline_address
            ON {WALLET_BASELINES_TABLE}(address)""",
        f"""CREATE INDEX IF NOT EXISTS idx_wallet_baseline_ts
            ON {WALLET_BASELINES_TABLE}(baseline_ts)""",
    )
    for stmt in statements:
        try:
            con.execute(stmt)
        except Exception:  # pragma: no cover - defensive on legacy schemas
            pass
    # Additive migration: baseline_ts column on wallet_snapshots (if missing).
    try:
        cols = {r[1] for r in con.execute(
            f"PRAGMA table_info({WALLET_TABLE})").fetchall()}
        if "baseline_ts" not in cols:
            con.execute(f"ALTER TABLE {WALLET_TABLE} ADD COLUMN baseline_ts REAL")
    except Exception:
        pass
def _insert_wallet_snapshot(con, data: dict, snap_id: Optional[str] = None,
                            now: Optional[float] = None,
                            write_baseline: bool = True) -> str:
    """Insert one wallet snapshot on an existing connection.

    The caller owns the transaction.  This lets the copy pipeline persist a
    signal, its snapshot and its checkpoint atomically.  A failed provider
    fetch (explicit UNAVAILABLE quality) is recorded for audit but never
    becomes a wallet baseline.
    """
    address = data.get("address")
    if not address:
        raise ValueError("address is required")
    now = time.time() if now is None else float(now)
    snap_id = snap_id or str(uuid.uuid4())
    quality = data.get("data_quality")
    con.execute(
        f"""INSERT INTO {WALLET_TABLE}
           (snapshot_id, address, chain, ts, confidence, provider,
            sources_json, balance_native, balance_usd, holding_count,
            pnl_24h_usd, pnl_7d_usd, pnl_24h_pct, win_rate, tx_count_24h,
            labels_json, holdings_json, raw_json, created_at,
            data_quality, finality_status, snapshot_digest, provider_ok,
            latest_signature, latest_slot)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                   ?, ?, ?, ?, ?, ?)""",
        (
            snap_id,
            str(address),
            str(data.get("chain", "solana")),
            float(data.get("timestamp") or now),
            str(data.get("confidence", CONFIDENCE_UNKNOWN)),
            data.get("provider"),
            None if not data.get("sources") else json.dumps(list(data["sources"])),
            _to_float(data.get("balance_native")),
            _to_float(data.get("balance_usd")),
            int(data.get("holding_count") or 0),
            _to_float(data.get("pnl_24h_usd")),
            _to_float(data.get("pnl_7d_usd")),
            _to_float(data.get("pnl_24h_pct")),
            _to_float(data.get("win_rate")),
            int(data.get("tx_count_24h") or 0),
            None if not data.get("labels") else json.dumps(list(data["labels"])),
            None if not data.get("holdings") else json.dumps(
                list(data["holdings"]), default=str),
            None if data.get("raw") is None else json.dumps(data["raw"], default=str),
            now,
            quality,
            data.get("finality_status"),
            data.get("snapshot_digest"),
            1 if data.get("provider_ok") else 0,
            data.get("latest_signature"),
            data.get("latest_slot"),
        ),
    )
    # Always ensure the schema exists so audit queries remain valid, but only
    # create a baseline from usable data.
    _ensure_wallet_baseline_table(con)
    if write_baseline and quality != DATA_QUALITY_UNAVAILABLE:
        existing = con.execute(
            f"SELECT baseline_id FROM {WALLET_BASELINES_TABLE} "
            f"WHERE address=? LIMIT 1", (str(address),)
        ).fetchone()
        if existing is None:
            con.execute(
                f"""INSERT INTO {WALLET_BASELINES_TABLE}
                   (baseline_id, address, chain, baseline_ts, holdings_json,
                    source, max_age_sec, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(uuid.uuid4()), str(address), str(data.get("chain", "solana")),
                    float(data.get("timestamp") or now),
                    json.dumps(list(data.get("holdings") or []), default=str),
                    data.get("provider"), None, now,
                ),
            )
    return snap_id


def record_wallet_snapshot(intel: WalletIntel | dict,
                           db_path=DEFAULT_DB) -> str:
    """Persist a WalletIntel snapshot.  Returns snapshot_id.

    Additive only: never deletes or modifies existing rows.
    """
    if isinstance(intel, WalletIntel):
        data = intel.to_dict()
    elif isinstance(intel, dict):
        data = dict(intel)
    else:
        raise ValueError("intel must be WalletIntel or dict")
    con = connect(db_path)
    try:
        _ensure_wallet_table(con)
        snap_id = _insert_wallet_snapshot(con, data)
        con.commit()
    finally:
        con.close()
    return snap_id


save_wallet_snapshot = record_wallet_snapshot
store_wallet_snapshot = record_wallet_snapshot


def get_wallet_snapshot(snapshot_id: str, db_path=DEFAULT_DB) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_wallet_table(con)
        row = con.execute(
            f"SELECT * FROM {WALLET_TABLE} WHERE snapshot_id=?",
            (snapshot_id,),
        ).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        con.close()


load_wallet_snapshot = get_wallet_snapshot


def latest_wallet_snapshot(address: str, db_path=DEFAULT_DB
                           ) -> Optional[dict]:
    con = connect(db_path)
    try:
        _ensure_wallet_table(con)
        row = con.execute(
            f"SELECT * FROM {WALLET_TABLE} WHERE address=? "
            f"AND (data_quality IS NULL OR data_quality != ?) "
            f"ORDER BY ts DESC LIMIT 1",
            (str(address), DATA_QUALITY_UNAVAILABLE),
        ).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        con.close()


def wallet_summary(db_path=DEFAULT_DB, period: Optional[float] = None) -> dict:
    con = connect(db_path)
    try:
        _ensure_wallet_table(con)
        where = ""
        params = ()
        if period is not None:
            cutoff = time.time() - float(period)
            where = " WHERE ts > ?"
            params = (cutoff,)
        rows = con.execute(
            f"SELECT confidence, COUNT(*) AS cnt FROM {WALLET_TABLE}{where} "
            f"GROUP BY confidence",
            params,
        ).fetchall()
        by_confidence = {r[0]: r[1] for r in rows}
        total = sum(by_confidence.values())
        latest = con.execute(
            f"SELECT * FROM {WALLET_TABLE}{where} ORDER BY ts DESC LIMIT 1",
            params,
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
# Per-wallet baseline helpers (Phase C1)
# ---------------------------------------------------------------------------


def record_wallet_baseline(address: str, holdings: Any = None,
                          baseline_ts: Optional[float] = None,
                          source: Optional[str] = None,
                          chain: str = "solana",
                          max_age_sec: Optional[float] = None,
                          db_path=DEFAULT_DB) -> str:
    """Persist a per-wallet baseline snapshot. Additive only."""
    if not address or not str(address).strip():
        raise ValueError("address is required")
    now = time.time()
    ts = float(baseline_ts) if baseline_ts is not None else now
    bid = str(uuid.uuid4())
    con = connect(db_path)
    try:
        _ensure_wallet_baseline_table(con)
        con.execute(
            f"""INSERT INTO {WALLET_BASELINES_TABLE}
               (baseline_id, address, chain, baseline_ts, holdings_json, source,
                max_age_sec, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                bid,
                str(address),
                str(chain),
                ts,
                None if holdings is None else json.dumps(list(holdings), default=str),
                source,
                _to_float(max_age_sec),
                now,
            ),
        )
        con.commit()
    finally:
        con.close()
    return bid


save_wallet_baseline = record_wallet_baseline


def latest_wallet_baseline(address: str, db_path=DEFAULT_DB) -> Optional[dict]:
    """Return the most recent persisted baseline for *address* (or None)."""
    if not address:
        return None
    con = connect(db_path)
    try:
        _ensure_wallet_baseline_table(con)
        row = con.execute(
            f"""SELECT * FROM {WALLET_BASELINES_TABLE}
                WHERE address=? ORDER BY baseline_ts DESC, created_at DESC LIMIT 1""",
            (str(address),),
        ).fetchone()
        if row is None:
            return None
        out = dict(row)
        # decode holdings
        try:
            out["holdings"] = _json_list(out.get("holdings_json"))
        except Exception:
            out["holdings"] = []
        return out
    finally:
        con.close()


load_wallet_baseline = latest_wallet_baseline


def wallet_baseline_age(address: str, now: Optional[float] = None,
                       db_path=DEFAULT_DB) -> Optional[float]:
    base = latest_wallet_baseline(address, db_path=db_path)
    if not base or base.get("baseline_ts") is None:
        return None
    n = time.time() if now is None else float(now)
    try:
        return max(0.0, n - float(base["baseline_ts"]))
    except (TypeError, ValueError):
        return None


def is_baseline_fresh(address: str, max_age_sec: float = 300.0,
                     now: Optional[float] = None,
                     db_path=DEFAULT_DB) -> bool:
    age = wallet_baseline_age(address, now=now, db_path=db_path)
    if age is None:
        return False
    try:
        return age <= float(max_age_sec)
    except (TypeError, ValueError):
        return False


def _json_list(value) -> list:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        result = json.loads(value)
        return result if isinstance(result, list) else []
    except (TypeError, ValueError):
        return []


# ---------------------------------------------------------------------------
# OOP-style wrapper
# ---------------------------------------------------------------------------


class WalletTracker:
    def __init__(self, sources: Optional[list[WalletSource]] = None,
                 caller: Optional[_RpcCaller] = None, db_path=DEFAULT_DB,
                 persist: bool = True):
        self.sources = sources or _default_sources(caller)
        self.caller = caller or _RpcCaller(name="wallet-tracker")
        self.db_path = db_path
        self.persist = persist

    def fetch(self, address: str, chain: str = "solana") -> WalletIntel:
        return fetch_wallet_intel(address=address, chain=chain,
                                  sources=self.sources, caller=self.caller)

    def safe_fetch(self, address: str, chain: str = "solana") -> WalletIntel:
        return safe_fetch_wallet_intel(address=address, chain=chain,
                                       sources=self.sources,
                                       caller=self.caller)

    def record(self, intel: WalletIntel | dict) -> str:
        return record_wallet_snapshot(intel, db_path=self.db_path)

    def latest(self, address: str) -> Optional[dict]:
        return latest_wallet_snapshot(address, db_path=self.db_path)

    def summary(self, period: Optional[float] = None) -> dict:
        return wallet_summary(db_path=self.db_path, period=period)


WalletIntelTracker = WalletTracker
WalletTrackerAlias = WalletTracker


__all__ = [
    "WALLET_VERSION",
    "WALLET_TABLE",
    "CONFIDENCE_HIGH",
    "CONFIDENCE_MEDIUM",
    "CONFIDENCE_LOW",
    "CONFIDENCE_UNKNOWN",
    "SOURCE_GMGM",
    "SOURCE_RPC",
    "SOURCE_WALLET",
    "DEFAULT_WALLET_CACHE_TTL_SEC",
    "DEFAULT_WALLET_RATE_LIMIT_RPS",
    "DEFAULT_WALLET_CIRCUIT_FAILURE_THRESHOLD",
    "DEFAULT_WALLET_CIRCUIT_RESET_SEC",
    "DEFAULT_WALLET_RETRY_MAX",
    "DEFAULT_WALLET_RETRY_BASE_SEC",
    "DEFAULT_WALLET_FETCH_TIMEOUT_SEC",
    "DEFAULT_WALLET_MAX_ACTIVE_SNAPSHOTS",
    "SOL_LAMPORTS",
    "DATA_QUALITY_OK",
    "DATA_QUALITY_DEGRADED",
    "DATA_QUALITY_UNAVAILABLE",
    "FINALITY_CONFIRMED",
    "FINALITY_UNKNOWN",
    "snapshot_digest",
    "_RpcCaller",
    "WalletSource",
    "GMGNWalletSource",
    "RPCWalletSource",
    "WalletIntel",
    "normalize_wallet_intel",
    "fetch_wallet_intel",
    "safe_fetch_wallet_intel",
    "fetch_wallet",
    "wallet_for_decision",
    "record_wallet_snapshot",
    "save_wallet_snapshot",
    "store_wallet_snapshot",
    "get_wallet_snapshot",
    "load_wallet_snapshot",
    "latest_wallet_snapshot",
    "wallet_summary",
    "WalletTracker",
    "WalletIntelTracker",
    "WalletTrackerAlias",
    "WALLET_BASELINES_TABLE",
    "record_wallet_baseline",
    "save_wallet_baseline",
    "latest_wallet_baseline",
    "load_wallet_baseline",
    "wallet_baseline_age",
    "is_baseline_fresh",
]
