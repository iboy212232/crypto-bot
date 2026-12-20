"""Read-only GMGN Solana OpenAPI. No signing or wallet credentials."""

import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEMO = "gmgn_solbscbaseethmonadtron"
HOST = "https://openapi.gmgn.ai/v1/"
_lock = threading.Lock()
_ready = 0.0


class Unavailable(Exception):
    def __init__(self, status, wait=0):
        self.status = status
        self.wait = wait
        super().__init__(f"GMGN status {status}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def valid_key(value):
    return bool(re.fullmatch(r"[a-zA-Z0-9._=-]{1,256}", value))


def available():
    return os.getenv("GMGN_ENABLED", "true").lower() not in ("0", "false", "no", "off")


def _request(route, key=None, **params):
    global _ready
    if not available():
        raise Unavailable("off")
    key = (os.getenv("GMGN_API_KEY", "") if key is None else key).strip() or DEMO
    if not valid_key(key):
        raise Unavailable("invalid-key")
    with _lock:
        now = time.monotonic()
        if now < _ready:
            raise Unavailable("cooldown", math.ceil(_ready - now))
        _ready = now + 1
    query = urllib.parse.urlencode(
        dict(
            chain="sol",
            timestamp=int(time.time()),
            client_id=str(uuid.uuid4()),
            **params,
        )
    )
    request = urllib.request.Request(
        HOST + route + "?" + query,
        headers={"X-APIKEY": key, "User-Agent": "cryptobot/gmgn"},
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(
            request, timeout=6
        ) as response:
            payload = json.load(response)
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("data"), dict)
            or payload.get("code") != 0
        ):
            raise Unavailable("bad-response")
        return payload["data"]
    except urllib.error.HTTPError as error:
        wait = 60 if error.code in (403, 401, 429) else 5
        for name in ("Retry-After", "X-RateLimit-Reset"):
            value = error.headers.get(name, "")
            if value.isdigit():
                wait = max(
                    wait,
                    int(value) - (int(time.time()) if name.endswith("Reset") else 0),
                )
        with _lock:
            _ready = max(_ready, time.monotonic() + wait)
        raise Unavailable(error.code, wait) from None
    except (OSError, ValueError) as error:
        raise Unavailable(
            "network" if isinstance(error, OSError) else "format", 10
        ) from None


def candles(mint, start, stop, key=None):
    """USD minute OHLCV in [start,stop), Unix seconds. The API accepts milliseconds."""
    data = _request(
        "market/token_kline",
        key,
        address=mint,
        resolution="1m",
        limit=1000,
        **{"from": int(start) * 1000, "to": int(stop) * 1000 - 1},
    )
    if not isinstance(data.get("list"), list):
        raise Unavailable("format")
    result = {}
    for bar in data["list"]:
        try:
            t = int(bar["time"])
            if t >= 10**12:
                t //= 1000
            o, h, low, c, v = (
                float(bar[k]) for k in ("open", "high", "low", "close", "volume")
            )
            if (
                start <= t < stop
                and t % 60 == 0
                and 0 < low <= min(o, c) <= max(o, c) <= h
                and math.isfinite(h)
                and v >= 0
                and math.isfinite(v)
            ):
                result[t] = [t, o, h, low, c, v]
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    return [result[t] for t in sorted(result)]


_rank_snapshot = (0.0, {})


def _measurement(value, count=False):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if not math.isfinite(n) or n < 0:
        return None
    if count:
        return int(n) if n.is_integer() and n <= 2**53 else None
    return n if n <= 1 else None


def paper_features(mint):
    """Use only the last successful scan. Never fetch after the decision."""
    stamp, rows = _rank_snapshot
    if not available() or not 0 <= time.monotonic() - stamp < 120:
        return {}
    return rows.get(mint, {}).copy()


def trending(*, paper=False):
    global _rank_snapshot
    try:
        data = _request("market/rank", interval="1h", **({"limit": 100} if paper else {}))
    except Unavailable:
        return []
    rank = data.get("data", data)
    rows = rank.get("rank") if isinstance(rank, dict) else None
    if not isinstance(rows, list):
        return []
    if paper:
        snapshot = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("chain") != "sol":
                continue
            mint = row.get("address")
            if not isinstance(mint, str) or not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", mint):
                continue
            snapshot.setdefault(mint, {
                "smart_money_count": _measurement(row.get("smart_degen_count"), True),
                "kol_count": _measurement(row.get("renowned_count"), True),
                "rug_ratio": _measurement(row.get("rug_ratio")),
                "bundler_rate": _measurement(row.get("bundler_rate")),
            })
        _rank_snapshot = (time.monotonic(), snapshot)
        # Keep the original API default of ten rows for discovery.
        rows = rows[:10]
    return list(
        dict.fromkeys(
            r["address"]
            for r in rows
            if isinstance(r, dict)
            and r.get("chain") == "sol"
            and re.fullmatch(
                r"[1-9A-HJ-NP-Za-km-z]{32,44}", str(r.get("address") or "")
            )
        )
    )[:30]


def token_info(mint):
    if not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", mint):
        return None
    try:
        data = _request("token/info", address=mint)
    except Unavailable:
        return None
    return data if data.get("address") == mint else None
