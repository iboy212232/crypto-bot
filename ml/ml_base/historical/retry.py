"""Retry helpers with exponential backoff + jitter, respecting Retry-After."""

import random
import time


def retry_after_seconds(resp, attempt):
    # resp may be a dict-like or object; best-effort
    headers = getattr(resp, "headers", None)
    if headers is None and isinstance(resp, dict):
        headers = resp.get("headers")
    after = None
    if headers is not None:
        try:
            after = headers.get("Retry-After") or headers.get("retry-after")
        except Exception:
            after = None
    if after:
        try:
            val = float(after)
            if val > 0:
                return max(1.0, min(30.0, val))
        except (TypeError, ValueError):
            pass
    return min(30.0, max(1.0, 0.5 * (2 ** attempt) + random.random() * 0.5))


def is_transient(status_code, exc=None):
    if exc is not None and not isinstance(exc, (ValueError, TypeError)):
        # network-ish errors treated as transient
        return True
    if status_code is None:
        return False
    if status_code == 408 or status_code == 429:
        return True
    if 500 <= status_code < 600:
        return True
    return False


def retry_call(func, max_attempts=3, sleep_fn=time.sleep, **kwargs):
    """Call func(); retry on transient errors.

    func returns (ok, status_code, result, exc), optionally with a 5th item: response
    headers, so a 429's Retry-After is honoured.
    """
    last = None
    for attempt in range(max_attempts):
        res = func()
        ok, status, result, exc = res[:4]
        headers = res[4] if len(res) > 4 else None
        if ok:
            return ok, status, result, exc
        if not is_transient(status, exc):
            return ok, status, result, exc
        if attempt + 1 < max_attempts:
            wait = retry_after_seconds({"headers": headers or {}}, attempt) if status == 429 else min(30.0, 0.5 * (2 ** attempt))
            sleep_fn(wait)
        last = (ok, status, result, exc)
    return last if last is not None else (False, None, None, None)
