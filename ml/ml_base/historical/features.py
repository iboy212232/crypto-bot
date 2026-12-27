"""Feature engineering calculators (Stage 4: Feature Engineering + Label Generation).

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


# Calculator version: STAGE 4.2.1 changed mint confirmation and coverage
# accounting. Snapshot ids and provenance carry this version so 4.2 snapshots
# cannot be mistaken for 4.2.1 snapshots (see migration note in the report).
FEATURE_CALCULATOR_VERSION = "4.2.1"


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


def _event_get(ev, name, default=None):
    """Read a field from a canonical event (dataclass) or a dict.

    No confirmation defaults are applied here: absence must stay visible.
    """
    if ev is None:
        return default
    if isinstance(ev, dict):
        return ev.get(name, default)
    return getattr(ev, name, default)


_CONFIRMED_EVENT_STATUSES = {"CONFIRMED", "NORMALIZED"}
_CONFIRMED_PROVENANCE_STATUSES = {"", "CONFIRMED", "VALID", "NORMALIZED"}
# Normalizer guarantees all four fields for every accepted CanonicalEvent.
_CANONICAL_PROVENANCE_FIELDS = (
    "event_id", "source_id", "normalizer_version", "schema_version",
)


def _status_allowed(value, allowed) -> bool:
    if value is None:
        return False
    text = str(value).strip().upper()
    return bool(text) and text in allowed


def _is_confirmed_mint_event(ev) -> bool:
    """Fail-closed: only an explicitly confirmed TOKEN_MINT proves creation.

    The canonical normalizer guarantees ``normalization_status=NORMALIZED`` and
    the identity/provenance fields event_id, source_id, normalizer_version and
    schema_version; there is no separate ``status`` or provenance dict at this
    contract version. Optional dict-style ``status``, ``provenance`` and
    ``normalizer_confirmed`` are checked when supplied and never defaulted to
    confirmation. An integration test proves the normalizer guarantee.
    """
    if ev is None:
        return False
    if _event_get(ev, "event_type") != "TOKEN_MINT":
        return False
    mint = _event_get(ev, "mint")
    if not _has_mint_ev(mint):
        return False
    if parse_utc(_event_get(ev, "event_time")) is None:
        return False
    # NORMALIZED is the explicit status emitted by the canonical normalizer.
    # PARTIAL, REJECTED, UNKNOWN, INFERRED and unknown values are never proof.
    if not _status_allowed(_event_get(ev, "normalization_status"), {"NORMALIZED"}):
        return False
    explicit_status = _event_get(ev, "status")
    if explicit_status is not None and not _status_allowed(
        explicit_status, _CONFIRMED_EVENT_STATUSES
    ):
        return False
    prov = _event_get(ev, "provenance")
    if prov is not None:
        if not isinstance(prov, dict):
            return False
        if str(prov.get("status") or "").strip().upper() not in _CONFIRMED_PROVENANCE_STATUSES:
            return False
        if prov.get("normalizer_confirmed") is False:
            return False
        prov_mint = prov.get("mint")
        if prov_mint is not None and str(prov_mint) != str(mint):
            return False
    if _event_get(ev, "normalizer_confirmed") is False:
        return False
    for field_name in _CANONICAL_PROVENANCE_FIELDS:
        val = _event_get(ev, field_name)
        if val is None or val == "":
            return False
    return True


def _compute_token_age(
    events, snapshot_time_iso: str, snapshot_time=None, mint: Optional[str] = None
) -> Tuple[Optional[int], str]:
    """Compute token age from a confirmed TOKEN_MINT of the requested token only."""
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INVALID
    usable = [
        (ev, et) for ev, et in _usable_events(events, snapshot_dt)
        if mint is None or _event_get(ev, "mint") == mint
    ]
    if not usable:
        return None, STATUS_INSUFFICIENT
    mint_events = [x for x in usable if _is_confirmed_mint_event(x[0])]
    if not mint_events:
        return None, STATUS_UNKNOWN
    creation_times = {et for _, et in mint_events}
    # conflict in creation timestamps => ambiguous
    if len(creation_times) > 1:
        return None, STATUS_UNKNOWN
    creation_et = min(et for _, et in mint_events)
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


# PARTIAL/GAP/MISSING/UNKNOWN are explicitly NOT confirmed coverage. The
# remaining values are accepted legacy aliases for a fully confirmed interval.
_COVERAGE_CONFIRMED_STATUSES = {"CONFIRMED", "COMPLETE", "OK", "COVERED", "FULL"}
_COVERAGE_AGGREGATION_RULES = {"union", "intersection"}
_COVERAGE_UNKNOWN_RULE = "UNKNOWN_RULE"


def _coverage_to_dict(item):
    if item is None:
        return None
    d = None
    if hasattr(item, "to_dict"):
        try:
            d = dict(item.to_dict())
        except Exception:
            d = None
    if d is None and isinstance(item, dict):
        d = dict(item)
    if d is None:
        # object with attributes
        try:
            d = {
                "source_id": getattr(item, "source_id", None),
                "start_time": getattr(item, "start_time", None) or getattr(item, "start", None) or getattr(item, "from", None),
                "end_time": getattr(item, "end_time", None) or getattr(item, "end", None) or getattr(item, "to", None),
                "status": getattr(item, "status", None),
                "import_id": getattr(item, "import_id", None),
                "partition_id": getattr(item, "partition_id", None) or getattr(item, "partition", None),
                "provenance": getattr(item, "provenance", None),
                "protocols": getattr(item, "protocols", None) or getattr(item, "protocol_ids", None),
            }
        except Exception:
            return None
    protocols = d.get("protocols") or d.get("protocol_ids") or d.get("protocol")
    if isinstance(protocols, str):
        protocols = [protocols]
    elif protocols is None:
        protocols = []
    else:
        try:
            protocols = [str(p) for p in protocols]
        except TypeError:
            protocols = []
    d["protocols"] = protocols
    return d


def _collect_coverage(coverage=None, source_coverage=None, source_coverage_intervals=None,
                      coverage_intervals=None, **kwargs):
    out = []
    for cand in (coverage, source_coverage, source_coverage_intervals, coverage_intervals):
        if cand is None:
            continue
        if isinstance(cand, (list, tuple, set)):
            out.extend(list(cand))
        else:
            out.append(cand)
    # kwargs aliases
    for key in ("source_coverage_list", "coverage_list", "intervals"):
        if key in kwargs and kwargs[key] is not None:
            v = kwargs[key]
            if isinstance(v, (list, tuple, set)):
                out.extend(list(v))
            else:
                out.append(v)
    return out


def _coverage_confirmed(item_dict) -> bool:
    """Only explicitly confirmed intervals with an identified source count."""
    if item_dict.get("source_id") in (None, ""):
        return False
    st = str(item_dict.get("status") or "").strip().upper()
    return st in _COVERAGE_CONFIRMED_STATUSES


def _normalize_aggregation_rule(rule):
    """Return (mode, declared_protocols) or (None, ()) for an unknown rule."""
    if rule is None:
        return None, ()
    if isinstance(rule, dict):
        mode = rule.get("mode") or rule.get("rule") or rule.get("aggregation")
        protocols = rule.get("protocols") or rule.get("protocol_scope") or ()
    else:
        mode = rule
        protocols = ()
    mode = str(mode or "").strip().lower()
    if mode not in _COVERAGE_AGGREGATION_RULES:
        return None, ()
    if isinstance(protocols, str):
        protocols = (protocols,)
    else:
        try:
            protocols = tuple(str(p) for p in protocols)
        except TypeError:
            protocols = ()
    return mode, protocols


def _covered_minutes_from_coverage(coverage_items, snapshot_dt, mins, aggregation_rule=None):
    """Return (covered_minutes, total_minutes, source_count, has_coverage).

    Intervals are clipped to the window and minute buckets are counted once per
    source using the half-open ``[start, end)`` convention. ``covered is None``
    means coverage could not be established (unknown rule, multiple sources
    without a rule, or no usable confirmed interval) and must never be treated
    as a measured zero.
    """
    window_start = snapshot_dt - timedelta(minutes=mins)
    window_end = snapshot_dt
    dicts = []
    for it in coverage_items or []:
        d = _coverage_to_dict(it)
        if d is not None:
            dicts.append(d)
    if not dicts:
        return 0, mins, 0, False

    mode, _declared_protocols = _normalize_aggregation_rule(aggregation_rule)
    if aggregation_rule is not None and mode is None:
        return None, mins, len({str(d.get("source_id")) for d in dicts}), _COVERAGE_UNKNOWN_RULE
    sources = {str(d.get("source_id")) for d in dicts if d.get("source_id") is not None}
    if len(sources) > 1 and mode is None:
        return None, mins, len(sources), "MULTI_SOURCE"

    per_source_sets = {}
    for d in dicts:
        sid = str(d.get("source_id"))
        if not _coverage_confirmed(d):
            continue
        s = parse_utc(d.get("start_time") or d.get("start") or d.get("from_time"))
        e = parse_utc(d.get("end_time") or d.get("end") or d.get("to_time"))
        if s is None or e is None:
            continue
        lo, hi = max(s, window_start), min(e, window_end)
        if hi <= lo:
            continue
        minutes_set = set()
        idx = 0
        while idx < mins:
            bucket_start = window_start + timedelta(minutes=idx)
            bucket_end = bucket_start + timedelta(minutes=1)
            bs, be = max(bucket_start, lo), min(bucket_end, hi)
            if be > bs:
                minutes_set.add(idx)
            idx += 1
        per_source_sets.setdefault(sid, set()).update(minutes_set)
    if not per_source_sets:
        # Metadata exists but nothing confirms coverage: not a measured 0%.
        return None, mins, len(sources) or 1, True

    if mode == "intersection" and len(per_source_sets) > 1:
        covered = set.intersection(*per_source_sets.values())
    else:
        covered = set()
        for minute_set in per_source_sets.values():
            covered |= minute_set
    return len(covered), mins, len(sources) or 1, True


def _covered_protocols(coverage_items, protocols, snapshot_dt, mins, aggregation_rule=None):
    """Return the subset of ``protocols`` fully covered over the whole window."""
    dicts = [_coverage_to_dict(it) for it in (coverage_items or [])]
    dicts = [d for d in dicts if d is not None]
    covered = []
    for protocol in protocols or []:
        key = str(protocol)
        selected = [d for d in dicts if key in d["protocols"]]
        n, total, _src, has_cov = _covered_minutes_from_coverage(
            selected, snapshot_dt, mins, aggregation_rule
        )
        if has_cov is True and n is not None and total and n >= total:
            covered.append(key)
    return covered


def _compute_completeness(events, window_minutes, mint, snapshot_time=None, snapshot_time_iso=None,
                          source_coverage=None, coverage=None, source_coverage_intervals=None,
                          coverage_intervals=None, aggregation_rule=None, **kwargs) -> Tuple[Any, str]:
    mins = window_to_minutes(window_minutes) if isinstance(window_minutes, str) else (
        window_minutes if isinstance(window_minutes, int) else window_to_minutes(str(window_minutes))
    )
    if mins is None:
        mins = 60
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INVALID

    cov_items = _collect_coverage(coverage=coverage, source_coverage=source_coverage,
                                  source_coverage_intervals=source_coverage_intervals,
                                  coverage_intervals=coverage_intervals, **kwargs)
    covered, total, src_count, has_cov = _covered_minutes_from_coverage(cov_items, snapshot_dt, mins, aggregation_rule)

    if has_cov is False:
        # no coverage metadata -> UNKNOWN
        return None, STATUS_UNKNOWN
    if has_cov == "MULTI_SOURCE" or covered is None:
        return None, STATUS_UNKNOWN

    # if coverage intervals provided but none confirmed, and no events proof -> UNKNOWN
    if not cov_items:
        return None, STATUS_UNKNOWN

    pct = (covered / float(total)) * 100.0 if total else 0.0
    if pct > 100.0:
        pct = 100.0
    if pct < 0:
        pct = 0.0
    # status: full coverage -> VALID, partial -> PARTIAL
    if covered >= total:
        return round(pct, 2), STATUS_VALID
    if covered == 0:
        return round(pct, 2), STATUS_UNKNOWN
    return round(pct, 2), STATUS_PARTIAL_FEATURE


def _compute_missing_intervals(events, window_minutes, mint, snapshot_time=None, snapshot_time_iso=None,
                              source_coverage=None, coverage=None, source_coverage_intervals=None,
                              coverage_intervals=None, aggregation_rule=None, **kwargs) -> Tuple[Any, str]:
    mins = window_to_minutes(window_minutes) if isinstance(window_minutes, str) else (
        window_minutes if isinstance(window_minutes, int) else window_to_minutes(str(window_minutes))
    )
    if mins is None:
        mins = 60
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INVALID

    cov_items = _collect_coverage(coverage=coverage, source_coverage=source_coverage,
                                  source_coverage_intervals=source_coverage_intervals,
                                  coverage_intervals=coverage_intervals, **kwargs)
    covered, total, src_count, has_cov = _covered_minutes_from_coverage(cov_items, snapshot_dt, mins, aggregation_rule)

    if has_cov is False or not cov_items:
        return None, STATUS_UNKNOWN
    if has_cov == "MULTI_SOURCE" or covered is None:
        return None, STATUS_UNKNOWN

    missing = total - covered
    if missing < 0:
        missing = 0
    return missing, STATUS_VALID if covered >= 0 else STATUS_UNKNOWN


def _compute_active_pools_count(events, mint, snapshot_time=None, snapshot_time_iso=None,
                                lifecycle_edges=None) -> Tuple[Optional[int], str]:
    """Count pools proven active at snapshot time, not merely observed."""
    snapshot_dt = parse_utc(snapshot_time) if snapshot_time is not None else parse_utc(snapshot_time_iso)
    if snapshot_dt is None:
        return None, STATUS_INSUFFICIENT
    usable = _usable_events(events, snapshot_dt)
    observed_pools = {
        getattr(ev, "pool_address", None)
        for ev, _ in usable
        if getattr(ev, "mint", None) == mint and getattr(ev, "pool_address", None) is not None
    }
    edges = []
    if lifecycle_edges is not None:
        edges = list(lifecycle_edges) if isinstance(lifecycle_edges, (list, tuple, set)) else [lifecycle_edges]
    if not edges:
        return None, STATUS_UNKNOWN  # pool status cannot be reconstructed

    active, closed = set(), set()
    for edge in edges:
        if hasattr(edge, "to_dict"):
            try:
                d = edge.to_dict()
            except Exception:
                continue
        elif isinstance(edge, dict):
            d = edge
        else:
            continue
        if str(d.get("status", "")).upper() != "CONFIRMED":
            continue
        pool = d.get("pool_address") or d.get("to_id") or d.get("pool_id")
        if pool is None or (observed_pools and pool not in observed_pools):
            continue
        etype = str(d.get("edge_type") or d.get("type") or "").lower()
        ts = d.get("created_at") or d.get("observed_at") or d.get("timestamp")
        if ts is not None:
            tdt = parse_utc(ts)
            if tdt is None or tdt > snapshot_dt:
                continue
        if any(k in etype for k in ("close", "remove", "migrat", "end", "inactive")):
            closed.add(pool)
        elif any(k in etype for k in ("create", "active", "add", "pool")):
            active.add(pool)
    proven_active = active - closed
    if not proven_active:
        return None, STATUS_UNKNOWN
    return len(proven_active), STATUS_VALID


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
    source_coverage: Optional[Any] = None,
    coverage: Optional[Any] = None,
    source_coverage_intervals: Optional[Any] = None,
    coverage_intervals: Optional[Any] = None,
    aggregation_rule: Optional[str] = None,
    lifecycle_edges: Optional[Any] = None,
    edges: Optional[Any] = None,
    migration_edges: Optional[Any] = None,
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
                val, q = _compute_token_age(events, snapshot_time, snapshot_time=snapshot_dt, mint=mint)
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
                val, q = _compute_completeness(events, "1h", mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time,
                                                source_coverage=source_coverage, coverage=coverage,
                                                source_coverage_intervals=source_coverage_intervals,
                                                coverage_intervals=coverage_intervals, aggregation_rule=aggregation_rule)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no coverage metadata")

            elif feat_name == "missing_intervals_1h":
                val, q = _compute_missing_intervals(events, "1h", mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time,
                                                    source_coverage=source_coverage, coverage=coverage,
                                                    source_coverage_intervals=source_coverage_intervals,
                                                    coverage_intervals=coverage_intervals, aggregation_rule=aggregation_rule)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no coverage metadata")

            elif feat_name == "completeness_24h":
                val, q = _compute_completeness(events, "24h", mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time,
                                                source_coverage=source_coverage, coverage=coverage,
                                                source_coverage_intervals=source_coverage_intervals,
                                                coverage_intervals=coverage_intervals, aggregation_rule=aggregation_rule)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no coverage metadata")

            elif feat_name == "missing_intervals_24h":
                val, q = _compute_missing_intervals(events, "24h", mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time,
                                                    source_coverage=source_coverage, coverage=coverage,
                                                    source_coverage_intervals=source_coverage_intervals,
                                                    coverage_intervals=coverage_intervals, aggregation_rule=aggregation_rule)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "no coverage metadata")

            elif feat_name == "active_pools_count":
                pool_edges = lifecycle_edges if lifecycle_edges is not None else (edges if edges is not None else migration_edges)
                val, q = _compute_active_pools_count(events, mint, snapshot_time=snapshot_dt, snapshot_time_iso=snapshot_time,
                                                     lifecycle_edges=pool_edges)
                _set_feature(feat_name, val, q, None if q == STATUS_VALID else "pool activity not proven by lifecycle metadata")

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
    snapshot_id_input = (
        f"{mint}:{snapshot_time}:{feature_set_version}:{FEATURE_CALCULATOR_VERSION}:"
        f"{normalizer_version}:{watermark}:{feature_summary}"
    )
    feature_snapshot_id = hashlib.sha256(snapshot_id_input.encode()).hexdigest()

    provenance = {
        "feature_snapshot_id": feature_snapshot_id,
        "mint": mint,
        "snapshot_time": snapshot_time,
        "feature_set_version": feature_set_version,
        "calculator_version": FEATURE_CALCULATOR_VERSION,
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
        "calculator_version": FEATURE_CALCULATOR_VERSION,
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
    source_coverage: Optional[Any] = None,
    coverage: Optional[Any] = None,
    aggregation_rule: Optional[str] = None,
    lifecycle_edges: Optional[Any] = None,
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
            snap_time = "1970-01-01T00:00:00+00:00"

        rec_cov = record.get("source_coverage", record.get("coverage"))
        cov = rec_cov if rec_cov is not None else (source_coverage if source_coverage is not None else coverage)
        rec_edges = record.get("lifecycle_edges", record.get("edges"))
        edges = rec_edges if rec_edges is not None else lifecycle_edges
        rule = record.get("aggregation_rule", aggregation_rule)

        result = compute_feature_snapshot(
            mint=mint,
            events=events,
            snapshot_time=snap_time,
            feature_names=feature_names,
            feature_set_version=feature_set_version,
            normalizer_version=normalizer_version,
            source_coverage=cov,
            aggregation_rule=rule,
            lifecycle_edges=edges,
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
        "completeness_24h", "missing_intervals_24h",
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
