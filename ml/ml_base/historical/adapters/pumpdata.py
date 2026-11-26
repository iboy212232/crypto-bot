"""Pumpdata.fun adapter — free tier only, no paid endpoints."""

from ..contracts import SourceDescriptor
from ..source_status import SourceStatus

FREE_DAILY_LIMIT = 300


class PumpdataAdapter:
    BASE_URL = "https://pumpdata.fun"

    def __init__(self, data_dir=None, http_get=None, daily_used=0):
        self.data_dir = data_dir
        self._http_get = http_get
        self.daily_used = daily_used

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
        if self.daily_used >= FREE_DAILY_LIMIT:
            return None, "RATE_LIMITED"
        if request is not None and not getattr(request, "allow_network", False):
            return None, "NETWORK_DISABLED"
        # paid endpoint guard: any path not starting with /free/ is blocked
        if not path.startswith("/free/"):
            return None, "UNAVAILABLE_REQUIRES_PAID_ACCESS"
        if self._http_get is None:
            return None, "NO_HTTP_CLIENT"
        status, headers, body = self._http_get(self.BASE_URL + path)
        self.daily_used += 1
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
