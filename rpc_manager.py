"""Shared read-only Solana RPC manager with bounded failover.

Free-only: endpoints are taken only from explicit configuration. No provider is
enabled automatically and no billing/quota assumptions are hard-coded.
"""

import json
import logging
import os
import threading
import time
from typing import Any, Optional
from urllib.parse import urlsplit

try:
    import requests
except ImportError:  # pragma: no cover - requests is a base dependency
    requests = None


log = logging.getLogger("dexbot.rpc")


def redact_url(url: str) -> str:
    """Return a safe label for an endpoint, never exposing credentials."""
    if not url:
        return "not configured"
    try:
        parts = urlsplit(url)
        host = parts.hostname or parts.netloc or "configured endpoint"
        return f"{parts.scheme}://{host}/..." if parts.scheme else host
    except ValueError:
        return "configured endpoint"


def _normalize(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def _dedup(urls):
    seen = set()
    out = []
    for u in urls:
        n = _normalize(u)
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


class RpcUnavailable(RuntimeError):
    """Raised when every configured RPC endpoint fails for a request."""


class RpcManager:
    """Thread-safe, in-memory RPC provider manager."""

    def __init__(self, endpoints, timeout: float = 6.0,
                 failure_threshold: int = 2, cooldown_sec: float = 30.0,
                 recovery_check_sec: float = 60.0):
        self.timeout = float(timeout)
        self.failure_threshold = int(failure_threshold)
        self.cooldown_sec = float(cooldown_sec)
        self.recovery_check_sec = float(recovery_check_sec)
        self.endpoints = _dedup(endpoints or [])
        self._lock = threading.RLock()
        self._health = {
            url: {
                "label": f"RPC {index}",
                "status": "configured",
                "consecutive_failures": 0,
                "last_success": None,
                "last_failure": None,
                "last_error": None,
                "last_latency_ms": None,
                "cooldown_until": 0.0,
                "requests": 0,
                "failures": 0,
            }
            for index, url in enumerate(self.endpoints, start=1)
        }
        self.failover_count = 0
        self._active = self.endpoints[0] if self.endpoints else None

    @classmethod
    def from_env(cls) -> "RpcManager":
        primary = os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com")
        raw_fallbacks = os.getenv("SOLANA_RPC_FALLBACKS", "")
        fallbacks = [x.strip() for x in raw_fallbacks.split(",") if x.strip()]
        timeout = float(os.getenv("RPC_REQUEST_TIMEOUT", os.getenv("SAFE_RPC_TIMEOUT", "6")))
        threshold = int(os.getenv("RPC_FAILURE_THRESHOLD", "2"))
        cooldown = float(os.getenv("RPC_COOLDOWN_SEC", "30"))
        recovery = float(os.getenv("RPC_RECOVERY_CHECK_SEC", "60"))
        enabled = os.getenv("RPC_FAILOVER_ENABLED", "true").strip().lower() in ("1", "true", "yes")
        endpoints = [primary] + (fallbacks if enabled else [])
        return cls(endpoints, timeout=timeout, failure_threshold=threshold,
                   cooldown_sec=cooldown, recovery_check_sec=recovery)

    def configured(self) -> bool:
        return bool(self.endpoints)

    def _eligible(self, url: str, now: float) -> bool:
        h = self._health[url]
        return now >= h["cooldown_until"]

    def _ordered_endpoints(self, now: float):
        # Prefer the configured active endpoint first when it is not cooling down.
        ordered = []
        if self._active in self._health and self._eligible(self._active, now):
            ordered.append(self._active)
        for url in self.endpoints:
            if url not in ordered and self._eligible(url, now):
                ordered.append(url)
        # If everything is cooling down, allow a single probe of the primary.
        if not ordered and self.endpoints:
            ordered.append(self.endpoints[0])
        return ordered

    def _mark_success(self, url: str, latency_ms: float):
        with self._lock:
            h = self._health[url]
            h["status"] = "healthy"
            h["consecutive_failures"] = 0
            h["last_success"] = time.time()
            h["last_latency_ms"] = latency_ms
            h["last_error"] = None
            h["cooldown_until"] = 0.0
            self._active = url

    def _mark_failure(self, url: str):
        with self._lock:
            h = self._health[url]
            h["consecutive_failures"] += 1
            h["failures"] += 1
            h["last_failure"] = time.time()
            h["last_error"] = "RPC request failed"
            if h["consecutive_failures"] >= self.failure_threshold:
                h["status"] = "degraded"
                h["cooldown_until"] = time.time() + self.cooldown_sec
            else:
                h["status"] = "degraded"

    def post(self, method: str, params: Any, timeout: Optional[float] = None) -> Optional[dict]:
        if requests is None or not self.endpoints:
            return None
        timeout = self.timeout if timeout is None else float(timeout)
        ordered = self._ordered_endpoints(time.time())
        for idx, url in enumerate(ordered):
            if idx > 0:
                with self._lock:
                    self.failover_count += 1
            started = time.time()
            h = self._health[url]
            with self._lock:
                h["requests"] += 1
            try:
                r = requests.post(url, timeout=timeout, json={
                    "jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                r.raise_for_status()
                data = r.json()
                if not isinstance(data, dict):
                    raise ValueError("invalid JSON-RPC response")
                # JSON-RPC level errors are provider responses, not transport
                # outages. Do not fail over for a method/parameter error.
                latency_ms = (time.time() - started) * 1000.0
                self._mark_success(url, latency_ms)
                return data
            except Exception as e:  # noqa: BLE001 - provider failures must be contained
                self._mark_failure(url)
                # tylko typ i status: treść wyjątku requests zawiera URL z kluczem
                code = getattr(getattr(e, "response", None), "status_code", "")
                log.warning("%s (%s): %s nieudane po %.1f s: %s %s", h["label"], redact_url(url),
                            method, time.time() - started, type(e).__name__, code)
                continue
        # All providers failed.
        return None

    def health_snapshot(self):
        with self._lock:
            rows = []
            for url in self.endpoints:
                h = dict(self._health[url])
                h["active"] = url == self._active
                rows.append(h)
            active = self._health[self._active]["label"] if self._active else None
            return {
                "active": active,
                "active_label": active or "not configured",
                "failover_count": self.failover_count,
                "providers": rows,
            }

    def test_endpoint(self, url: Optional[str] = None, timeout: float = 5.0):
        target = _normalize(url) if url else (self._active or (self.endpoints[0] if self.endpoints else None))
        if not target:
            return False, "no endpoint configured"
        started = time.time()
        try:
            r = requests.post(target, timeout=timeout, json={
                "jsonrpc": "2.0", "id": 1, "method": "getHealth"})
            r.raise_for_status()
            data = r.json()
            if isinstance(data, dict) and data.get("error"):
                return False, "RPC returned an error"
            latency_ms = (time.time() - started) * 1000.0
            if target in self._health:
                self._mark_success(target, latency_ms)
            return True, f"ok ({latency_ms:.0f} ms)"
        except Exception:  # noqa: BLE001
            if target in self._health:
                self._mark_failure(target)
            return False, "RPC request failed"
