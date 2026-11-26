"""Label generation calculator (Etap 4: Feature Engineering + Label Generation)."""

from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timezone, timedelta
import hashlib, json

from .normalization import CanonicalEvent, normalize_batch
from .feature_registry import FEATURE_REGISTRY, FeatureDef
from .label_registry import LABEL_REGISTRY, LabelDef
from .time_utils import parse_utc, window_to_minutes


LABEL_OBSERVED = "OBSERVED"
LABEL_POSITIVE = "POSITIVE"
LABEL_NEGATIVE = "NEGATIVE"
LABEL_CENSORED = "CENSORED"
LABEL_INSUFFICIENT = "INSUFFICIENT_DATA"
LABEL_UNKNOWN = "UNKNOWN"
LABEL_INVALID = "INVALID"

HORIZON_MINUTES_MAP = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "6h": 360, "24h": 1440, "7d": 10080}


def _is_missing(val: Any) -> bool:
    return val is None


def _parse_iso(v: Any) -> Optional[datetime]:
    return parse_utc(v)


def _compute_observation_end(events, snapshot_time) -> Optional[datetime]:
    """Legacy helper: last event <= snapshot. Not proof of future coverage."""
    snap_dt = parse_utc(snapshot_time) if not isinstance(snapshot_time, datetime) else snapshot_time
    if snap_dt is None:
        return None
    valid = [parse_utc(ev.event_time) for ev in (events or []) if getattr(ev, "event_time", None) is not None]
    before = [t for t in valid if t is not None and t <= snap_dt]
    if not before:
        return None
    return max(before)


def _check_censorship(observation_end, snapshot_time, horizon_minutes: int) -> bool:
    snap_dt = parse_utc(snapshot_time) if not isinstance(snapshot_time, datetime) else snapshot_time
    if snap_dt is None:
        return True
    if observation_end is None:
        return True
    obs_dt = parse_utc(observation_end) if not isinstance(observation_end, datetime) else observation_end
    if obs_dt is None:
        return True
    horizon_end = snap_dt + timedelta(minutes=horizon_minutes)
    return obs_dt < horizon_end


def _base_price_events(base_events, snapshot_dt):
    """Return (base_event, base_et, pool, conflict_bool)."""
    priced = [(ev, et) for ev, et in base_events if getattr(ev, "usd_price", None) is not None]
    if not priced:
        return None, None, None, False
    pools = {getattr(ev, "pool_address", None) for ev, _ in priced}
    if len(pools) > 1:
        return None, None, None, True
    # choose latest by time
    priced.sort(key=lambda x: x[1])
    ev, et = priced[-1]
    return ev, et, getattr(ev, "pool_address", None), False


def _future_priced_events(future_events, base_pool):
    out = []
    for ev, et in future_events:
        if getattr(ev, "usd_price", None) is None:
            continue
        if base_pool is not None and getattr(ev, "pool_address", None) not in (None, base_pool):
            continue
        out.append((ev, et))
    out.sort(key=lambda x: x[1])
    return out


def generate_label(
    label_name: str,
    mint: str,
    snapshot_time: str,
    events: List[CanonicalEvent],
    observation_end_time: Optional[str] = None,
    label_set_version: str = "1.0.0",
    normalizer_version: str = "1.0.0",
    feature_snapshot_id: Optional[str] = None,
) -> Dict[str, Any]:

    label_def = LABEL_REGISTRY.get(label_name)
    if label_def is None:
        return {
            "label_id": hashlib.sha256(f"unknown_label:{label_name}".encode()).hexdigest(),
            "mint": mint,
            "label_name": label_name,
            "value": None,
            "status": LABEL_INVALID,
            "reason": f"Label definition '{label_name}' not registered",
            "provenance": {
                "label_set_version": label_set_version,
                "normalizer_version": normalizer_version,
                "snapshot_time": snapshot_time,
                "observation_end_time": observation_end_time,
            },
            "observation_end_time": observation_end_time,
            "anchor_time": snapshot_time,
            "label_version": label_set_version,
            "horizon": None,
            "feature_snapshot_id": feature_snapshot_id,
        }

    snap_dt = parse_utc(snapshot_time)
    if snap_dt is None:
        return {
            "label_id": hashlib.sha256(f"bad_snapshot:{snapshot_time}".encode()).hexdigest(),
            "mint": mint,
            "label_name": label_name,
            "value": None,
            "status": LABEL_INVALID,
            "reason": f"Invalid snapshot_time: {snapshot_time}",
            "provenance": {
                "label_set_version": label_set_version,
                "normalizer_version": normalizer_version,
                "snapshot_time": snapshot_time,
                "observation_end_time": observation_end_time,
            },
            "observation_end_time": observation_end_time,
            "anchor_time": snapshot_time,
            "label_version": label_set_version,
            "horizon": label_def.horizon,
            "feature_snapshot_id": feature_snapshot_id,
        }

    horizon_str = label_def.horizon
    horizon_minutes = HORIZON_MINUTES_MAP.get(horizon_str)
    if horizon_minutes is None:
        horizon_minutes = window_to_minutes(horizon_str)
    if horizon_minutes is None:
        horizon_minutes = 1440
    horizon_delta = timedelta(minutes=horizon_minutes)

    # Separate base (<=T) and future (T, T+horizon]
    base_events = []
    future_events = []
    for ev in (events or []):
        et = parse_utc(getattr(ev, "event_time", None))
        if et is None:
            continue
        oa = parse_utc(getattr(ev, "observed_at", None))
        if oa is not None and oa > et:
            # observed later than event time; still event time governs availability? 
            pass
        if et <= snap_dt:
            if oa is not None and oa > snap_dt:
                continue
            base_events.append((ev, et))
        elif snap_dt < et <= snap_dt + horizon_delta:
            future_events.append((ev, et))

    # observation end
    obs_end_dt = parse_utc(observation_end_time) if observation_end_time is not None else None
    if obs_end_dt is None and future_events:
        obs_end_dt = max(et for _, et in future_events)
    if obs_end_dt is None:
        # no future coverage
        obs_end_dt = snap_dt  # censored

    is_censored = _check_censorship(obs_end_dt, snap_dt, horizon_minutes)

    base_ev, base_et, base_pool, pool_conflict = _base_price_events(base_events, snap_dt)
    base_price = getattr(base_ev, "usd_price", None) if base_ev is not None else None
    base_price_time = base_et.isoformat() if base_et is not None else None
    base_price_age = int((snap_dt - base_et).total_seconds()) if base_et is not None else None

    future_priced = _future_priced_events(future_events, base_pool)

    # Required data checks
    needs_price = "price" in (label_def.required_features or []) or label_name.startswith(("max_return_", "hit_+", "drawdown_"))
    # Actually price labels need base price
    price_labels = label_name.startswith(("max_return_", "hit_+", "drawdown_"))
    if price_labels and base_price is None and not pool_conflict:
        has_required = False
    elif pool_conflict:
        has_required = False
    else:
        has_required = True

    # Determine value/status
    value = None
    status = LABEL_UNKNOWN
    reason = ""

    if not has_required:
        if pool_conflict:
            status = LABEL_UNKNOWN
            reason = "market/quote/pool conflict in base or future prices"
        else:
            status = LABEL_INSUFFICIENT
            reason = "base price unavailable"
    elif is_censored:
        status = LABEL_CENSORED
        reason = f"Observation ended at {obs_end_dt.isoformat()} before horizon end at {(snap_dt + horizon_delta).isoformat()}"
    else:
        # full coverage
        if label_name.startswith("max_return_"):
            if not future_priced:
                status = LABEL_INSUFFICIENT
                reason = "no future priced observations in horizon"
            else:
                prices = [float(ev.usd_price) for ev, _ in future_priced]
                max_price = max(prices)
                ret = (max_price - float(base_price)) / float(base_price) * 100.0
                value = round(ret, 6)
                status = LABEL_OBSERVED
                reason = "max return computed over future horizon"
        elif label_name.startswith("hit_+"):
            if not future_priced:
                status = LABEL_INSUFFICIENT
                reason = "no future priced observations in horizon"
            else:
                threshold = float(base_price) * 1.5
                hit = any(float(ev.usd_price) >= threshold for ev, _ in future_priced)
                if hit:
                    value = label_def.positive_value
                    status = LABEL_POSITIVE
                    reason = "price reached +50% threshold during horizon"
                else:
                    value = label_def.negative_value
                    status = LABEL_NEGATIVE
                    reason = "horizon observed, +50% threshold not reached"
        elif label_name.startswith("drawdown_"):
            if not future_priced:
                status = LABEL_INSUFFICIENT
                reason = "no future priced observations in horizon"
            else:
                prices = [float(ev.usd_price) for ev, _ in future_priced]
                maxp = max(prices)
                minp = min(prices)
                if maxp <= 0:
                    status = LABEL_INVALID
                    reason = "invalid price values"
                else:
                    dd = (maxp - minp) / maxp * 100.0
                    value = round(dd, 6)
                    status = LABEL_OBSERVED
                    reason = "drawdown computed over future horizon"
        elif label_name == "survived_24h":
            value = label_def.positive_value
            status = LABEL_POSITIVE
            reason = "full horizon observed"
        elif label_name == "inactivity_24h":
            future_event_count = len(future_events)
            if future_event_count == 0:
                value = label_def.positive_value
                status = LABEL_POSITIVE
                reason = "no events in fully observed horizon"
            else:
                value = label_def.negative_value
                status = LABEL_NEGATIVE
                reason = "activity observed in horizon"
        elif label_name == "migration_observed_24h":
            migrated = any(getattr(ev, "event_type", None) in ("MIGRATION",) for ev, _ in future_events)
            # also POOL_CREATE in future could indicate migration
            if not migrated:
                migrated = any(getattr(ev, "event_type", None) == "POOL_CREATE" for ev, _ in future_events)
            if migrated:
                value = label_def.positive_value
                status = LABEL_POSITIVE
                reason = "confirmed migration edge in future horizon"
            else:
                value = label_def.negative_value
                status = LABEL_NEGATIVE
                reason = "no confirmed migration in fully observed horizon"
        elif label_name == "censored":
            value = None
            status = LABEL_CENSORED
            reason = "censored status"
        else:
            # generic binary
            if label_def.label_type == "binary":
                value = label_def.positive_value
                status = LABEL_POSITIVE
                reason = "observed"
            elif label_def.label_type == "continuous":
                value = None
                status = LABEL_INSUFFICIENT
                reason = "calculator not implemented"
            else:
                value = None
                status = LABEL_UNKNOWN
                reason = f"unknown label type {label_def.label_type}"

    obs_end_out = obs_end_dt.isoformat() if obs_end_dt is not None else observation_end_time

    provenance_base = {
        "mint": mint,
        "label_name": label_name,
        "snapshot_time": snapshot_time,
        "observation_end_time": obs_end_out,
        "label_set_version": label_set_version,
        "normalizer_version": normalizer_version,
        "feature_snapshot_id": feature_snapshot_id,
        "horizon": label_def.horizon,
        "horizon_minutes": horizon_minutes,
        "base_price": base_price,
        "base_price_time": base_price_time,
        "base_price_age_seconds": base_price_age,
        "base_pool": base_pool,
        "future_events_count": len(future_events),
        "future_priced_count": len(future_priced),
        "is_censored": is_censored,
        "status": status,
        "value": value,
    }
    provenance_str = json.dumps(provenance_base, sort_keys=True, default=str)
    label_id = hashlib.sha256(provenance_str.encode()).hexdigest()

    provenance = {
        "label_id": label_id,
        "mint": mint,
        "label_name": label_name,
        "snapshot_time": snapshot_time,
        "observation_end_time": obs_end_out,
        "label_set_version": label_set_version,
        "normalizer_version": normalizer_version,
        "censorship_applied": is_censored,
        "censorship_reason": reason if is_censored else None,
        "feature_snapshot_id": feature_snapshot_id,
        "horizon": label_def.horizon,
        "horizon_minutes": horizon_minutes,
        "base_price": base_price,
        "base_price_time": base_price_time,
        "base_price_age_seconds": base_price_age,
        "base_pool": base_pool,
        "quote_asset": "USD",
        "future_events_count": len(future_events),
        "future_priced_count": len(future_priced),
        "status": status,
        "value": value,
    }

    return {
        "label_id": label_id,
        "mint": mint,
        "label_name": label_name,
        "value": value,
        "status": status,
        "reason": reason,
        "provenance": provenance,
        "observation_end_time": obs_end_out,
        "anchor_time": snapshot_time,
        "label_version": label_set_version,
        "horizon": label_def.horizon,
        "horizon_minutes": horizon_minutes,
        "feature_snapshot_id": feature_snapshot_id,
        "definition_version": label_set_version,
    }


def generate_batch_labels(
    records: List[Dict[str, Any]],
    snapshot_times: Optional[Dict[str, str]] = None,
    observation_ends: Optional[Dict[str, str]] = None,
    label_names: Optional[List[str]] = None,
    normalizer_version: str = "1.0.0",
    label_set_version: str = "1.0.0",
    feature_snapshot_ids: Optional[Dict[str, str]] = None,
    feature_snapshots: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:

    if label_names is None:
        label_names = list(LABEL_REGISTRY.keys()) if LABEL_REGISTRY else []

    if snapshot_times is None:
        snapshot_times = {}
    if observation_ends is None:
        observation_ends = {}
    if feature_snapshot_ids is None:
        feature_snapshot_ids = {}
    # build map from feature_snapshots list
    fs_map = {}
    if feature_snapshots:
        for fs in feature_snapshots:
            if isinstance(fs, dict):
                m = fs.get("mint")
                if m is not None:
                    fs_map[m] = fs.get("feature_snapshot_id")

    results = []

    for record in (records or []):
        mint = record.get("mint", "")
        raw_events = record.get("events", [])

        events, report = normalize_batch(raw_events)

        snap_time = None
        if isinstance(snapshot_times, dict):
            snap_time = snapshot_times.get(mint)
        if snap_time is None:
            snap_time = record.get("snapshot_time")
        if snap_time is None:
            valid_times = sorted(parse_utc(ev.event_time) for ev in events if parse_utc(ev.event_time) is not None)
            if valid_times:
                snap_time = valid_times[-1].isoformat()
            else:
                snap_time = "1970-01-01T00:00:00+00:00"

        obs_end = None
        if isinstance(observation_ends, dict):
            obs_end = observation_ends.get(mint)
        if obs_end is None:
            obs_end = record.get("observation_end_time")

        fsid = None
        if isinstance(feature_snapshot_ids, dict):
            fsid = feature_snapshot_ids.get(mint)
        if fsid is None:
            fsid = fs_map.get(mint)
        if fsid is None:
            fsid = record.get("feature_snapshot_id")

        for label_name in label_names:
            try:
                result = generate_label(
                    label_name=label_name,
                    mint=mint,
                    snapshot_time=snap_time,
                    events=events,
                    observation_end_time=obs_end,
                    label_set_version=label_set_version,
                    normalizer_version=normalizer_version,
                    feature_snapshot_id=fsid,
                )
                results.append(result)
            except Exception as e:
                results.append({
                    "label_id": hashlib.sha256(f"error:{mint}:{label_name}:{e}".encode()).hexdigest(),
                    "mint": mint,
                    "label_name": label_name,
                    "value": None,
                    "status": LABEL_INVALID,
                    "reason": f"Label generation error: {e}",
                    "provenance": {
                        "label_set_version": label_set_version,
                        "normalizer_version": normalizer_version,
                        "snapshot_time": snap_time,
                        "observation_end_time": obs_end,
                    },
                    "observation_end_time": obs_end,
                    "anchor_time": snap_time,
                    "label_version": label_set_version,
                    "horizon": None,
                    "feature_snapshot_id": fsid,
                    "definition_version": label_set_version,
                })

    return results
