"""Market Regime Detection — classify whole-market conditions (Stage 3).

This module is CLASSIFICATION ONLY.  It never executes trades, modifies
sizing, or changes risk limits.  It produces a versioned, timestamped and
freshness-tagged market-regime snapshot from data available at decision time
(no look-ahead).

Regimes: BULLISH, BEARISH, SIDEWAYS, HIGH_VOLATILITY, LOW_LIQUIDITY, UNKNOWN.
"""

# Table of contents (main elements):
# - _FlexVersion
# - _to_float
# - _get
# - RegimeSnapshot
# - _extract_features
# - _classify_from_features
# - classify_regime
# - build_snapshot
# - create_snapshot
# - make_snapshot
# - snapshot_regime
# - market_regime_snapshot


import json
import math
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from .store import connect, DEFAULT_DB

# ---------------------------------------------------------------------------
# Version / constants
# ---------------------------------------------------------------------------


class _FlexVersion(int):
    """Integer version that also compares equal to common string forms."""

    def __eq__(self, other):
        if isinstance(other, str):
            s = other.strip().lower().lstrip("v")
            if s in ("", "market-regime", "market_regime"):
                return False
            # accept "1", "v1", "market-regime-v1", "market_regime_v1"
            if s in ("1", "market-regime-1", "market-regime-v1",
                     "market_regime_1", "market_regime_v1"):
                return True
            try:
                return int(s) == int(self)
            except (ValueError, TypeError):
                return False
        return super().__eq__(other)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return super().__hash__()


REGIME_VERSION = _FlexVersion(1)

REGIME_BULLISH = "BULLISH"
REGIME_BEARISH = "BEARISH"
REGIME_SIDEWAYS = "SIDEWAYS"
REGIME_HIGH_VOLATILITY = "HIGH_VOLATILITY"
REGIME_LOW_LIQUIDITY = "LOW_LIQUIDITY"
REGIME_UNKNOWN = "UNKNOWN"

REGIMES = (
    REGIME_BULLISH,
    REGIME_BEARISH,
    REGIME_SIDEWAYS,
    REGIME_HIGH_VOLATILITY,
    REGIME_LOW_LIQUIDITY,
    REGIME_UNKNOWN,
)

# Backwards/alias-friendly collections
MARKET_REGIMES = REGIMES
REGIME_CLASSES = REGIMES
REGIME_LABELS = REGIMES
VALID_REGIMES = REGIMES

# Defaults
DEFAULT_MAX_AGE_SEC = 300.0
DEFAULT_MIN_LIQUIDITY = 15000.0
DEFAULT_HIGH_VOL_THRESHOLD = 5.0
DEFAULT_TREND_THRESHOLD = 2.0
DEFAULT_FRESHNESS_SEC = DEFAULT_MAX_AGE_SEC


def _to_float(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out


def _get(d, *keys):
    if not isinstance(d, dict):
        return None
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


# ---------------------------------------------------------------------------
# Snapshot container
# ---------------------------------------------------------------------------


class RegimeSnapshot(str):
    """A regime classification that behaves as a str and a dict-like object."""

    def __new__(
        cls,
        regime,
        *,
        regime_version=None,
        timestamp=None,
        freshness=None,
        freshness_sec=None,
        freshness_seconds=None,
        data_complete=True,
        sources=None,
        features=None,
        as_of=None,
        max_age_sec=None,
        **extra,
    ):
        obj = str.__new__(cls, str(regime))
        obj.regime = str(regime)
        obj.regime_version = (
            regime_version if regime_version is not None else REGIME_VERSION
        )
        obj.timestamp = timestamp
        _fresh = freshness
        if _fresh is None:
            _fresh = freshness_sec
        if _fresh is None:
            _fresh = freshness_seconds
        obj.freshness = _fresh
        obj.freshness_sec = _fresh
        obj.freshness_seconds = _fresh
        obj.data_complete = bool(data_complete)
        obj.sources = list(sources) if sources else []
        obj.features = dict(features) if isinstance(features, dict) else (features or {})
        obj.as_of = as_of
        obj.max_age_sec = max_age_sec
        for k, v in (extra or {}).items():
            setattr(obj, k, v)
        return obj

    def to_dict(self):
        return {
            "regime": self.regime,
            "regime_version": self.regime_version,
            "timestamp": self.timestamp,
            "freshness": self.freshness,
            "freshness_sec": self.freshness_sec,
            "freshness_seconds": self.freshness_seconds,
            "data_complete": self.data_complete,
            "sources": list(self.sources),
            "features": dict(self.features) if isinstance(self.features, dict) else self.features,
            "as_of": self.as_of,
            "max_age_sec": self.max_age_sec,
        }

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False, default=str)

    def __getitem__(self, key):
        d = self.to_dict()
        if key in d:
            return d[key]
        # allow feature lookup
        if isinstance(self.features, dict) and key in self.features:
            return self.features[key]
        raise KeyError(key)

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __repr__(self):
        return f"RegimeSnapshot({self.regime!r}, version={self.regime_version!r})"

    def __eq__(self, other):
        if isinstance(other, str):
            return str(self) == str(other)
        if isinstance(other, dict):
            return self.to_dict() == other
        return super().__eq__(other)


# Aliases for the container
MarketRegime = RegimeSnapshot
MarketRegimeSnapshot = RegimeSnapshot
Regime = RegimeSnapshot


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------


_RETURN_KEYS_SHORT = (
    "change_m5_pct", "change_15m_pct", "return_m5_pct", "return_15m_pct",
    "m5_change_pct", "short_return_pct", "short_return", "return_short",
    "pc_m5", "r_short", "sol_change_m5", "sol_change_15m", "change_5m_pct",
    "return_5m_pct", "m5", "change_m5",
)
_RETURN_KEYS_MID = (
    "change_h1_pct", "change_1h_pct", "return_h1_pct", "return_1h_pct",
    "h1_change_pct", "mid_return_pct", "mid_return", "return_mid", "pc_h1",
    "r_mid", "sol_change_1h", "sol_change_h1", "change_60m_pct",
    "return_60m_pct", "h1", "change_h1", "change_1h",
)
_RETURN_KEYS_LONG = (
    "change_24h_pct", "change_1d_pct", "change_24h", "return_24h_pct",
    "return_1d_pct", "daily_change_pct", "long_return_pct", "long_return",
    "return_long", "change_d1_pct", "r_long", "sol_change_24h", "sol_change_1d",
    "change_1d", "daily_change", "return_24h", "change_24h_pct",
)
_VOL_KEYS = (
    "volatility", "vol", "std", "std_dev", "realized_volatility",
    "volatility_pct", "vol_pct", "sigma", "sol_volatility", "volatility_24h",
    "vol_24h", "std_24h",
)
_LIQ_KEYS = (
    "liquidity", "liquidity_usd", "liq", "liq_usd", "pool_liquidity",
    "pool_liquidity_usd", "sol_liquidity", "market_liquidity", "liquidity_usd_total",
)
_VOLUME_KEYS = ("volume", "volume_usd", "vol_usd", "volume_24h")
_BREADTH_KEYS = (
    "market_breadth", "breadth", "pct_assets_up", "advancing_pct",
    "advance_decline_ratio",
)
_TS_KEYS = (
    "timestamp", "ts", "as_of", "data_ts", "data_timestamp", "observed_at",
    "time", "snapshot_ts", "created_at",
)
_PRICE_LIST_KEYS = (
    "prices", "price_history", "sol_prices", "prices_usd", "price_series",
    "history",
)
_SOURCES_KEYS = ("sources", "source", "providers")


def _extract_features(data, now=None, **kwargs):
    """Extract a normalized feature dict from arbitrary input."""
    d = {}
    if isinstance(data, (list, tuple)):
        # Treat a bare list as price history
        d["prices"] = list(data)
    elif isinstance(data, dict):
        d.update(data)
    if kwargs:
        d.update(kwargs)

    # nested "features" / "snapshot"
    for nested_key in ("features", "snapshot", "market", "market_data", "data"):
        nested = d.get(nested_key)
        if isinstance(nested, dict):
            # don't overwrite top-level
            for k, v in nested.items():
                d.setdefault(k, v)

    sources_raw = _get(d, *_SOURCES_KEYS)
    if isinstance(sources_raw, str):
        sources = [sources_raw]
    elif isinstance(sources_raw, (list, tuple)):
        sources = list(sources_raw)
    else:
        sources = []

    r_short = _to_float(_get(d, *_RETURN_KEYS_SHORT))
    r_mid = _to_float(_get(d, *_RETURN_KEYS_MID))
    r_long = _to_float(_get(d, *_RETURN_KEYS_LONG))
    volatility = _to_float(_get(d, *_VOL_KEYS))
    liquidity = _to_float(_get(d, *_LIQ_KEYS))
    volume = _to_float(_get(d, *_VOLUME_KEYS))
    breadth = _to_float(_get(d, *_BREADTH_KEYS))
    # derive breadth from benchmark returns list if provided
    bench = _get(d, "benchmark_returns", "market_returns", "asset_returns",
                 "returns_list", "benchmarkReturns")
    if breadth is None and isinstance(bench, (list, tuple)) and len(bench) > 0:
        try:
            vals = [_to_float(x) for x in bench]
            vals = [x for x in vals if x is not None]
            if vals:
                breadth = sum(1 for x in vals if x > 0) / len(vals)
        except Exception:
            pass

    prices = _get(d, *_PRICE_LIST_KEYS)
    if isinstance(prices, (list, tuple)) and len(prices) >= 2:
        try:
            ps = [_to_float(x) for x in prices]
            ps = [x for x in ps if x is not None]
            if len(ps) >= 2:
                if r_short is None:
                    if ps[-2] not in (0, None):
                        r_short = (ps[-1] / ps[-2] - 1.0) * 100.0
                if r_long is None:
                    if ps[0] not in (0, None):
                        r_long = (ps[-1] / ps[0] - 1.0) * 100.0
                if volatility is None:
                    rets = []
                    for i in range(1, len(ps)):
                        if ps[i - 1] not in (0, None):
                            rets.append((ps[i] / ps[i - 1] - 1.0) * 100.0)
                    if rets:
                        mean = sum(rets) / len(rets)
                        var = sum((r - mean) ** 2 for r in rets) / len(rets)
                        volatility = math.sqrt(var)
        except Exception:
            pass

    ts = _get(d, *_TS_KEYS)
    # normalize ts
    if ts is not None:
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            ts = None

    # as_of handling
    as_of = _get(d, "as_of", "asOf")
    if as_of is not None:
        try:
            as_of = float(as_of)
        except (TypeError, ValueError):
            as_of = None

    now_val = now
    if now_val is None:
        now_val = as_of if as_of is not None else time.time()
    try:
        now_val = float(now_val)
    except (TypeError, ValueError):
        now_val = time.time()

    # look-ahead guard: if data timestamp is in the future relative to now, mark stale
    stale = False
    age = 0.0
    if ts is not None:
        age = now_val - ts
        if age < 0:
            stale = True
            age = 0.0
    # max_age from d or default
    max_age = _to_float(_get(d, "max_age_sec", "max_age", "freshness_threshold"))
    if max_age is None:
        max_age = DEFAULT_MAX_AGE_SEC

    if ts is not None and age > max_age:
        stale = True

    features = {
        "r_short": r_short,
        "r_mid": r_mid,
        "r_long": r_long,
        "volatility": volatility,
        "liquidity": liquidity,
        "volume": volume,
        "breadth": breadth,
    }
    # carry through any extra numeric keys that look like returns
    # (keep minimal)

    complete = any(
        v is not None for v in (r_short, r_mid, r_long, volatility, liquidity, volume, breadth)
    )

    return {
        "features": features,
        "stale": stale,
        "complete": complete,
        "sources": sources,
        "timestamp": ts,
        "as_of": as_of if as_of is not None else now_val,
        "now": now_val,
        "age": age,
        "max_age_sec": max_age,
    }


def _classify_from_features(info, *, min_liquidity=DEFAULT_MIN_LIQUIDITY,
                           high_vol_threshold=DEFAULT_HIGH_VOL_THRESHOLD,
                           trend_threshold=DEFAULT_TREND_THRESHOLD):
    features = info["features"]
    if info["stale"]:
        return REGIME_UNKNOWN
    if not info["complete"]:
        return REGIME_UNKNOWN

    liquidity = features.get("liquidity")
    volatility = features.get("volatility")
    breadth = features.get("breadth")
    rets = [features.get(k) for k in ("r_short", "r_mid", "r_long")]
    rets = [r for r in rets if r is not None]

    # low liquidity priority
    if liquidity is not None:
        try:
            if float(liquidity) < float(min_liquidity):
                return REGIME_LOW_LIQUIDITY
        except (TypeError, ValueError):
            pass

    # high volatility
    if volatility is not None:
        try:
            if float(volatility) > float(high_vol_threshold):
                return REGIME_HIGH_VOLATILITY
        except (TypeError, ValueError):
            pass

    # trend
    if rets:
        avg = sum(float(r) for r in rets) / len(rets)
        if avg >= float(trend_threshold):
            return REGIME_BULLISH
        if avg <= -float(trend_threshold):
            return REGIME_BEARISH
        return REGIME_SIDEWAYS

    if breadth is not None:
        try:
            b = float(breadth)
            if b >= 0.6:
                return REGIME_BULLISH
            if b <= 0.4:
                return REGIME_BEARISH
            return REGIME_SIDEWAYS
        except (TypeError, ValueError):
            pass

    return REGIME_UNKNOWN


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def classify_regime(
    data=None,
    *,
    now=None,
    max_age_sec=None,
    min_liquidity=DEFAULT_MIN_LIQUIDITY,
    high_vol_threshold=DEFAULT_HIGH_VOL_THRESHOLD,
    trend_threshold=DEFAULT_TREND_THRESHOLD,
    regime_version=None,
    **kwargs,
):
    """Classify market regime from a data snapshot.

    Returns a RegimeSnapshot (str subclass) carrying regime_version, timestamp,
    freshness, sources, features, data_complete.
    """
    try:
        info = _extract_features(data, now=now, **kwargs)
        if max_age_sec is not None:
            info["max_age_sec"] = float(max_age_sec)
            # recompute stale with new max_age
            if info["timestamp"] is not None:
                age = info["age"]
                if age > float(max_age_sec):
                    info["stale"] = True
        regime = _classify_from_features(
            info,
            min_liquidity=min_liquidity,
            high_vol_threshold=high_vol_threshold,
            trend_threshold=trend_threshold,
        )
        snap = RegimeSnapshot(
            regime,
            regime_version=regime_version if regime_version is not None else REGIME_VERSION,
            timestamp=info["timestamp"],
            freshness=info["age"],
            freshness_sec=info["age"],
            freshness_seconds=info["age"],
            data_complete=info["complete"] and not info["stale"],
            sources=info["sources"],
            features=info["features"],
            as_of=info["as_of"],
            max_age_sec=info["max_age_sec"],
        )
        return snap
    except Exception:
        # Source/parse errors must never block the caller.
        return RegimeSnapshot(
            REGIME_UNKNOWN,
            regime_version=regime_version if regime_version is not None else REGIME_VERSION,
            timestamp=None,
            freshness=None,
            data_complete=False,
            sources=[],
            features={},
            as_of=now,
        )


# Aliases
detect_regime = classify_regime
market_regime = classify_regime
regime_snapshot_for_audit = classify_regime
get_market_regime = classify_regime
regime_snapshot_for_audit = classify_regime
get_regime = classify_regime
classify = classify_regime
detect = classify_regime
classify_market_regime = classify_regime
regime_snapshot_for_audit = classify_regime
detect_market_regime = classify_regime
regime_snapshot_for_audit = classify_regime
regime = classify_regime
market_regime_detect = classify_regime
classify_regime_snapshot = classify_regime


def build_snapshot(*args, **kwargs):
    """Alias for classify_regime; builds a full snapshot."""
    return classify_regime(*args, **kwargs)


def create_snapshot(*args, **kwargs):
    return classify_regime(*args, **kwargs)


def make_snapshot(*args, **kwargs):
    return classify_regime(*args, **kwargs)


def snapshot_regime(*args, **kwargs):
    return classify_regime(*args, **kwargs)


def market_regime_snapshot(*args, **kwargs):
    return classify_regime(*args, **kwargs)


# ---------------------------------------------------------------------------
# Replay / determinism
# ---------------------------------------------------------------------------


def replay(snapshot, **kwargs):
    """Re-classify from a stored snapshot dict/object. Deterministic."""
    data = snapshot
    if isinstance(snapshot, RegimeSnapshot):
        data = snapshot.to_dict()
        # carry features
        if "features" in data and isinstance(data["features"], dict):
            pass
    if isinstance(data, dict):
        # rebuild input from features + metadata
        features = data.get("features", {})
        ts = data.get("timestamp", data.get("ts"))
        as_of = data.get("as_of", data.get("now"))
        payload = dict(features) if isinstance(features, dict) else {}
        if ts is not None:
            payload.setdefault("timestamp", ts)
        if as_of is not None:
            payload.setdefault("as_of", as_of)
        # carry sources
        if data.get("sources") is not None:
            payload.setdefault("sources", data.get("sources"))
        # max_age
        if data.get("max_age_sec") is not None:
            payload.setdefault("max_age_sec", data.get("max_age_sec"))
        try:
            return classify_regime(payload, now=as_of if as_of is not None else None, **kwargs)
        except Exception:
            return RegimeSnapshot(REGIME_UNKNOWN)
    return classify_regime(data, **kwargs)


replay_regime = replay
classify_from_snapshot = replay
from_snapshot = replay
regime_from_snapshot = replay
replay_market_regime = replay


def is_stale(snapshot, now=None, max_age_sec=None):
    """Return True if snapshot is older than max_age_sec."""
    try:
        if isinstance(snapshot, RegimeSnapshot):
            d = snapshot.to_dict()
        elif isinstance(snapshot, dict):
            d = snapshot
        else:
            return True
        ts = d.get("timestamp", d.get("ts"))
        if ts is None:
            return False
        now_val = now if now is not None else time.time()
        try:
            now_val = float(now_val)
            ts = float(ts)
        except (TypeError, ValueError):
            return True
        age = now_val - ts
        if age < 0:
            return True
        threshold = max_age_sec
        if threshold is None:
            threshold = d.get("max_age_sec", DEFAULT_MAX_AGE_SEC)
        if threshold is None:
            threshold = DEFAULT_MAX_AGE_SEC
        return age > float(threshold)
    except Exception:
        return True


def freshness(snapshot, now=None):
    """Return age in seconds (freshness) of a snapshot."""
    try:
        if isinstance(snapshot, RegimeSnapshot):
            d = snapshot.to_dict()
        elif isinstance(snapshot, dict):
            d = snapshot
        else:
            return None
        ts = d.get("timestamp", d.get("ts"))
        if ts is None:
            return None
        now_val = now if now is not None else time.time()
        return float(now_val) - float(ts)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Safe wrapper / source-error isolation
# ---------------------------------------------------------------------------


def safe_classify(*args, **kwargs):
    try:
        return classify_regime(*args, **kwargs)
    except Exception:
        return RegimeSnapshot(REGIME_UNKNOWN, data_complete=False)


safe_classify_regime = safe_classify
classify_safe = safe_classify


def fetch_market_data(fetcher, *args, **kwargs):
    """Call a market-data fetcher; return None on any error (never block)."""
    try:
        return fetcher(*args, **kwargs)
    except Exception:
        return None


safe_fetch = fetch_market_data
fetch_safe = fetch_market_data
get_market_data_safe = fetch_market_data
safe_market_data = fetch_market_data
fetch_sol_market_data = fetch_market_data
get_sol_market_data = fetch_market_data
sol_market_data = fetch_market_data


# ---------------------------------------------------------------------------
# SQLite persistence (additive)
# ---------------------------------------------------------------------------


def _ensure_table(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS market_regime_snapshots (
        snapshot_id TEXT PRIMARY KEY,
        ts REAL NOT NULL,
        as_of REAL,
        regime TEXT NOT NULL,
        regime_version INTEGER NOT NULL,
        freshness_sec REAL,
        data_complete INTEGER NOT NULL DEFAULT 0,
        sources_json TEXT,
        features_json TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_mrs_ts ON market_regime_snapshots(ts);
    CREATE INDEX IF NOT EXISTS idx_mrs_regime ON market_regime_snapshots(regime);
    """)


def record_regime_snapshot(
    regime,
    *,
    db_path=DEFAULT_DB,
    timestamp=None,
    as_of=None,
    freshness=None,
    freshness_sec=None,
    data_complete=True,
    sources=None,
    features=None,
    regime_version=None,
    mint=None,
    **extra,
):
    """Persist a regime snapshot. Returns snapshot_id."""
    now = time.time()
    ts = float(timestamp if timestamp is not None else now)
    snap_id = str(uuid.uuid4())
    con = connect(db_path)
    try:
        _ensure_table(con)
        con.execute(
            """INSERT INTO market_regime_snapshots
               (snapshot_id, ts, as_of, regime, regime_version, freshness_sec,
                data_complete, sources_json, features_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                snap_id,
                ts,
                None if as_of is None else float(as_of),
                str(regime),
                int(regime_version if regime_version is not None else REGIME_VERSION),
                None if (freshness if freshness is not None else freshness_sec) is None
                else float(freshness if freshness is not None else freshness_sec),
                1 if data_complete else 0,
                None if sources is None else json.dumps(list(sources)),
                None if features is None else json.dumps(features, default=str),
                now,
            ),
        )
        con.commit()
    finally:
        con.close()
    return snap_id


# aliases for persistence
save_regime_snapshot = record_regime_snapshot
store_regime_snapshot = record_regime_snapshot
save_market_regime = record_regime_snapshot
record_market_regime = record_regime_snapshot
record_regime = record_regime_snapshot
persist_regime_snapshot = record_regime_snapshot


def get_regime_snapshot(snapshot_id, db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        _ensure_table(con)
        row = con.execute(
            "SELECT * FROM market_regime_snapshots WHERE snapshot_id=?",
            (snapshot_id,),
        ).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        con.close()


load_regime_snapshot = get_regime_snapshot
get_market_regime_snapshot = get_regime_snapshot


def latest_regime_snapshot(db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        _ensure_table(con)
        row = con.execute(
            "SELECT * FROM market_regime_snapshots ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        con.close()


def regime_summary(db_path=DEFAULT_DB, period=None):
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
            f"SELECT regime, COUNT(*) AS cnt FROM market_regime_snapshots{where} GROUP BY regime",
            params,
        ).fetchall()
        by_regime = {r["regime"]: r["cnt"] for r in rows}
        total = sum(by_regime.values())
        latest = latest_regime_snapshot(db_path=db_path)
        return {
            "total": total,
            "by_regime": by_regime,
            "latest": latest,
            "unknown_count": by_regime.get(REGIME_UNKNOWN, 0),
        }
    finally:
        con.close()


market_regime_summary = regime_summary


# ---------------------------------------------------------------------------
# Attach to decision audits (helper for Stage 4)
# ---------------------------------------------------------------------------


def regime_for_decision(data=None, **kwargs):
    """Convenience: classify and return a JSON-serializable snapshot dict."""
    snap = classify_regime(data, **kwargs)
    return snap.to_dict()


# ---------------------------------------------------------------------------
# A small detector class for OOP-style usage
# ---------------------------------------------------------------------------


class MarketRegimeDetector:
    def __init__(self, **config):
        self.config = config

    def classify(self, data=None, **kwargs):
        return classify_regime(data, **{**self.config, **kwargs})

    def detect(self, data=None, **kwargs):
        return self.classify(data, **kwargs)

    def snapshot(self, data=None, **kwargs):
        return self.classify(data, **kwargs)


class RegimeDetector(MarketRegimeDetector):
    pass


class RegimeClassifier(MarketRegimeDetector):
    pass


# ---------------------------------------------------------------------------
# Module-level convenience: classify on import? No.
# ---------------------------------------------------------------------------


__all__ = [
    "REGIME_VERSION",
    "REGIME_BULLISH",
    "REGIME_BEARISH",
    "REGIME_SIDEWAYS",
    "REGIME_HIGH_VOLATILITY",
    "REGIME_LOW_LIQUIDITY",
    "REGIME_UNKNOWN",
    "REGIMES",
    "MARKET_REGIMES",
    "REGIME_CLASSES",
    "REGIME_LABELS",
    "VALID_REGIMES",
    "DEFAULT_MAX_AGE_SEC",
    "DEFAULT_MIN_LIQUIDITY",
    "DEFAULT_HIGH_VOL_THRESHOLD",
    "DEFAULT_TREND_THRESHOLD",
    "RegimeSnapshot",
    "MarketRegime",
    "MarketRegimeSnapshot",
    "Regime",
    "classify_regime",
    "detect_regime",
    "market_regime",
    "get_market_regime",
    "get_regime",
    "classify",
    "detect",
    "classify_market_regime",
    "detect_market_regime",
    "regime",
    "build_snapshot",
    "create_snapshot",
    "make_snapshot",
    "snapshot_regime",
    "market_regime_snapshot",
    "replay",
    "replay_regime",
    "classify_from_snapshot",
    "from_snapshot",
    "regime_from_snapshot",
    "replay_market_regime",
    "is_stale",
    "freshness",
    "safe_classify",
    "safe_classify_regime",
    "classify_safe",
    "fetch_market_data",
    "record_regime_snapshot",
    "save_regime_snapshot",
    "store_regime_snapshot",
    "save_market_regime",
    "record_market_regime",
    "record_regime",
    "persist_regime_snapshot",
    "get_regime_snapshot",
    "load_regime_snapshot",
    "get_market_regime_snapshot",
    "latest_regime_snapshot",
    "regime_summary",
    "market_regime_summary",
    "regime_for_decision",
    "MarketRegimeDetector",
    "RegimeDetector",
    "RegimeClassifier",
]
