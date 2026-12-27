"""Quote-only adapter for the Jupiter Swap API V2 (Copy Trading).

The adapter is intended solely for PAPER quotes and position valuation:
  * calls GET /swap/v2/order WITHOUT the parameter ``taker``,
  * never builds, signs or sends transactions,
  * does not call /execute, does not read the API key and does not import the signer,
  * has no access to the wallet or to the seed/private key.

Documentation (verified 2026-11-26):
  * https://developers.jup.ag/docs/api-reference/swap/order
  * https://developers.jup.ag/docs/portal/rate-limits

Keyless limit: 0.5 RPS / 30 requests in a 60-second sliding window,
per organisation. We do not bypass the limit by rotating keys or IPs.
"""


# Table of contents (sections):
# 1. Konfiguracja i stale
# 2. Model QuoteResult i rate limiter
# 3. The /order response parser
# 4. JupiterQuoteAdapter (quote, exit_quote, health)
# 5. Persistence of quote snapshots


import hashlib
import json
import os
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

from .store import connect, DEFAULT_DB


# --- 1. Konfiguracja i stale -------------------------------------------------

PROVIDER = "jupiter"
QUOTE_ENDPOINT = "/order"
QUOTE_MODE = "QUOTE_ONLY"
QUOTE_SCHEMA_VERSION = 1

DEFAULT_BASE_URL = os.getenv(
    "COPY_JUPITER_BASE", "https://api.jup.ag/swap/v2"
).rstrip("/")
DEFAULT_RPS = float(os.getenv("COPY_JUPITER_RPS", "0.5"))
DEFAULT_WINDOW_SEC = 60.0
DEFAULT_MAX_PER_WINDOW = int(os.getenv("COPY_JUPITER_MAX_PER_WINDOW", "30"))
# Max wait time for a limiter slot (s). A longer wait = rejection
# quotes (rate_limited), so that the copy tick fits within the time budget.
DEFAULT_MAX_WAIT_SEC = float(os.getenv("COPY_JUPITER_MAX_WAIT_SEC", "5"))
DEFAULT_CACHE_TTL_SEC = float(os.getenv("COPY_JUPITER_CACHE_TTL_SEC", "5"))
DEFAULT_ENTRY_MAX_AGE_SEC = float(os.getenv("COPY_QUOTE_MAX_AGE_ENTRY_SEC", "10"))
DEFAULT_EXIT_MAX_AGE_SEC = float(os.getenv("COPY_QUOTE_MAX_AGE_EXIT_SEC", "20"))
DEFAULT_TIMEOUT_SEC = float(os.getenv("COPY_JUPITER_TIMEOUT_SEC", "10"))
DEFAULT_MAX_CONCURRENCY = max(
    1, int(os.getenv("COPY_JUPITER_MAX_CONCURRENCY", "2"))
)

STATUS_OK = "OK"
STATUS_NO_ROUTE = "NO_ROUTE"
STATUS_RATE_LIMITED = "RATE_LIMITED"
STATUS_PROVIDER_ERROR = "PROVIDER_ERROR"
STATUS_TIMEOUT = "TIMEOUT"
STATUS_INVALID_RESPONSE = "INVALID_RESPONSE"
STATUS_INVALID_REQUEST = "INVALID_REQUEST"
STATUS_STALE = "STALE"
STATUS_PRICE_IMPACT_TOO_HIGH = "PRICE_IMPACT_TOO_HIGH"
STATUS_ROUTE_MINT_MISMATCH = "ROUTE_MINT_MISMATCH"

R_QUOTE_ONLY = "QUOTE_ONLY"
R_NO_TAKER = "NO_TAKER_SENT"
R_INVALID_AMOUNT = "INVALID_AMOUNT"
R_SAME_MINT = "SAME_MINT"
R_BAD_MINT = "BAD_MINT"
R_RATE_LIMITED_LOCAL = "RATE_LIMITED_LOCAL"
R_RATE_LIMITED_CONFIG = "RATE_LIMITED_CONFIG"
R_RATE_LIMITED_PROVIDER = "RATE_LIMITED_PROVIDER"
R_PROVIDER_HTTP = "PROVIDER_HTTP"
R_AUTH_REQUIRED = "AUTH_REQUIRED_NO_KEY_ADDED"
R_TIMEOUT = "PROVIDER_TIMEOUT"
R_TRANSPORT = "PROVIDER_TRANSPORT"
R_INVALID_JSON = "INVALID_JSON"
R_MISSING_IN_AMOUNT = "MISSING_IN_AMOUNT"
R_MISSING_OUT_AMOUNT = "MISSING_OUT_AMOUNT"
R_AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
R_MINT_MISMATCH = "MINT_MISMATCH"
R_NO_ROUTE = "NO_ROUTE_OR_LIQUIDITY"
R_PRICE_IMPACT_MISSING = "PRICE_IMPACT_MISSING"
R_DEPRECATED_IMPACT = "DEPRECATED_PRICE_IMPACT_PCT_IGNORED"
R_PRICE_IMPACT_TOO_HIGH = "PRICE_IMPACT_TOO_HIGH"
R_STALE_QUOTE = "STALE_QUOTE"
R_ROUTE_ENDPOINT_MISMATCH = "ROUTE_ENDPOINT_MISMATCH"
R_UNEXPECTED_ROUTE_MINT = "UNEXPECTED_ROUTE_MINT"
R_PROVIDER_ERROR = "PROVIDER_ERROR_FIELD"

_SENSITIVE_KEYS = (
    "secret",
    "private",
    "authorization",
    "api_key",
    "apikey",
    "password",
    "seed",
    "taker",
)
_MAX_RAW_CHARS = 20000


def _to_float(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out in (float("inf"), float("-inf")):
        return None
    return out


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _clean(value: Any) -> Any:
    """Removes potentially sensitive fields from the raw response for the audit."""
    if isinstance(value, dict):
        return {
            str(k): ("[REDACTED]" if any(s in str(k).lower() for s in _SENSITIVE_KEYS)
                     else _clean(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _raw_json(payload: Any) -> str:
    try:
        text = json.dumps(_clean(payload), sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = "[unserializable response]"
    if len(text) > _MAX_RAW_CHARS:
        return text[:_MAX_RAW_CHARS] + "...[TRUNCATED]"
    return text


def _hash(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


# --- 2. Model QuoteResult i rate limiter ------------------------------------


class QuoteResult(dict):
    """The quote result. It is never trade authorisation nor a fill."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(kwargs)
        self.__dict__.update(kwargs)

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def to_dict(self) -> dict:
        return dict(self)

    def to_json(self) -> str:
        return json.dumps(self, sort_keys=True, default=str)


class _RateLimiter:
    """A central, deterministic limiter 0.5 RPS / 30 req / 60 s.

    ``sleep`` i ``now`` are injected so that tests are offline and fast.
    """

    def __init__(self, rps: float, window_sec: float, max_per_window: int,
                 now: Callable[[], float], sleep: Callable[[float], None],
                 max_wait_sec: float = DEFAULT_MAX_WAIT_SEC) -> None:
        self.max_wait_sec = float(max_wait_sec)
        self.rps = float(rps)
        self.window_sec = float(window_sec)
        self.max_per_window = int(max_per_window)
        self._now = now
        self._sleep = sleep
        self._blocked = self.rps <= 0 or self.max_per_window <= 0
        self.interval = (1.0 / self.rps) if self.rps > 0 else float("inf")
        self._calls: deque = deque()
        self._reset_until = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> tuple:
        """Reserve a slot. Returns (ok, wait_sec, reason_code)."""
        with self._lock:
            if self._blocked:
                return False, 0.0, R_RATE_LIMITED_CONFIG
            while True:
                now = float(self._now())
                while self._calls and self._calls[0] <= now - self.window_sec:
                    self._calls.popleft()
                waits = [0.0]
                if self._calls:
                    waits.append(self._calls[-1] + self.interval - now)
                if len(self._calls) >= self.max_per_window:
                    waits.append(self._calls[0] + self.window_sec - now)
                if self._reset_until > now:
                    waits.append(self._reset_until - now)
                wait = max(waits)
                if wait <= 0:
                    self._calls.append(now)
                    return True, 0.0, None
                if wait > self.max_wait_sec:
                    # We do not sleep (and do not hold the lock) longer than the budget - we reject.
                    return False, wait, R_RATE_LIMITED_LOCAL
                self._sleep(wait)
                #_a test sleep may not advance the clock - we do not loop forever
                if float(self._now()) <= now:
                    return False, wait, R_RATE_LIMITED_LOCAL

    def penalize(self, reset_ts: Any) -> None:
        reset = _to_float(reset_ts)
        if reset is None:
            return
        with self._lock:
            self._reset_until = max(self._reset_until, reset)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "rps": self.rps,
                "window_sec": self.window_sec,
                "max_per_window": self.max_per_window,
                "calls_in_window": len(self._calls),
                "reset_until": self._reset_until,
                "blocked": self._blocked,
            }


class _Flight:
    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: Optional[QuoteResult] = None


def _default_http_get(url: str, params: dict, headers: dict, timeout: float):
    import requests  # optional, loaded only on a real call
    return requests.get(url, params=params, headers=headers, timeout=timeout)


# --- 3. The /order response parser --------------------------------------------


def _parse_order(payload: Any, input_mint: str, output_mint: str,
                 amount_raw: int, slippage_bps: Optional[int], now: float,
                 response_ms: float, max_age_sec: float,
                 max_price_impact_pct: Optional[float],
                 allowed_mints: Optional[set]) -> QuoteResult:
    status = STATUS_OK
    reasons = [R_QUOTE_ONLY, R_NO_TAKER]

    def block(new_status: str, reason: str) -> None:
        nonlocal status
        if reason not in reasons:
            reasons.append(reason)
        priority = {
            STATUS_INVALID_RESPONSE: 90,
            STATUS_ROUTE_MINT_MISMATCH: 80,
            STATUS_NO_ROUTE: 70,
            STATUS_PRICE_IMPACT_TOO_HIGH: 60,
            STATUS_STALE: 50,
            STATUS_PROVIDER_ERROR: 40,
        }
        if priority.get(new_status, 0) > priority.get(status, 0):
            status = new_status

    if not isinstance(payload, dict):
        block(STATUS_INVALID_RESPONSE, R_INVALID_JSON)
        payload = {}

    if payload.get("error") or payload.get("errorMessage") or payload.get("errorCode") is not None:
        block(STATUS_PROVIDER_ERROR, R_PROVIDER_ERROR)

    returned_in = payload.get("inputMint")
    returned_out = payload.get("outputMint")
    if returned_in is not None and returned_in != input_mint:
        block(STATUS_ROUTE_MINT_MISMATCH, R_MINT_MISMATCH)
    if returned_out is not None and returned_out != output_mint:
        block(STATUS_ROUTE_MINT_MISMATCH, R_MINT_MISMATCH)

    in_amount = _to_int(payload.get("inAmount"))
    out_amount = _to_int(payload.get("outAmount"))
    if in_amount is None or in_amount <= 0:
        block(STATUS_INVALID_RESPONSE, R_MISSING_IN_AMOUNT)
        in_amount = 0
    elif in_amount != amount_raw:
        block(STATUS_INVALID_RESPONSE, R_AMOUNT_MISMATCH)
    if out_amount is None or out_amount <= 0:
        block(STATUS_NO_ROUTE, R_NO_ROUTE)
        out_amount = 0

    impact = _to_float(payload.get("priceImpact"))
    if impact is None:
        reasons.append(R_PRICE_IMPACT_MISSING)
        if payload.get("priceImpactPct") is not None:
            reasons.append(R_DEPRECATED_IMPACT)
    if (impact is not None and max_price_impact_pct is not None
            and abs(impact) > float(max_price_impact_pct)):
        block(STATUS_PRICE_IMPACT_TOO_HIGH, R_PRICE_IMPACT_TOO_HIGH)

    route = []
    route_mints = []
    plan = payload.get("routePlan")
    if isinstance(plan, list):
        for step in plan:
            info = step.get("swapInfo") if isinstance(step, dict) else None
            if not isinstance(info, dict):
                continue
            item = {
                "label": info.get("label"),
                "input_mint": info.get("inputMint"),
                "output_mint": info.get("outputMint"),
                "in_amount_raw": info.get("inAmount"),
                "out_amount_raw": info.get("outAmount"),
                "percent": _to_float(step.get("percent")),
                "bps": _to_float(step.get("bps")),
            }
            route.append(item)
            for mint in (item["input_mint"], item["output_mint"]):
                if mint and mint not in route_mints:
                    route_mints.append(mint)
    if route:
        if route[0]["input_mint"] != input_mint or route[-1]["output_mint"] != output_mint:
            block(STATUS_ROUTE_MINT_MISMATCH, R_ROUTE_ENDPOINT_MISMATCH)
        if allowed_mints:
            for mint in route_mints:
                if mint not in allowed_mints:
                    block(STATUS_ROUTE_MINT_MISMATCH, R_UNEXPECTED_ROUTE_MINT)
                    break

    quote_id = _hash({
        "provider": PROVIDER,
        "endpoint": QUOTE_ENDPOINT,
        "input_mint": input_mint,
        "output_mint": output_mint,
        "amount_raw": amount_raw,
        "out_amount_raw": out_amount,
        "quoted_at": round(float(now), 6),
        "request_id": payload.get("requestId"),
        "quote_id": payload.get("quoteId"),
    })

    return QuoteResult(
        quote_id=quote_id,
        provider=PROVIDER,
        endpoint=QUOTE_ENDPOINT,
        mode=QUOTE_MODE,
        status=status,
        acceptable=status == STATUS_OK,
        reason_codes=reasons,
        input_mint=input_mint,
        output_mint=output_mint,
        amount_raw=int(amount_raw),
        out_amount_raw=int(out_amount),
        other_amount_threshold_raw=payload.get("otherAmountThreshold"),
        slippage_bps=slippage_bps,
        route=route,
        route_mints=route_mints,
        router=payload.get("router"),
        request_id=payload.get("requestId"),
        fee_bps=_to_int(payload.get("feeBps")),
        platform_fee=payload.get("platformFee"),
        signature_fee_lamports=_to_float(payload.get("signatureFeeLamports")),
        prioritization_fee_lamports=_to_float(payload.get("prioritizationFeeLamports")),
        rent_fee_lamports=_to_float(payload.get("rentFeeLamports")),
        price_impact_pct=impact,
        max_age_sec=float(max_age_sec),
        quoted_at=float(now),
        provider_timestamp=None,
        quote_age_ms=0,
        response_ms=float(response_ms),
        provider_total_time_ms=_to_float(payload.get("totalTime")),
        normalizer_version=QUOTE_SCHEMA_VERSION,
        signable=False,
        taker_sent=False,
        cache_hit=False,
        coalesced=False,
        raw_response=_raw_json(payload),
    )


# --- 4. JupiterQuoteAdapter -------------------------------------------------


class JupiterQuoteAdapter:
    """Quotes only: no taker, no transaction, no /execute, no keys."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, rps: float = DEFAULT_RPS,
                 window_sec: float = DEFAULT_WINDOW_SEC,
                 max_per_window: int = DEFAULT_MAX_PER_WINDOW,
                 cache_ttl_sec: float = DEFAULT_CACHE_TTL_SEC,
                 timeout_sec: float = DEFAULT_TIMEOUT_SEC,
                 max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
                 http_get: Optional[Callable] = None,
                 now: Optional[Callable[[], float]] = None,
                 sleep: Optional[Callable[[float], None]] = None) -> None:
        self.base_url = str(base_url).rstrip("/")
        self.timeout_sec = float(timeout_sec)
        self.cache_ttl_sec = float(cache_ttl_sec)
        self.http_get = http_get or _default_http_get
        self._now = now or time.time
        self._sleep = sleep or time.sleep
        self.limiter = _RateLimiter(
            rps, window_sec, max_per_window, self._now, self._sleep
        )
        self._sem = threading.BoundedSemaphore(max(1, int(max_concurrency)))
        self._state_lock = threading.Lock()
        self._cache: dict = {}
        self._inflight: dict = {}
        self._last_status: Optional[str] = None
        self._last_success_at: Optional[float] = None

    # --- helpers

    def _base_result(self, input_mint: str, output_mint: str, amount_raw: int,
                     slippage_bps: Optional[int], now: float, status: str,
                     reasons: list) -> QuoteResult:
        return QuoteResult(
            quote_id=_hash({
                "provider": PROVIDER,
                "input_mint": input_mint,
                "output_mint": output_mint,
                "amount_raw": amount_raw,
                "slippage_bps": slippage_bps,
                "status": status,
                "now": round(float(now), 6),
            }),
            provider=PROVIDER,
            endpoint=QUOTE_ENDPOINT,
            mode=QUOTE_MODE,
            status=status,
            acceptable=False,
            reason_codes=reasons,
            input_mint=input_mint,
            output_mint=output_mint,
            amount_raw=int(amount_raw),
            out_amount_raw=0,
            slippage_bps=slippage_bps,
            route=[],
            route_mints=[],
            price_impact_pct=None,
            quoted_at=float(now),
            provider_timestamp=None,
            quote_age_ms=0,
            response_ms=0.0,
            normalizer_version=QUOTE_SCHEMA_VERSION,
            signable=False,
            taker_sent=False,
            cache_hit=False,
            coalesced=False,
            raw_response="{}",
        )

    def _remember(self, result: QuoteResult) -> None:
        with self._state_lock:
            self._last_status = result["status"]
            if result["status"] == STATUS_OK:
                self._last_success_at = float(result["quoted_at"])

    def _storable(self, result: QuoteResult, now: float, max_age_sec: float,
                  cache_hit: bool = False, coalesced: bool = False) -> QuoteResult:
        age_ms = max(0, int((float(now) - float(result["quoted_at"])) * 1000))
        values = dict(result)
        values.update({
            "quote_age_ms": age_ms,
            "cache_hit": bool(cache_hit),
            "coalesced": bool(coalesced),
            "acceptable": bool(
                result["status"] == STATUS_OK and age_ms <= float(max_age_sec) * 1000
            ),
        })
        if age_ms > float(max_age_sec) * 1000 and values["status"] == STATUS_OK:
            values["status"] = STATUS_STALE
            codes = list(values["reason_codes"])
            if R_STALE_QUOTE not in codes:
                codes.append(R_STALE_QUOTE)
            values["reason_codes"] = codes
        return QuoteResult(**values)

    def _cache_get(self, key: tuple, now: float, max_age_sec: float):
        ttl = min(self.cache_ttl_sec, float(max_age_sec))
        with self._state_lock:
            item = self._cache.get(key)
            if not item:
                return None
            if float(now) - item[0] > ttl:
                self._cache.pop(key, None)
                return None
            return item[1]

    def _cache_put(self, key: tuple, result: QuoteResult, now: float) -> None:
        with self._state_lock:
            self._cache[key] = (float(now), result)

    # --- public API

    def quote(self, input_mint: str, output_mint: str, amount_raw: int,
              slippage_bps: Optional[int] = None, *,
              max_age_sec: Optional[float] = None,
              max_price_impact_pct: Optional[float] = None,
              allowed_mints: Optional[set] = None,
              context: Optional[str] = None,
              persist_db=None, fresh=False) -> QuoteResult:
        """Returns a quote-only quote. It never signs or sends a tx."""
        now = float(self._now())
        max_age = float(max_age_sec) if max_age_sec is not None else DEFAULT_ENTRY_MAX_AGE_SEC
        reasons: list = []

        if not isinstance(input_mint, str) or not input_mint.strip():
            reasons.append(R_BAD_MINT)
        if not isinstance(output_mint, str) or not output_mint.strip():
            reasons.append(R_BAD_MINT)
        amount = _to_int(amount_raw)
        if amount is None or amount <= 0:
            reasons.append(R_INVALID_AMOUNT)
        if input_mint == output_mint:
            reasons.append(R_SAME_MINT)
        if reasons:
            result = self._base_result(
                str(input_mint), str(output_mint), amount or 0,
                slippage_bps, now, STATUS_INVALID_REQUEST, reasons
            )
            self._remember(result)
            return result

        if slippage_bps is not None:
            slip = _to_int(slippage_bps)
            if slip is None or not 0 <= slip <= 10000:
                result = self._base_result(
                    input_mint, output_mint, amount, slippage_bps, now,
                    STATUS_INVALID_REQUEST, ["INVALID_SLIPPAGE_BPS"]
                )
                self._remember(result)
                return result
            slippage_bps = slip

        key = (input_mint, output_mint, amount, slippage_bps)
        cached = None if fresh else self._cache_get(key, now, max_age)
        if cached is not None:
            result = self._storable(cached, now, max_age, cache_hit=True)
            self._remember(result)
            return result

        leader = False
        flight = None
        with self._state_lock:
            existing = self._inflight.get(key)
            if existing is not None:
                flight = existing
            else:
                flight = _Flight()
                self._inflight[key] = flight
                leader = True
        if not leader:
            flight.event.wait()
            waited = flight.result or self._base_result(
                input_mint, output_mint, amount, slippage_bps,
                float(self._now()), STATUS_PROVIDER_ERROR, [R_TRANSPORT]
            )
            result = self._storable(
                waited, float(self._now()), max_age, coalesced=True
            )
            self._remember(result)
            return result

        result = None
        self._sem.acquire()
        try:
            params = {
                "inputMint": input_mint,
                "outputMint": output_mint,
                "amount": str(amount),
            }
            if slippage_bps is not None:
                params["slippageBps"] = str(slippage_bps)
            # A hard guarantee: no quote-only path sends taker/payer.
            if "taker" in params or "payer" in params:
                raise RuntimeError("quote-only must not contain taker/payer")

            ok, _wait, reason = self.limiter.acquire()
            if not ok:
                result = self._base_result(
                    input_mint, output_mint, amount, slippage_bps,
                    float(self._now()), STATUS_RATE_LIMITED, [reason or R_RATE_LIMITED_LOCAL]
                )
            else:
                result = self._do_get(
                    params, input_mint, output_mint, amount, slippage_bps,
                    max_age, max_price_impact_pct, allowed_mints
                )
        finally:
            try:
                if result is not None and result["status"] == STATUS_OK:
                    self._cache_put(key, result, float(self._now()))
                flight.result = result
            finally:
                flight.event.set()
                with self._state_lock:
                    self._inflight.pop(key, None)
                self._sem.release()

        if result is None:  # defensively - _do_get always returns a result
            result = self._base_result(
                input_mint, output_mint, amount, slippage_bps,
                float(self._now()), STATUS_PROVIDER_ERROR, [R_TRANSPORT]
            )
        result = self._storable(result, float(self._now()), max_age)
        self._remember(result)
        if persist_db is not None:
            try:
                record_quote_snapshot(result, db_path=persist_db, context=context)
            except Exception:
                # The audit must not change the decision - a missing record is WAIT/REJECT in Stage 3.
                result = QuoteResult(**dict(result, quote_persisted=False))
            else:
                result = QuoteResult(**dict(result, quote_persisted=True))
        return result

    def exit_quote(self, output_mint: str, token_mint: str, token_amount_raw: int,
                   **kwargs) -> QuoteResult:
        """Exit quote token -> asset. A longer, separate quote age limit."""
        kwargs.setdefault("max_age_sec", DEFAULT_EXIT_MAX_AGE_SEC)
        return self.quote(token_mint, output_mint, token_amount_raw, **kwargs)

    def _do_get(self, params: dict, input_mint: str, output_mint: str,
                amount: int, slippage_bps: Optional[int], max_age: float,
                max_price_impact_pct: Optional[float],
                allowed_mints: Optional[set]) -> QuoteResult:
        url = self.base_url + QUOTE_ENDPOINT
        headers = {"User-Agent": "cryptobot-copy-quote/1.0"}
        started = float(self._now())
        try:
            response = self.http_get(
                url, params=params, headers=headers, timeout=self.timeout_sec
            )
        except Exception as exc:
            name = type(exc).__name__
            if "Timeout" in name or isinstance(exc, TimeoutError):
                status, reason = STATUS_TIMEOUT, R_TIMEOUT
            else:
                status, reason = STATUS_PROVIDER_ERROR, R_TRANSPORT
            now = float(self._now())
            return self._base_result(
                input_mint, output_mint, amount, slippage_bps, now, status,
                [reason, name[:80]]
            )
        now = float(self._now())
        response_ms = max(0.0, (now - started) * 1000.0)
        code = int(getattr(response, "status_code", 0) or 0)
        resp_headers = getattr(response, "headers", {}) or {}
        get_header = getattr(resp_headers, "get", lambda _k, _d=None: _d)
        reset = get_header("x-ratelimit-reset")

        if code == 429:
            self.limiter.penalize(reset)
            return self._base_result(
                input_mint, output_mint, amount, slippage_bps, now,
                STATUS_RATE_LIMITED, [R_RATE_LIMITED_PROVIDER]
            )
        if code in (401, 403):
            return self._base_result(
                input_mint, output_mint, amount, slippage_bps, now,
                STATUS_PROVIDER_ERROR, [R_AUTH_REQUIRED]
            )
        if code >= 500 or code <= 0:
            return self._base_result(
                input_mint, output_mint, amount, slippage_bps, now,
                STATUS_PROVIDER_ERROR, [R_PROVIDER_HTTP, "HTTP_{}".format(code or "NONE")]
            )
        if code >= 400:
            return self._base_result(
                input_mint, output_mint, amount, slippage_bps, now,
                STATUS_PROVIDER_ERROR, [R_PROVIDER_HTTP, "HTTP_{}".format(code)]
            )

        try:
            payload = response.json()
        except Exception:
            return self._base_result(
                input_mint, output_mint, amount, slippage_bps, now,
                STATUS_INVALID_RESPONSE, [R_INVALID_JSON]
            )
        if not isinstance(payload, dict):
            return self._base_result(
                input_mint, output_mint, amount, slippage_bps, now,
                STATUS_INVALID_RESPONSE, [R_INVALID_JSON]
            )
        # A successful order includes the reset timestamp even with quota left.
        # Keep the local cadence; only wait for reset on exhaustion or HTTP 429.
        if reset is not None and _to_int(get_header("x-ratelimit-remaining")) == 0:
            self.limiter.penalize(reset)
        return _parse_order(
            payload, input_mint, output_mint, amount, slippage_bps, now,
            response_ms, max_age, max_price_impact_pct, allowed_mints
        )

    def health(self) -> dict:
        snapshot = self.limiter.snapshot()
        with self._state_lock:
            snapshot.update({
                "provider": PROVIDER,
                "endpoint": QUOTE_ENDPOINT,
                "mode": QUOTE_MODE,
                "last_status": self._last_status,
                "last_success_at": self._last_success_at,
                "cache_entries": len(self._cache),
            })
        return snapshot


# --- 5. Persystencja quote snapshots ----------------------------------------


def _ensure_quote_table(con) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS copy_quote_snapshots (
          quote_id TEXT PRIMARY KEY,
          input_mint TEXT,
          output_mint TEXT,
          amount_raw INTEGER,
          out_amount_raw INTEGER,
          route_json TEXT,
          price_impact_pct REAL,
          fee_bps INTEGER,
          status TEXT,
          reason_codes_json TEXT,
          quoted_at REAL,
          quote_age_ms INTEGER,
          provider TEXT,
          endpoint TEXT,
          raw_response TEXT,
          context TEXT,
          schema_version INTEGER,
          created_at REAL
        )
    """)
    con.execute("""
        CREATE INDEX IF NOT EXISTS idx_copy_quote_snapshots_mints
        ON copy_quote_snapshots(input_mint, output_mint, quoted_at)
    """)


def record_quote_snapshot(result: QuoteResult, db_path=DEFAULT_DB,
                          context: Optional[str] = None) -> str:
    """Save the quote to the existing database. Idempotent by quote_id."""
    qid = str(result.get("quote_id") or "")
    if not qid:
        raise ValueError("quote_id is required")
    with connect(db_path) as con:
        _ensure_quote_table(con)
        values = (
            qid,
            result.get("input_mint"),
            result.get("output_mint"),
            int(result.get("amount_raw") or 0),
            int(result.get("out_amount_raw") or 0),
            json.dumps(result.get("route") or [], sort_keys=True, default=str),
            _to_float(result.get("price_impact_pct")),
            _to_int(result.get("fee_bps")),
            str(result.get("status") or "UNKNOWN"),
            json.dumps(result.get("reason_codes") or [], sort_keys=True),
            float(result.get("quoted_at") or 0.0),
            int(result.get("quote_age_ms") or 0),
            str(result.get("provider") or PROVIDER),
            str(result.get("endpoint") or QUOTE_ENDPOINT),
            str(result.get("raw_response") or "{}"),
            context,
            QUOTE_SCHEMA_VERSION,
            float(result.get("quoted_at") or 0.0),
        )
        sql = """INSERT OR IGNORE INTO copy_quote_snapshots
            (quote_id, input_mint, output_mint, amount_raw, out_amount_raw,
             route_json, price_impact_pct, fee_bps, status, reason_codes_json,
             quoted_at, quote_age_ms, provider, endpoint, raw_response,
             context, schema_version, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""
        if getattr(con, "backend", "sqlite") == "postgres":
            sql = sql.replace("INSERT OR IGNORE", "INSERT") + (
                " ON CONFLICT (quote_id) DO NOTHING"
            )
        con.execute(sql, values)
    return qid


def list_quote_snapshots(limit: int = 50, db_path=DEFAULT_DB) -> list:
    with connect(db_path) as con:
        _ensure_quote_table(con)
        cur = con.execute(
            "SELECT * FROM copy_quote_snapshots ORDER BY quoted_at DESC LIMIT ?",
            (max(1, int(limit)),)
        )
        return [dict(row) for row in cur.fetchall()]


__all__ = [
    "PROVIDER", "QUOTE_ENDPOINT", "QUOTE_MODE", "QUOTE_SCHEMA_VERSION",
    "STATUS_OK", "STATUS_NO_ROUTE", "STATUS_RATE_LIMITED",
    "STATUS_PROVIDER_ERROR", "STATUS_TIMEOUT", "STATUS_INVALID_RESPONSE",
    "STATUS_INVALID_REQUEST", "STATUS_STALE", "STATUS_PRICE_IMPACT_TOO_HIGH",
    "STATUS_ROUTE_MINT_MISMATCH",
    "QuoteResult", "JupiterQuoteAdapter", "record_quote_snapshot",
    "list_quote_snapshots",
]
