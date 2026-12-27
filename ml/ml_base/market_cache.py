"""A shared TTL cache with merging of parallel queries and counters (stage E2).

Goal: several modules asking about the same pool/mint in a short time make one
HTTP request instead of several. The module knows no API, so it can be
test offline (the clock is injected).
"""
import threading
import time
from typing import Any, Callable, Optional


class TTLCache:
    def __init__(self, now: Callable[[], float] = time.time, max_items: int = 2000) -> None:
        self._now = now
        self._max = int(max_items)
        self._data: dict = {}          # key -> (expires_at, value)
        self._inflight: dict = {}      # key -> threading.Event
        self._lock = threading.Lock()
        self.stats = {"hit": 0, "miss": 0, "coalesced": 0, "error": 0}

    def get_or_fetch(self, key: Any, ttl_sec: float, fetch: Callable[[], Any],
                     cache_none: bool = False) -> Any:
        """Return the value from the cache or call fetch() (one at a time per key).

        None (a source error) is not cached'ed, unless the cache_none=True.
        """
        while True:
            with self._lock:
                entry = self._data.get(key)
                now = float(self._now())
                if entry and entry[0] > now:
                    self.stats["hit"] += 1
                    return entry[1]
                waiter = self._inflight.get(key)
                if waiter is None:
                    waiter = threading.Event()
                    self._inflight[key] = waiter
                    owner = True
                else:
                    owner = False
            if not owner:
                self.stats["coalesced"] += 1
                waiter.wait(30)
                with self._lock:
                    entry = self._data.get(key)
                    if entry and entry[0] > float(self._now()):
                        return entry[1]
                return None   # the owner failed; we do not repeat the query in a loop
            self.stats["miss"] += 1
            value: Optional[Any] = None
            try:
                value = fetch()
            except Exception:
                self.stats["error"] += 1
                value = None
            finally:
                with self._lock:
                    if value is not None or cache_none:
                        if len(self._data) >= self._max:
                            self._evict(float(self._now()))
                        self._data[key] = (float(self._now()) + float(ttl_sec), value)
                    self._inflight.pop(key, None)
                waiter.set()
            return value

    def _evict(self, now: float) -> None:
        for k in [k for k, (exp, _v) in self._data.items() if exp <= now]:
            self._data.pop(k, None)
        while len(self._data) >= self._max:
            self._data.pop(next(iter(self._data)), None)


class SourceBackoff:
    """Source pause after a 429/error: while it lasts, callers skip this source."""

    def __init__(self, now: Callable[[], float] = time.time) -> None:
        self._now = now
        self._until: dict = {}
        self.stats: dict = {}

    def blocked(self, source: str) -> bool:
        return float(self._now()) < self._until.get(source, 0.0)

    def penalize(self, source: str, seconds: float) -> None:
        self._until[source] = max(self._until.get(source, 0.0), float(self._now()) + float(seconds))
        self.stats[source] = self.stats.get(source, 0) + 1
