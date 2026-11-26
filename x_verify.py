"""Optional X account checks for token-linked social profiles."""

# Spis treści (główne elementy):
# - _handle
# - token_handle
# - verify_handle
# - verify_token


import os
import re
import time

import requests

X_BEARER_TOKEN = os.getenv("X_BEARER_TOKEN", "").strip()
X_MIN_AGE_DAYS = int(os.getenv("X_MIN_AGE_DAYS", "90"))
X_MIN_FOLLOWERS = int(os.getenv("X_MIN_FOLLOWERS", "100"))
X_MIN_POSTS = int(os.getenv("X_MIN_POSTS", "10"))
X_TIMEOUT = float(os.getenv("X_TIMEOUT", "5"))
_CACHE = {}


def _handle(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    match = re.search(r"(?:twitter\.com|x\.com)/([A-Za-z0-9_]{1,15})", value, re.I)
    candidate = match.group(1) if match else value.lstrip("@")
    return candidate if re.fullmatch(r"[A-Za-z0-9_]{1,15}", candidate) else None


def token_handle(mint):
    """Return a linked Twitter/X handle from GeckoTerminal token metadata."""
    try:
        response = requests.get(
            f"https://api.geckoterminal.com/api/v2/networks/solana/tokens/{mint}/info",
            headers={"Accept": "application/json;version=20230302"},
            timeout=X_TIMEOUT,
        )
        response.raise_for_status()
        attrs = ((response.json() or {}).get("data") or {}).get("attributes") or {}
    except Exception:
        return None
    socials = attrs.get("socials") or {}
    for key in ("twitter_handle", "twitter", "x", "twitter_url", "x_url"):
        handle = _handle(socials.get(key)) or _handle(attrs.get(key))
        if handle:
            return handle
    return None


def verify_handle(handle, now=None):
    """Return a fail-closed account legitimacy verdict using X API v2."""
    handle = _handle(handle)
    if not handle:
        return False, "X: brak poprawnego profilu"
    if not X_BEARER_TOKEN:
        return False, "X: brak X_BEARER_TOKEN"
    now = time.time() if now is None else now
    cached = _CACHE.get(handle.lower())
    if cached and cached[0] > now:
        return cached[1]
    try:
        response = requests.get(
            f"https://api.x.com/2/users/by/username/{handle}",
            params={"user.fields": "created_at,public_metrics,verified,protected"},
            headers={"Authorization": f"Bearer {X_BEARER_TOKEN}"},
            timeout=X_TIMEOUT,
        )
        response.raise_for_status()
        user = (response.json() or {}).get("data") or {}
        metrics = user.get("public_metrics") or {}
        created = user.get("created_at")
        if not user or not created:
            result = (False, "X: konto lub data utworzenia niedostępna")
        else:
            from datetime import datetime, timezone
            created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
            age_days = max(0, (datetime.fromtimestamp(now, timezone.utc) - created_at).days)
            followers = int(metrics.get("followers_count") or 0)
            posts = int(metrics.get("tweet_count") or 0)
            failed = []
            if user.get("protected"):
                failed.append("konto prywatne")
            if age_days < X_MIN_AGE_DAYS:
                failed.append(f"wiek {age_days}d < {X_MIN_AGE_DAYS}d")
            if followers < X_MIN_FOLLOWERS:
                failed.append(f"obserwujący {followers} < {X_MIN_FOLLOWERS}")
            if posts < X_MIN_POSTS:
                failed.append(f"posty {posts} < {X_MIN_POSTS}")
            result = (not failed, "X: " + (", ".join(failed) if failed else
                      f"ok @{handle} ({age_days}d, {followers} obserwujących, {posts} postów)"))
    except Exception as exc:
        result = (False, f"X: API niedostępne ({exc})")
    _CACHE[handle.lower()] = (now + 600, result)
    return result


def verify_token(mint):
    handle = token_handle(mint)
    if not handle:
        return False, "X: brak powiązanego profilu w metadanych tokena"
    return verify_handle(handle)
