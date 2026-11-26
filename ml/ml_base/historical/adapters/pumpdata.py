"""Pumpdata.fun adapter — free tier only, no paid endpoints."""

from ..contracts import SourceDescriptor
from ..source_status import SourceStatus

FREE_DAILY_LIMIT = 300


class PumpdataAdapter:
    BASE_URL = "https://pumpdata.fun"

    def __init__(self, data_dir=None, http_get=None, daily_used=0, limit_path=None, limit_lock_path=None):
        self.data_dir = data_dir
        self._http_get = http_get
        self._limit_path = limit_path or (str(data_dir) + "/pumpdata_limit.json" if data_dir else None)
        self._limit_lock = limit_lock_path or (str(data_dir) + "/pumpdata_limit.lock" if data_dir else None)
        self.daily_used = self._load_daily_used() if self._limit_path else int(daily_used or 0)

    def _today(self):
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).date().isoformat()

    def _load_daily_used(self):
        import json, os
        if not self._limit_path or not os.path.exists(self._limit_path):
            return 0
        try:
            data = json.loads(open(self._limit_path, encoding="utf-8").read())
        except Exception:
            return 0
        if data.get("date") != self._today():
            return 0
        try:
            return int(data.get("used", 0))
        except (TypeError, ValueError):
            return 0

    def _save_daily_used(self):
        import json, os
        if not self._limit_path:
            return
        os.makedirs(os.path.dirname(self._limit_path) or ".", exist_ok=True)
        lock = None
        try:
            if self._limit_lock:
                lock = open(self._limit_lock, "w")
                try:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX)
                except Exception:
                    try:
                        import msvcrt
                        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                    except Exception:
                        pass
        except Exception:
            lock = None
        try:
            tmp = self._limit_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"date": self._today(), "used": int(self.daily_used)}, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self._limit_path)
        finally:
            if lock is not None:
                try:
                    lock.close()
                except Exception:
                    pass

    def _consume_one(self):
        if self._limit_path:
            self.daily_used = self._load_daily_used()
        if self.daily_used >= FREE_DAILY_LIMIT:
            return False
        self.daily_used += 1
        self._save_daily_used()
        return True

    def describe(self):
        return SourceDescriptor(
            source_id="pumpdata_fun",
            source_name="Pumpdata.fun",
            source_type="api",
            dataset_types=["pumpfun_trades", "mints", "deployers", "wallets"],
            access_tier="free (limited) / paid",
            license="unknown",
            attribution_required=None,
            documentation_url="https://pumpdata.fun/pump-fun-api",
            adapter_version="0.1.0",
            notes="Pump.fun only; post-migration Raydium and other launchpads not covered. Free tier 300 lookups/day.",
        )

    def check_access(self):
        # Without network verification, report unknown/unconfigured.
        return SourceStatus(True, "ok", "adapter configured (free tier)", http_status=None)

    def plan(self, request):
        if self._limit_path:
            self.daily_used = self._load_daily_used()
        if self.daily_used + request.max_requests > FREE_DAILY_LIMIT:
            return {"status": "RATE_LIMITED", "partitions": [], "reason": "daily free limit exceeded"}
        return {
            "source_id": "pumpdata_fun",
            "dataset_type": request.dataset_type,
            "partitions": [],
            "max_requests": min(request.max_requests, FREE_DAILY_LIMIT - self.daily_used),
            "status": "PLANNED",
        }

    def fetch_lookup(self, path, request):
        # path: relative path like /free/launch/{mint}
        if request is not None and not getattr(request, "allow_network", False):
            return None, "NETWORK_DISABLED"
        # paid endpoint guard: any path not starting with /free/ is blocked
        if not path.startswith("/free/"):
            return None, "UNAVAILABLE_REQUIRES_PAID_ACCESS"
        if self._http_get is None:
            return None, "NO_HTTP_CLIENT"
        if not self._consume_one():
            return None, "RATE_LIMITED"
        status, headers, body = self._http_get(self.BASE_URL + path)
        if status == 402:
            return None, "UNAVAILABLE_REQUIRES_PAID_ACCESS"
        if status == 401 or status == 403:
            return None, "UNAUTHORIZED"
        if status == 429:
            return None, "RATE_LIMITED"
        if status != 200:
            return None, "HTTP_{}".format(status)
        try:
            import json
            return json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body), "OK"
        except Exception:
            return None, "PARSE_ERROR"
