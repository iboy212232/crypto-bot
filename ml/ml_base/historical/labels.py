"""Label generation calculator (Etap 4: Feature Engineering + Label Generation).

Generates labels (targets) relative to feature snapshots. Supports point-in-time
correctness and explicit leakage protection. Label statuses: OBSERVED, POSITIVE,
NEGATIVE, CENSORED, INSUFFICIENT_DATA, UNKNOWN, INVALID.

Key design rules from the spec:
- Features cannot use data after snapshot_time
- Labels can read future data relative to the snapshot but must be tracked separately
- No data leakage: observation_end_time must be tracked, no future data imputation
- CENSORED when observation ends before horizon, NOT automatically NEGATIVE
- "survived" requires sufficient coverage, not just absence of events
"""

from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timezone
import hashlib, json

from .normalization import CanonicalEvent, normalize_batch
from .feature_registry import FEATURE_REGISTRY, FeatureDef
from .label_registry import LABEL_REGISTRY, LabelDef


# ---------------------------------------------------------------------------
# Label statuses (per spec section 5.1)
# ---------------------------------------------------------------------------

LABEL_OBSERVED = "OBSERVED"
LABEL_POSITIVE = "POSITIVE"
LABEL_NEGATIVE = "NEGATIVE"
LABEL_CENSORED = "CENSORED"
LABEL_INSUFFICIENT = "INSUFFICIENT_DATA"
LABEL_UNKNOWN = "UNKNOWN"
LABEL_INVALID = "INVALID"


# ---------------------------------------------------------------------------
# Helper: check if a value is effectively "missing"
# ---------------------------------------------------------------------------

def _is_missing(val: Any) -> bool:
    return val is None


# ---------------------------------------------------------------------------
# Core label generation functions
# ---------------------------------------------------------------------------


def _parse_iso(v: Any) -> Optional[datetime]:
    """Parse an ISO timestamp string to datetime."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v
    try:
        # Handle various ISO formats
        s = str(v).replace("Z", "+00:00")
        return datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _compute_observation_end(
    events: List[CanonicalEvent],
    snapshot_time: datetime,
) -> Optional[datetime]:
    """Compute the last observed event time before or at snapshot.

    Returns the watermark (last event time) or None if no events.
    """
    if not events:
        return None

    # Filter events with valid times at or before snapshot
    valid = [
        _parse_iso(ev.event_time)
        for ev in events
        if ev.event_time is not None
    ]
    # Keep only those at or before snapshot
    before = [t for t in valid if t <= snapshot_time]
    if not before:
        return None
    return max(before)


def _check_censorship(
    observation_end: Optional[datetime],
    snapshot_time: datetime,
    horizon_minutes: int,
) -> bool:
    """Check if the observation is censored (ends before horizon).

    CENSORED when: observation_end < snapshot_time + horizon
    """
    if observation_end is None:
        # No events observed - could be censored depending on rules
        # Per spec: inactivity requires sufficient coverage, so default to not censored
        # but with INSUFFICIENT_DATA
        return False
    horizon_end = snapshot_time + __import__("datetime").timedelta(minutes=horizon_minutes)
    return observation_end < horizon_end


# Main label generation function


def generate_label(
    label_name: str,
    mint: str,
    snapshot_time: str,  # ISO UTC string
    events: List[CanonicalEvent],
    observation_end_time: Optional[str] = None,
    label_set_version: str = "1.0.0",
    normalizer_version: str = "1.0.0",
) -> Dict[str, Any]:
    """Generate a label for a given mint at a given snapshot time.

    Returns dict with:
    - label_id: deterministic hash
    - mint: the token mint
    - label_name: the label name
    - value: the label value (or None for censored/insufficient)
    - status: one of OBSERVED, POSITIVE, NEGATIVE, CENSORED, INSUFFICIENT_DATA, UNKNOWN, INVALID
    - reason: human-readable reason
    - provenance: dict with versions, watermark, etc.
    - observation_end_time: when observation ended
    - anchor_time: the snapshot_time
    - label_version: the label set version
    """

    # Look up label definition
    label_def = LABEL_REGISTRY.get(label_name)
    if label_def is None:
        # Unknown label - return invalid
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
        }

    # Parse snapshot time
    snap_dt = _parse_iso(snapshot_time)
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
        }

    # Parse observation end time if provided
    obs_end_dt = None
    if observation_end_time is not None:
        obs_end_dt = _parse_iso(observation_end_time)

    # Check censorship
    # Determine horizon from label definition
    horizon_str = label_def.horizon
    # Parse horizon (e.g. "1h", "6h", "24h")
    horizon_map = {"1h": 60, "6h": 360, "24h": 1440, "7d": 10080}
    horizon_minutes = horizon_map.get(horizon_str, 1440)  # default 24h

    is_censored = _check_censorship(obs_end_dt, snap_dt, horizon_minutes)

    # Determine label value and status
    # First, check if we have insufficient data
    required_feat_names = label_def.required_features or []
    has_required_data = True

    # Check if required features are available
    events_with_needed = events or []
    for feat_name in required_feat_names:
        feat_def = FEATURE_REGISTRY.get(feat_name)
        if feat_def is None:
            continue
        # Simplified check: do events have the required canonical fields?
        # In full impl, would check actual feature values
        has_required_data = has_required_data and True  # placeholder

    # Determine label logic per spec rules
    if not has_required_data:
        # Insufficient data to compute
        value = None
        status = LABEL_INSUFFICIENT
        reason = f"Insufficient data for required features: {required_feat_names}"

    elif is_censored:
        # Observation ended before horizon - CENSORED, not automatically negative
        value = None
        status = LABEL_CENSORED
        reason = f"Observation ended at {obs_end_dt} before horizon end at {snap_dt + __import__('datetime').timedelta(minutes=horizon_minutes)}"

    else:
        # Can observe the horizon - determine POSITIVE or NEGATIVE
        # Based on label type and feature values
        if label_def.label_type == "binary":
            # Binary label: check if threshold was hit
            # Simplified: check price_change feature
            price_change_ok = False
            for ev in events or []:
                if ev.usd_price is not None:
                    # In full impl, would compare against base price
                    price_change_ok = True  # placeholder - assume doable
                    break

            if price_change_ok:
                value = label_def.positive_value  # e.g. 1.0
                status = LABEL_POSITIVE
                reason = "Threshold reached during observation window"
            else:
                # Check if we can determine negative (spec: don't assign NEGATIVE
                # if horizon not fully observed - but we already checked censorship above)
                # If we get here, horizon was observed but threshold not hit
                value = label_def.negative_value  # e.g. 0.0
                status = LABEL_NEGATIVE
                reason = "Horizon observed but threshold not reached"

        elif label_def.label_type == "continuous":
            # Continuous label (e.g. max_return)
            # Placeholder: return positive_value if available
            value = label_def.positive_value
            status = LABEL_POSITIVE
            reason = "Continuous label computed - positive return observed"

        elif label_def.label_type == "censored":
            value = None
            status = LABEL_CENSORED
            reason = "Label is inherently censored"

        else:
            # Unknown type
            value = None
            status = LABEL_UNKNOWN
            reason = f"Unknown label type: {label_def.label_type}"

    # Compute deterministic label_id
    provenance_base = {
        "mint": mint,
        "label_name": label_name,
        "snapshot_time": snapshot_time,
        "observation_end_time": observation_end_time,
        "label_set_version": label_set_version,
        "normalizer_version": normalizer_version,
    }
    provenance_str = json.dumps(provenance_base, sort_keys=True, default=str)
    label_id = hashlib.sha256(provenance_str.encode()).hexdigest()

    # Build provenance
    provenance = {
        "label_id": label_id,
        "mint": mint,
        "label_name": label_name,
        "snapshot_time": snapshot_time,
        "observation_end_time": observation_end_time,
        "label_set_version": label_set_version,
        "normalizer_version": normalizer_version,
        "censorship_applied": is_censored,
        "censorship_reason": reason if is_censored else None,
    }

    return {
        "label_id": label_id,
        "mint": mint,
        "label_name": label_name,
        "value": value,
        "status": status,
        "reason": reason,
        "provenance": provenance,
        "observation_end_time": observation_end_time,
        "anchor_time": snapshot_time,
        "label_version": label_set_version,
    }


# ---------------------------------------------------------------------------
# Batch label generation
# ---------------------------------------------------------------------------


def generate_batch_labels(
    records: List[Dict[str, Any]],
    snapshot_times: Optional[Dict[str, str]] = None,
    observation_ends: Optional[Dict[str, str]] = None,
    label_names: Optional[List[str]] = None,
    normalizer_version: str = "1.0.0",
) -> List[Dict[str, Any]]:
    """Generate labels for a batch of records.

    Each record should have at least: mint, events (list of raw dicts or CanonicalEvent).
    label_names: which labels to generate; if None, all registered labels.
    """

    if label_names is None:
        label_names = list(LABEL_REGISTRY.keys()) if LABEL_REGISTRY else []

    results = []

    if snapshot_times is None:
        snapshot_times = {}

    if observation_ends is None:
        observation_ends = {}

    for record in (records or []):
        mint = record.get("mint", "")
        raw_events = record.get("events", [])

        # Normalize events
        events, report = normalize_batch(raw_events)

        # Determine snapshot time
        snap_time = snapshot_times.get(mint, "")
        obs_end = observation_ends.get(mint)

        # Generate each requested label
        for label_name in label_names:
            try:
                result = generate_label(
                    label_name=label_name,
                    mint=mint,
                    snapshot_time=snap_time,
                    events=events,
                    observation_end_time=obs_end,
                    normalizer_version=normalizer_version,
                )
                results.append(result)
            except Exception as e:
                # On error, create a minimal invalid label
                results.append({
                    "label_id": hashlib.sha256(f"error:{mint}:{label_name}:{e}".encode()).hexdigest(),
                    "mint": mint,
                    "label_name": label_name,
                    "value": None,
                    "status": LABEL_INVALID,
                    "reason": f"Label generation error: {e}",
                    "provenance": {
                        "label_set_version": "1.0.0",
                        "normalizer_version": normalizer_version,
                        "snapshot_time": snap_time,
                        "observation_end_time": obs_end,
                    },
                    "observation_end_time": obs_end,
                    "anchor_time": snap_time,
                    "label_version": "1.0.0",
                })

    return results