"""Feature engineering calculators (Etap 4: Feature Engineering + Label Generation).

Provides deterministic, idempotent feature snapshot calculation based on
canonical events from Etaps 1-3. All features respect point-in-time correctness:
only data available <= snapshot_time is used.
"""

from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timezone, timedelta
import hashlib, json

from .normalization import (
    CanonicalEvent,
    STATUS_NORMALIZED,
    STATUS_PARTIAL,
    STATUS_REJECTED,
    STATUS_UNSUPPORTED_FORMAT,
    normalize_batch,
    quality_report,
)
from .feature_registry import (
    FEATURE_REGISTRY,
    FeatureDef,
    list_features,
    get_feature,
)
from .label_registry import (
    LABEL_REGISTRY,
    LabelDef,
    list_labels,
    get_label,
)
from .time_utils import parse_utc, window_to_minutes


# ---------------------------------------------------------------------------
# Quality status for features
# ---------------------------------------------------------------------------

STATUS_VALID = "VALID"
STATUS_PARTIAL_FEATURE = "PARTIAL"
STATUS_INSUFFICIENT = "INSUFFICIENT_DATA"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_INVALID = "INVALID"

_STATUS_PRIORITY = {
    STATUS_VALID: 0,
    STATUS_PARTIAL_FEATURE: 1,
    STATUS_INSUFFICIENT: 2,
    STATUS_UNKNOWN: 3,
    STATUS_INVALID: 4,
}


# ---------------------------------------------------------------------------
# Helper: check if a CanonicalEvent has the required fields populated
# ---------------------------------------------------------------------------

def _has_field(ev: Optional[CanonicalEvent], field_name: str) -> bool:
    if ev is None:
        return False
    val = getattr(ev, field_name, None)
    return val is not None


def _has_mint_ev(mint: Optional[str]) -> bool:
    return mint is not None and isinstance(mint, str) and 32 <= len(mint) <= 44


def _usable_events(events, snapshot_dt: datetime) -> List[Tuple[CanonicalEvent, datetime]]:
    """Return events with reliable time <= snapshot and observed_at <= snapshot."""
    out = []
    for ev in (events or []):
        et = parse_utc(getattr(ev, "event_time", None))
        if et is None:
            continue
        if et > snapshot_dt:
            continue
        oa = parse_utc(getattr(ev, "observed_at", None))
        if oa is not None and oa > snapshot_dt:
            continue
        out.append((ev, et))
    return out


def _in_window(ev_et: datetime, snapshot_dt: datetime, window) -> bool:
    mins = window_to_minutes(window)
    if mins is None:
        return True
    start = snapshot_dt - timedelta(minutes=mins)
    return start <= ev_et <= snapshot_dt


def _consistent_pool(events_subset) -> bool:
    pools = {getattr(ev, "pool_address", None) for ev, _ in events_subset}
    return len(pools) <= 1


# ---------------------------------------------------------------------------
# Core feature calculators
# ---------------------------------------------------------------------------


def _compute_token_age(events, snapshot_time_iso: str, snapshot_time=None) -> Tuple[Optional[int], str]:
    """Compute token age in seconds."""
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INVALID
    usable = _usable_events(events, snapshot_dt)
    if not usable:
        return None, STATUS_INSUFFICIENT
    # Prefer confirmed TOKEN_MINT events; fallback to earliest event.
    mint_events = [x for x in usable if getattr(x[0], "event_type", None) == "TOKEN_MINT"]
    candidates = mint_events if mint_events else usable
    creation_et = min(et for _, et in candidates)
    age = int((snapshot_dt - creation_et).total_seconds())
    if age < 0:
        return None, STATUS_INVALID
    return age, STATUS_VALID


def _compute_time_since_first_observed(events, snapshot_time_iso: str, snapshot_time=None) -> Tuple[Optional[int], str]:
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INVALID
    usable = _usable_events(events, snapshot_dt)
    if not usable:
        return None, STATUS_INSUFFICIENT
    obs_times = [parse_utc(getattr(ev, "observed_at", None)) for ev, _ in usable]
    obs_times = [t for t in obs_times if t is not None]
    if obs_times:
        first = min(obs_times)
    else:
        first = min(et for _, et in usable)
    age = int((snapshot_dt - first).total_seconds())
    if age < 0:
        return None, STATUS_INVALID
    return age, STATUS_VALID


def _compute_event_counts(
    events, window_minutes, mint: str, snapshot_time=None, snapshot_time_iso=None
) -> Tuple[int, str]:
    """Count events within [T-window, T]."""
    window = window_minutes
    mins = window_to_minutes(window) if not isinstance(window, int) else window
    # if window_minutes is int already, use as minutes
    if isinstance(window_minutes, str):
        mins = window_to_minutes(window_minutes)
    if mins is None and isinstance(window_minutes, int):
        mins = window_minutes
    if mins is None:
        return 0, STATUS_INSUFFICIENT

    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        # no point-in-time context: count all (legacy) but mark partial? We'll count all
        snapshot_dt = None

    if events is None:
        return 0, STATUS_INSUFFICIENT

    count = 0
    for ev in (events or []):
        if mint is not None and getattr(ev, "mint", None) != mint:
            continue
        et = parse_utc(getattr(ev, "event_time", None))
        if et is None:
            continue
        if snapshot_dt is not None:
            if et > snapshot_dt:
                continue
            oa = parse_utc(getattr(ev, "observed_at", None))
            if oa is not None and oa > snapshot_dt:
                continue
            start = snapshot_dt - timedelta(minutes=mins)
            if et < start:
                continue
        count += 1

    if count == 0:
        return 0, STATUS_INSUFFICIENT
    return count, STATUS_VALID


def _compute_buy_count(events, window, mint, snapshot_time=None, snapshot_time_iso=None) -> Tuple[int, str]:
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    mins = window_to_minutes(window) if isinstance(window, str) else (window if isinstance(window, int) else window_to_minutes(str(window)))
    if mins is None:
        mins = 1
    count = 0
    for ev in (events or []):
        if getattr(ev, "mint", None) != mint:
            continue
        if getattr(ev, "event_type", None) != "SWAP":
            continue
        if str(getattr(ev, "side", None)).upper() != "BUY":
            continue
        et = parse_utc(getattr(ev, "event_time", None))
        if et is None:
            continue
        if snapshot_dt is not None and et > snapshot_dt:
            continue
        oa = parse_utc(getattr(ev, "observed_at", None))
        if oa is not None and snapshot_dt is not None and oa > snapshot_dt:
            continue
        if snapshot_dt is not None:
            start = snapshot_dt - timedelta(minutes=mins)
            if et < start:
                continue
        count += 1
    if count == 0:
        return 0, STATUS_INSUFFICIENT
    return count, STATUS_VALID


def _compute_sell_count(events, window, mint, snapshot_time=None, snapshot_time_iso=None) -> Tuple[int, str]:
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    mins = window_to_minutes(window) if isinstance(window, str) else (window if isinstance(window, int) else 1)
    if mins is None:
        mins = 1
    count = 0
    for ev in (events or []):
        if getattr(ev, "mint", None) != mint:
            continue
        if getattr(ev, "event_type", None) != "SWAP":
            continue
        if str(getattr(ev, "side", None)).upper() != "SELL":
            continue
        et = parse_utc(getattr(ev, "event_time", None))
        if et is None:
            continue
        if snapshot_dt is not None and et > snapshot_dt:
            continue
        oa = parse_utc(getattr(ev, "observed_at", None))
        if oa is not None and snapshot_dt is not None and oa > snapshot_dt:
            continue
        if snapshot_dt is not None:
            start = snapshot_dt - timedelta(minutes=mins)
            if et < start:
                continue
        count += 1
    if count == 0:
        return 0, STATUS_INSUFFICIENT
    return count, STATUS_VALID


def _compute_price_change(events, window, mint, snapshot_time=None, snapshot_time_iso=None) -> Tuple[Optional[float], str]:
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INSUFFICIENT
    mins = window_to_minutes(window) if isinstance(window, str) else (window if isinstance(window, int) else window_to_minutes(str(window)))
    if mins is None:
        return None, STATUS_INSUFFICIENT
    usable = _usable_events(events, snapshot_dt)
    windowed = []
    for ev, et in usable:
        if getattr(ev, "mint", None) != mint:
            continue
        if getattr(ev, "usd_price", None) is None:
            continue
        if not _in_window(et, snapshot_dt, mins):
            continue
        windowed.append((ev, et))
    if not windowed:
        return None, STATUS_INSUFFICIENT
    # pool consistency
    if not _consistent_pool(windowed):
        return None, STATUS_UNKNOWN
    windowed.sort(key=lambda x: x[1])
    prices = [float(ev.usd_price) for ev, _ in windowed]
    if len(prices) < 2:
        return None, STATUS_INSUFFICIENT
    base = prices[0]
    last = prices[-1]
    if base == 0:
        return None, STATUS_INVALID
    change = (last - base) / base * 100.0
    return round(change, 6), STATUS_VALID


def _compute_max_price(events, window, mint, snapshot_time=None, snapshot_time_iso=None) -> Tuple[Optional[float], str]:
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INSUFFICIENT
    mins = window_to_minutes(window) if isinstance(window, str) else (window if isinstance(window, int) else window_to_minutes(str(window)))
    if mins is None:
        return None, STATUS_INSUFFICIENT
    usable = _usable_events(events, snapshot_dt)
    windowed = []
    for ev, et in usable:
        if getattr(ev, "mint", None) != mint:
            continue
        if getattr(ev, "usd_price", None) is None:
            continue
        if not _in_window(et, snapshot_dt, mins):
            continue
        windowed.append((ev, et))
    if not windowed:
        return None, STATUS_INSUFFICIENT
    if not _consistent_pool(windowed):
        return None, STATUS_UNKNOWN
    prices = [float(ev.usd_price) for ev, _ in windowed]
    return max(prices), STATUS_VALID


def _compute_completeness(events, window_minutes, mint, snapshot_time=None, snapshot_time_iso=None) -> Tuple[float, str]:
    window = window_minutes
    mins = window_to_minutes(window) if isinstance(window, str) else (window if isinstance(window, int) else window_to_minutes(str(window)))
    if mins is None:
        mins = 60
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return 0.0, STATUS_INSUFFICIENT
    usable = _usable_events(events, snapshot_dt)
    windowed = []
    for ev, et in usable:
        if getattr(ev, "mint", None) != mint:
            continue
        if not _in_window(et, snapshot_dt, mins):
            continue
        windowed.append((ev, et))
    if not windowed:
        return 0.0, STATUS_INSUFFICIENT
    observed_minutes = set()
    start = snapshot_dt - timedelta(minutes=mins)
    for _, et in windowed:
        bucket = int((et - start).total_seconds() // 60)
        if 0 <= bucket < mins:
            observed_minutes.add(bucket)
    pct = len(observed_minutes) / float(mins) * 100.0
    if pct > 100.0:
        pct = 100.0
    return round(pct, 2), STATUS_VALID


def _compute_missing_intervals(events, window_minutes, mint, snapshot_time=None, snapshot_time_iso=None) -> Tuple[Optional[int], str]:
    window = window_minutes
    mins = window_to_minutes(window) if isinstance(window, str) else (window if isinstance(window, int) else window_to_minutes(str(window)))
    if mins is None:
        mins = 60
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INSUFFICIENT
    usable = _usable_events(events, snapshot_dt)
    windowed = []
    for ev, et in usable:
        if getattr(ev, "mint", None) != mint:
            continue
        if not _in_window(et, snapshot_dt, mins):
            continue
        windowed.append((ev, et))
    if not windowed:
        return None, STATUS_INSUFFICIENT
    observed_minutes = set()
    start = snapshot_dt - timedelta(minutes=mins)
    for _, et in windowed:
        bucket = int((et - start).total_seconds() // 60)
        if 0 <= bucket < mins:
            observed_minutes.add(bucket)
    missing = mins - len(observed_minutes)
    if missing < 0:
        missing = 0
    return missing, STATUS_VALID


def _compute_active_pools_count(events, mint, snapshot_time=None, snapshot_time_iso=None) -> Tuple[Optional[int], str]:
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INSUFFICIENT
    usable = _usable_events(events, snapshot_dt)
    pools = set()
    for ev, _ in usable:
        if getattr(ev, "mint", None) != mint:
            continue
        pa = getattr(ev, "pool_address", None)
        if pa is not None:
            pools.add(pa)
    if not pools:
        return None, STATUS_INSUFFICIENT
    return len(pools), STATUS_VALID


# ---------------------------------------------------------------------------
# Window string helpers exposed
# ---------------------------------------------------------------------------


def parse_window(window):
    return window_to_minutes(window)


# ---------------------------------------------------------------------------
# Main feature computation function
# ---------------------------------------------------------------------------


def compute_feature_snapshot(
    mint: str,
    events: List[CanonicalEvent],
    snapshot_time: str,  # ISO UTC string
    feature_names: Optional[List[str]] = None,
    feature_set_version: str = "1.0.0",
    normalizer_version: str = "1.0.0",
) -> Dict[str, Any]:

    snapshot_dt = parse_utc(snapshot_time)
    if snapshot_dt is None:
        raise ValueError(f"Invalid snapshot_time: {snapshot_time}")

    # Validate feature_names
    if feature_names is not None:
        valid_names = [f for f in feature_names if f in FEATURE_REGISTRY]
        invalid_names = set(feature_names) - set(valid_names)
        if invalid_names:
            raise ValueError(f"Unknown feature names: {sorted(invalid_names)}")

    if feature_names is None:
        selected = list(FEATURE_REGISTRY.keys())
    else:
        selected = list(feature_names)

    # Point-in-time filter
    usable = _usable_events(events, snapshot_dt)

    features: Dict[str, Any] = {}
    missing_reasons: List[str] = []

    overall_quality = STATUS_VALID

    def _set_feature(name, value, quality, reason=None):
        nonlocal overall_quality
        entry = {"value": value, "quality": quality}
        features[name] = entry
        if quality != STATUS_VALID:
            if reason:
                missing_reasons.append(f"{name}: {reason}")
            else:
                missing_reasons.append(f"{name}: {quality}")
        # update overall priority
        if _STATUS_PRIORITY.get(quality, 0) > _STATUS_PRIORITY.get(overall_quality, 0):
            overall_quality = quality

    for feat_name in selected:
        feat_def = FEATURE_REGISTRY.get(feat_name)
        if feat_def is None:
            continue

        try:
            if feat_name == "token_age":
                val, q = _compute_token_age(events, snapshot_time, snapshot_time=snapshot_dt)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "token age unavailable")

            elif feat_name == "time_since_first_observed":
                val, q = _compute_time_since_first_observed(events, snapshot_time, snapshot_time=snapshot_dt)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "first observed time unavailable")

            elif feat_name.startswith("event_count_"):
                win_str = feat_name.replace("event_count_", "")
                val, q = _compute_event_counts(events, win_str, mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no events in window")

            elif feat_name == "buy_count_1m":
                val, q = _compute_buy_count(events, "1m", mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no buy swaps in window")

            elif feat_name == "sell_count_1m":
                val, q = _compute_sell_count(events, "1m", mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no sell swaps in window")

            elif feat_name.startswith("price_change_"):
                suffix = feat_name.replace("price_change_", "")
                # map suffix to window string
                win = suffix  # e.g. 1h
                val, q = _compute_price_change(events, win, mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time)
                reason = "usd_price not available on events" if q == STATUS_INSUFFICIENT else ("market/quote conflict" if q == STATUS_UNKNOWN else "price change unavailable")
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else reason)

            elif feat_name.startswith("max_price_"):
                suffix = feat_name.replace("max_price_", "")
                win = suffix
                val, q = _compute_max_price(events, win, mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time)
                reason = "usd_price not available on events" if q == STATUS_INSUFFICIENT else ("market/quote conflict" if q == STATUS_UNKNOWN else "max price unavailable")
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else reason)

            elif feat_name == "completeness_1h":
                val, q = _compute_completeness(events, "1h", mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no coverage data")

            elif feat_name == "missing_intervals_1h":
                val, q = _compute_missing_intervals(events, "1h", mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no coverage data")

            elif feat_name == "active_pools_count":
                val, q = _compute_active_pools_count(events, mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "pool data not available")

            elif feat_name in ("liquidity_last_observed", "liquidity_change_1h"):
                _set_feature(feat_name, None, STATUS_INSUFFICIENT, "liquidity data not available in source")

            elif feat_name in ("unique_wallets_1h", "hhi_1h"):
                _set_feature(feat_name, None, STATUS_INSUFFICIENT, "wallet data not available in source")

            else:
                _set_feature(feat_name, None, STATUS_INSUFFICIENT, "calculator not yet implemented")

        except Exception as e:
            features[feat_name] = {"value": None, "quality": STATUS_INVALID, "error": str(e)}
            missing_reasons.append(f"{feat_name}: computation error - {e}")
            if _STATUS_PRIORITY[STATUS_INVALID] > _STATUS_PRIORITY.get(overall_quality, 0):
                overall_quality = STATUS_INVALID

    # snapshot id includes values + qualities + provenance
    feature_summary = json.dumps(
        {k: {"value": v.get("value"), "quality": v.get("quality")} for k, v in sorted(features.items())},
        sort_keys=True,
        default=str,
    )
    watermark = None
    if usable:
        watermark = max(et for _, et in usable).isoformat()
    else:
        watermark = snapshot_time
    snapshot_id_input = f"{mint}:{snapshot_time}:{feature_set_version}:{normalizer_version}:{watermark}:{feature_summary}"
    feature_snapshot_id = hashlib.sha256(snapshot_id_input.encode()).hexdigest()

    provenance = {
        "feature_snapshot_id": feature_snapshot_id,
        "mint": mint,
        "snapshot_time": snapshot_time,
        "feature_set_version": feature_set_version,
        "normalizer_version": normalizer_version,
        "source_event_watermark": watermark,
        "events_count": len(usable),
        "computed_at": datetime.now(timezone.utc).isoformat(),
    }

    quality_summary = {
        "overall_status": overall_quality,
        "valid_features": sum(1 for f in features.values() if f.get("quality") == STATUS_VALID),
        "insufficient_features": sum(1 for f in features.values() if f.get("quality") == STATUS_INSUFFICIENT),
        "missing_reasons": missing_reasons,
    }

    return {
        "feature_snapshot_id": feature_snapshot_id,
        "mint": mint,
        "snapshot_time": snapshot_time,
        "feature_set_version": feature_set_version,
        "features": features,
        "missing_reasons": missing_reasons,
        "provenance": provenance,
        "quality_status": overall_quality,
        "quality_summary": quality_summary,
    }


# ---------------------------------------------------------------------------
# Batch feature computation
# ---------------------------------------------------------------------------


def compute_batch_feature_snapshots(
    records: List[Dict[str, Any]],
    snapshot_times: Optional[Dict[str, str]] = None,
    feature_names: Optional[List[str]] = None,
    normalizer_version: str = "1.0.0",
    feature_set_version: str = "1.0.0",
) -> List[Dict[str, Any]]:

    results = []

    if snapshot_times is None:
        snapshot_times = {}

    for record in (records or []):
        mint = record.get("mint", "")
        raw_events = record.get("events", [])

        events, report = normalize_batch(raw_events)

        snap_time = snapshot_times.get(mint) if isinstance(snapshot_times, dict) else None
        if snap_time is None:
            snap_time = record.get("snapshot_time")
        if snap_time is None:
            valid_times = sorted(parse_utc(ev.event_time) for ev in events if parse_utc(ev.event_time) is not None)
            if valid_times:
                snap_time = valid_times[-1].isoformat()
            else:
                snap_time = None
        if snap_time is None:
            # cannot compute without snapshot time; skip? Use current? Avoid nondeterminism; use epoch
            snap_time = "1970-01-01T00:00:00+00:00"

        result = compute_feature_snapshot(
            mint=mint,
            events=events,
            snapshot_time=snap_time,
            feature_names=feature_names,
            feature_set_version=feature_set_version,
            normalizer_version=normalizer_version,
        )
        results.append(result)

    return results


# Expose HHI helper
def compute_hhi(weights) -> Optional[float]:
    """Compute Herfindahl-Hirschman Index from a list of weights/counts."""
    if not weights:
        return None
    vals = [float(w) for w in weights if w is not None]
    if not vals:
        return None
    total = sum(vals)
    if total <= 0:
        return None
    shares = [v / total for v in vals]
    return sum(s * s for s in shares)


_compute_hhi = compute_hhi


# Back-compat alias names
def _compute_hhi_alias(weights):
    return compute_hhi(weights)


# Status constants for registries? none
# Mark feature implementation statuses at import time
try:
    from .feature_registry import FEATURE_REGISTRY as _FR

    _IMPLEMENTED = {
        "token_age", "time_since_first_observed",
        "event_count_1m", "event_count_5m", "event_count_15m", "event_count_1h",
        "event_count_6h", "event_count_24h",
        "buy_count_1m", "sell_count_1m",
        "price_change_1h", "price_change_6h", "price_change_24h",
        "max_price_1h", "max_price_6h", "max_price_24h",
        "completeness_1h", "missing_intervals_1h",
        "active_pools_count",
    }
    _SOURCE_BLOCKED = {
        "unique_wallets_1h", "hhi_1h",
        "liquidity_last_observed", "liquidity_change_1h",
    }
    for _name, _defn in _FR.items():
        if not hasattr(_defn, "implementation_status"):
            continue
        if _name in _IMPLEMENTED:
            _defn.implementation_status = "IMPLEMENTED"
        elif _name in _SOURCE_BLOCKED:
            _defn.implementation_status = "SOURCE_BLOCKED"
        else:
            _defn.implementation_status = "NOT_IMPLEMENTED"
except Exception:
    pass
