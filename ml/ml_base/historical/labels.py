"""Label generation calculator (Stage 4: Feature Engineering + Label Generation)."""

from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timezone, timedelta
import hashlib, json

from .features import (
    _collect_coverage,
    _covered_minutes_from_coverage,
    _covered_protocols,
    _coverage_to_dict,
)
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
LABEL_SOURCE_BLOCKED = "SOURCE_BLOCKED"

HORIZON_MINUTES_MAP = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "6h": 360, "24h": 1440, "7d": 10080}

# STAGE 4.2.1 calculator version. Survival and migration semantics were tightened;
# ids and provenance carry this version so old labels cannot be reused silently.
LABEL_CALCULATOR_VERSION = "4.2.1"

# Operational survival definition (conservative, fail-closed): a CONFIRMED
# evidence record WITH provenance and an explicit interval that covers the
# entire (T, T+24h] horizon, plus confirmed source coverage for that horizon.
# Isolated swaps, pool creation or quotes at any point in the horizon are not
# evidence of continuous survival.
SURVIVAL_EVIDENCE_STATUSES = {"CONFIRMED"}
SURVIVAL_CONTINUOUS_KINDS = {"continuous_tradability", "continuous_liquidity", "monitoring"}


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


def _field(obj, name, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _survival_evidence_check(evidence, mint, snap_dt, horizon_end_dt):
    """Validate continuous-survival evidence. Returns (verdict, reason, details).

    Verdicts: CONFIRMED, CENSORED or INVALID. INVALID means no usable proof;
    the caller must map it to SOURCE_BLOCKED, never to a positive value.
    """
    if evidence is None:
        return "INVALID", "no survival evidence available", {}
    status = _field(evidence, "status")
    if status is None:
        status = _field(evidence, "normalization_status")
    if str(status or "").strip().upper() not in SURVIVAL_EVIDENCE_STATUSES:
        return "INVALID", "survival evidence status is not explicitly CONFIRMED", {}
    prov = _field(evidence, "provenance")
    if not isinstance(prov, dict) or not prov:
        return "INVALID", "survival evidence lacks provenance", {}
    if str(prov.get("status") or "").strip().upper() not in ("", "CONFIRMED", "VALID"):
        return "INVALID", "survival evidence provenance status is not confirmed", {}
    if prov.get("normalizer_confirmed") is False:
        return "INVALID", "survival evidence provenance is not normalizer-confirmed", {}
    ev_mint = _field(evidence, "mint") or prov.get("mint")
    if ev_mint is not None and str(ev_mint) != str(mint):
        return "INVALID", "survival evidence refers to a different mint", {}
    kind = _field(evidence, "kind") or _field(evidence, "evidence_type")
    if kind is not None and str(kind).strip().lower() not in SURVIVAL_CONTINUOUS_KINDS:
        return "INVALID", "survival evidence does not assert continuous tradability/liquidity", {}
    start = parse_utc(_field(evidence, "start_time") or _field(evidence, "from"))
    end = parse_utc(_field(evidence, "end_time") or _field(evidence, "to"))
    if start is None or end is None:
        return "INVALID", "survival evidence interval is missing or invalid", {}
    if start > snap_dt:
        return "INVALID", "survival evidence starts after snapshot time", {}
    if end < horizon_end_dt:
        return "CENSORED", "survival evidence ends before the horizon", {
            "survival_evidence_start": start.isoformat(),
            "survival_evidence_end": end.isoformat(),
        }
    return "CONFIRMED", "confirmed continuous survival interval", {
        "survival_evidence_start": start.isoformat(),
        "survival_evidence_end": end.isoformat(),
        "survival_evidence_provenance": prov,
    }


def _edge_dict(edge):
    if hasattr(edge, "to_dict"):
        try:
            return edge.to_dict()
        except Exception:
            pass
    if isinstance(edge, dict):
        return dict(edge)
    return {}


def _confirmed_migration_edge(edge_items, mint, snap_dt, horizon_end_dt):
    """Return (found, reason, details) for a proven migration edge in horizon."""
    for e in edge_items:
        d = _edge_dict(e)
        if str(d.get("status") or "").strip().upper() != "CONFIRMED":
            continue  # INFERRED/UNKNOWN/empty are never promoted
        from_id = d.get("from_id") or d.get("from") or d.get("from_token") or d.get("mint")
        if from_id is None or str(from_id) != str(mint):
            continue
        to_id = d.get("to_id") or d.get("to_mint") or d.get("pool_address")
        if to_id is None or str(to_id) == str(mint):
            continue  # no destination or self edge is not a migration
        etype = str(d.get("edge_type") or d.get("type") or "").lower()
        if ("migrat" not in etype) and ("token->pool" not in etype) and ("token_pool" not in etype):
            if not d.get("migration") and not d.get("is_migration"):
                continue
        prov = d.get("provenance")
        if not isinstance(prov, dict) or not prov:
            continue  # provenance is mandatory for a positive label
        if str(prov.get("status") or "").strip().upper() not in ("", "CONFIRMED", "VALID"):
            continue
        if prov.get("normalizer_confirmed") is False:
            continue
        ts_raw = d.get("created_at") or d.get("observed_at") or d.get("timestamp") or d.get("event_time")
        tdt = parse_utc(ts_raw)
        if tdt is None or not (snap_dt < tdt <= horizon_end_dt):
            continue  # timestamp must be explicit and inside the horizon
        return True, "confirmed migration edge in future horizon", {
            "migration_edge_from": str(from_id),
            "migration_edge_to": str(to_id),
            "migration_edge_time": tdt.isoformat(),
            "migration_edge_provenance": prov,
        }
    return False, "no confirmed migration edge", {}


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


def _threshold_from_label_name(label_name: str) -> float:
    """Return threshold percentage from names like ``hit_+50pct_1h``."""
    import re
    m = re.search(r"([+-]?\d+(?:\.\d+)?)pct", label_name or "")
    return float(m.group(1)) if m else 50.0


def _ambiguous_target_stop(future_priced, threshold: float, stop: float) -> bool:
    """True if target and stop are reached in the same indistinguishable bucket."""
    if not future_priced:
        return False
    first_ts = future_priced[0][1]
    bucket = [(ev, et) for ev, et in future_priced if et == first_ts]
    hit_target = any(float(getattr(ev, "usd_price", 0)) >= threshold for ev, _ in bucket)
    hit_stop = any(float(getattr(ev, "usd_price", 0)) <= stop for ev, _ in bucket)
    return hit_target and hit_stop


def generate_label(
    label_name: str,
    mint: str,
    snapshot_time: str,
    events: List[CanonicalEvent],
    observation_end_time: Optional[str] = None,
    label_set_version: str = "1.0.0",
    normalizer_version: str = "1.0.0",
    feature_snapshot_id: Optional[str] = None,
    feature_snapshot: Optional[Dict[str, Any]] = None,
    source_coverage: Optional[Any] = None,
    coverage: Optional[Any] = None,
    source_coverage_intervals: Optional[Any] = None,
    coverage_intervals: Optional[Any] = None,
    aggregation_rule: Optional[str] = None,
    lifecycle_edges: Optional[Any] = None,
    edges: Optional[Any] = None,
    migration_edges: Optional[Any] = None,
    survival_evidence: Optional[Any] = None,
    protocol_scope: Optional[Any] = None,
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
                "calculator_version": LABEL_CALCULATOR_VERSION,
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
                "calculator_version": LABEL_CALCULATOR_VERSION,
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

    # Separate base (<=T, observed_at<=T) and future (T, T+horizon],
    # observed_at<=T+horizon].  Never use imported_at as availability proof.
    horizon_end_dt = snap_dt + horizon_delta
    base_events = []
    future_events = []
    for ev in (events or []):
        et = parse_utc(getattr(ev, "event_time", None))
        if et is None:
            continue
        oa = parse_utc(getattr(ev, "observed_at", None))
        if et <= snap_dt:
            if oa is not None and oa > snap_dt:
                continue  # event was not known at snapshot time
            base_events.append((ev, et))
        elif et <= horizon_end_dt:
            if oa is not None and oa > horizon_end_dt:
                continue  # future observation arrived after the label horizon
            future_events.append((ev, et))

    # Observation end: explicit proof from caller, else latest future event.
    obs_end_dt = parse_utc(observation_end_time) if observation_end_time is not None else None
    if obs_end_dt is None and future_events:
        obs_end_dt = max(et for _, et in future_events)
    if obs_end_dt is None:
        obs_end_dt = snap_dt
    is_censored = _check_censorship(obs_end_dt, snap_dt, horizon_minutes)

    base_ev, base_et, base_pool, pool_conflict = _base_price_events(base_events, snap_dt)
    base_price = getattr(base_ev, "usd_price", None) if base_ev is not None else None
    base_price_time = base_et.isoformat() if base_et is not None else None
    base_price_age = int((snap_dt - base_et).total_seconds()) if base_et is not None else None

    future_priced = _future_priced_events(future_events, base_pool)

    # Coverage assessment for the future horizon (source metadata only).
    # Intervals are half-open [start, end); PARTIAL/GAP/MISSING/UNKNOWN never
    # count as covered. MULTI_SOURCE and UNKNOWN_RULE are not measurements.
    cov_items = _collect_coverage(coverage=coverage, source_coverage=source_coverage,
                                  source_coverage_intervals=source_coverage_intervals,
                                  coverage_intervals=coverage_intervals)
    covered: Optional[int] = None
    total = horizon_minutes
    src_count = 0
    has_cov: Any = False
    if cov_items:
        covered, total, src_count, has_cov = _covered_minutes_from_coverage(
            cov_items, horizon_end_dt, horizon_minutes, aggregation_rule
        )
    coverage_known = bool(cov_items) and has_cov is True and covered is not None
    coverage_full = coverage_known and bool(total) and covered >= total

    # Negative labels about a whole protocol set require the caller to declare
    # that set and confirmed coverage for every protocol in it.
    if isinstance(protocol_scope, str):
        scope_list = [protocol_scope]
    elif protocol_scope is None:
        scope_list = []
    else:
        try:
            scope_list = [str(p) for p in protocol_scope]
        except TypeError:
            scope_list = []
    covered_protocols = _covered_protocols(
        cov_items, scope_list, horizon_end_dt, horizon_minutes, aggregation_rule
    ) if scope_list and cov_items else []
    protocol_scope_full = bool(scope_list) and all(
        str(p) in covered_protocols for p in scope_list
    )
    coverage_details = {
        "coverage_known": coverage_known,
        "coverage_full": coverage_full,
        "coverage_minutes": covered,
        "coverage_total_minutes": total,
        "coverage_source_count": src_count,
        "coverage_status": has_cov,
        "protocol_scope": scope_list,
        "covered_protocols": covered_protocols,
        "protocol_scope_full": protocol_scope_full,
    }

    # Required-data validation.  A feature snapshot, when supplied, must
    # contain every feature required by the label definition with usable status.
    price_labels = label_name.startswith(("max_return_", "hit_+", "drawdown_"))
    has_required = True
    reason_required = ""
    if pool_conflict:
        has_required = False
        reason_required = "market/quote/pool conflict in base or future prices"
    if feature_snapshot is not None:
        feats = feature_snapshot.get("features", feature_snapshot) if isinstance(feature_snapshot, dict) else {}
        bad_statuses = {"UNKNOWN", "SOURCE_BLOCKED", "INVALID", "INSUFFICIENT_DATA"}
        for fname in (label_def.required_features or []):
            entry = feats.get(fname) if isinstance(feats, dict) else None
            if entry is None:
                has_required = False
                reason_required = f"required feature missing: {fname}"
                break
            if isinstance(entry, dict) and str(entry.get("status", "")).upper() in bad_statuses:
                has_required = False
                reason_required = f"required feature not usable: {fname}"
                break
    if price_labels and base_price is None:
        has_required = False
        reason_required = reason_required or "base price unavailable"

    value = None
    status = LABEL_UNKNOWN
    reason = ""
    evidence_details: Dict[str, Any] = {}
    migration_details: Dict[str, Any] = {}

    if not has_required:
        status = LABEL_INSUFFICIENT
        reason = reason_required or "required data unavailable"
    elif label_name == "survived_24h":
        # Full horizon alone is not proof of survival. An isolated event, a
        # pool creation or a quote is never continuous-survival evidence.
        if is_censored:
            status = LABEL_CENSORED
            reason = "observation ended before horizon"
        else:
            verdict, ev_reason, evidence_details = _survival_evidence_check(
                survival_evidence, mint, snap_dt, horizon_end_dt
            )
            if verdict == "INVALID":
                status = LABEL_SOURCE_BLOCKED
                reason = ev_reason
            elif verdict == "CENSORED":
                status = LABEL_CENSORED
                reason = ev_reason
            elif not coverage_known or not coverage_full:
                status = LABEL_SOURCE_BLOCKED
                reason = "survival evidence not corroborated by full confirmed source coverage"
            else:
                value = label_def.positive_value
                status = LABEL_POSITIVE
                reason = ev_reason
    elif label_name == "inactivity_24h":
        if not coverage_known:
            status = LABEL_SOURCE_BLOCKED
            reason = "source coverage unknown for inactivity horizon"
        elif not coverage_full:
            status = LABEL_CENSORED
            reason = "incomplete source coverage for inactivity horizon"
        elif is_censored:
            status = LABEL_CENSORED
            reason = "observation ended before horizon"
        elif not future_events:
            value = label_def.positive_value
            status = LABEL_POSITIVE
            reason = "no events in fully covered horizon"
        else:
            value = label_def.negative_value
            status = LABEL_NEGATIVE
            reason = "activity observed in fully covered horizon"
    elif label_name == "migration_observed_24h":
        edge_items = []
        for cand in (lifecycle_edges, edges, migration_edges):
            if cand is None:
                continue
            if isinstance(cand, (list, tuple, set)):
                edge_items.extend(list(cand))
            else:
                edge_items.append(cand)

        confirmed, edge_reason, migration_details = _confirmed_migration_edge(
            edge_items, mint, snap_dt, horizon_end_dt
        )
        if confirmed:
            value = label_def.positive_value
            status = LABEL_POSITIVE
            reason = edge_reason
        elif is_censored:
            status = LABEL_CENSORED
            reason = "observation ended before horizon"
        elif not protocol_scope_full:
            # Absence of an edge proves nothing without a declared protocol set
            # whose full coverage is confirmed by source metadata.
            status = LABEL_SOURCE_BLOCKED
            reason = (
                "negative migration requires declared protocol scope with full confirmed coverage"
                if not scope_list else "protocol scope not fully covered by confirmed source intervals"
            )
        else:
            value = label_def.negative_value
            status = LABEL_NEGATIVE
            reason = "no confirmed migration in fully covered in-scope protocols"
    elif label_name == "censored":
        status = LABEL_CENSORED
        reason = "censored status"
    else:
        if not future_priced:
            status = LABEL_CENSORED if is_censored else LABEL_INSUFFICIENT
            reason = "no future priced observations in horizon"
        elif label_name.startswith("hit_+"):
            threshold_pct = _threshold_from_label_name(label_name)
            threshold = float(base_price) * (1.0 + threshold_pct / 100.0)
            stop = float(base_price) * (1.0 - threshold_pct / 100.0)
            if _ambiguous_target_stop(future_priced, threshold, stop):
                status = LABEL_UNKNOWN
                reason = "target and stop reached in indistinguishable time bucket"
            elif any(float(ev.usd_price) >= threshold for ev, _ in future_priced):
                value = label_def.positive_value
                status = LABEL_POSITIVE
                reason = f"price reached +{threshold_pct:g}% threshold in horizon"
            elif is_censored:
                status = LABEL_CENSORED
                reason = f"observation ended at {obs_end_dt.isoformat()} before horizon end"
            else:
                value = label_def.negative_value
                status = LABEL_NEGATIVE
                reason = f"threshold not reached in fully observed horizon"
        elif label_name.startswith("max_return_"):
            if is_censored:
                status = LABEL_CENSORED
                reason = f"observation ended at {obs_end_dt.isoformat()} before horizon end"
            else:
                prices = [float(ev.usd_price) for ev, _ in future_priced]
                max_price = max(prices)
                ret = (max_price - float(base_price)) / float(base_price) * 100.0
                value = round(ret, 6)
                status = LABEL_OBSERVED
                reason = "max return computed over future horizon"
        elif label_name.startswith("drawdown_"):
            if is_censored:
                status = LABEL_CENSORED
                reason = f"observation ended at {obs_end_dt.isoformat()} before horizon end"
            else:
                peak = float(base_price)
                max_dd = 0.0
                valid = True
                for ev, _ in future_priced:
                    price = float(ev.usd_price)
                    if price <= 0:
                        valid = False
                        break
                    if price > peak:
                        peak = price
                    dd = (peak - price) / peak * 100.0
                    if dd > max_dd:
                        max_dd = dd
                if not valid:
                    status = LABEL_INVALID
                    reason = "invalid price values"
                else:
                    value = round(max_dd, 6)
                    status = LABEL_OBSERVED
                    reason = "chronological running-peak maximum drawdown (positive percent)"
        else:
            if label_def.label_type == "binary":
                value = label_def.positive_value
                status = LABEL_POSITIVE
                reason = "observed"
            elif label_def.label_type == "continuous":
                status = LABEL_INSUFFICIENT
                reason = "calculator not implemented"
            else:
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
        "reason": reason,
        "calculator_version": LABEL_CALCULATOR_VERSION,
        **coverage_details,
        **evidence_details,
        **migration_details,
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
        "calculator_version": LABEL_CALCULATOR_VERSION,
        "reason": reason,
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
        **coverage_details,
        **evidence_details,
        **migration_details,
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
    source_coverage: Optional[Any] = None,
    coverage: Optional[Any] = None,
    lifecycle_edges: Optional[Any] = None,
    edges: Optional[Any] = None,
    migration_edges: Optional[Any] = None,
    survival_evidence: Optional[Any] = None,
    protocol_scope: Optional[Any] = None,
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
                    fs_map[m] = fs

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

        fs_obj = fs_map.get(mint) or record.get("feature_snapshot")
        fsid = None
        if isinstance(feature_snapshot_ids, dict):
            fsid = feature_snapshot_ids.get(mint)
        if fsid is None and isinstance(fs_obj, dict):
            fsid = fs_obj.get("feature_snapshot_id")
        if fsid is None:
            fsid = record.get("feature_snapshot_id")

        cov = record.get("source_coverage", record.get("coverage"))
        if cov is None:
            cov = source_coverage if source_coverage is not None else coverage
        edges = record.get("lifecycle_edges", record.get("edges", record.get("migration_edges")))
        if edges is None:
            if lifecycle_edges is not None:
                edges = lifecycle_edges
            elif migration_edges is not None:
                edges = migration_edges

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
                    feature_snapshot=fs_obj,
                    source_coverage=cov,
                    lifecycle_edges=edges,
                    survival_evidence=record.get("survival_evidence", survival_evidence),
                    protocol_scope=record.get("protocol_scope", protocol_scope),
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
                        "calculator_version": LABEL_CALCULATOR_VERSION,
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
