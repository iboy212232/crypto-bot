"""Portfolio Allocator — recommends budget shares across selected strategies.

Advisory only.  Never executes trades, never changes Risk Engine limits.
Returns a recommendation (weights + rationale) that Risk Engine may accept
or reject.  When data is insufficient returns an empty allocation (WAIT).
"""

# Table of contents:
# - allocate
# - _normalize_weights
# - _uncertainty_penalty

import math
from typing import Any, Dict, List, Optional


DEFAULT_MIN_WEIGHT = 0.0
DEFAULT_MAX_WEIGHT = 1.0
DEFAULT_TOTAL_BUDGET = 1.0


def _to_float(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out


def _uncertainty_penalty(metrics):
    """Higher uncertainty -> lower weight. Returns a multiplier 0..1."""
    trades = 0
    try:
        trades = int(metrics.get("trades") or metrics.get("trade_count") or 0)
    except (TypeError, ValueError):
        trades = 0
    std = _to_float(metrics.get("std") or metrics.get("stddev") or metrics.get("std_net_return_pct"))
    mean = _to_float(metrics.get("mean_net_return_pct") or metrics.get("avg_net_return_pct"))
    if trades <= 1:
        return 0.5
    if std is None or std <= 0:
        return 1.0
    # coefficient of variation penalty
    if mean is not None and abs(mean) > 1e-9:
        cv = abs(std / mean)
        if cv > 2.0:
            return 0.3
        if cv > 1.0:
            return 0.6
    if trades < 10:
        return 0.7
    return 1.0


def _project_bounded(weights, budget, lower, upper):
    """Project non-negative scores onto a bounded simplex."""
    keys = list(weights)
    if not keys:
        return {}
    n = len(keys)
    if lower < 0 or upper < lower or n * lower > budget + 1e-12 or n * upper < budget - 1e-12:
        return None
    scores = {k: max(0.0, float(weights[k])) for k in keys}
    if sum(scores.values()) <= 0:
        return None
    # Iterative water-filling: clamp violated bounds, then redistribute the
    # remaining budget proportionally across the still-free coordinates.
    result = {}
    free = set(keys)
    remaining = float(budget)
    while free:
        score_sum = sum(scores[k] for k in free)
        if score_sum <= 0:
            share = remaining / len(free)
            proposed = {k: share for k in free}
        else:
            proposed = {k: remaining * scores[k] / score_sum for k in free}
        clamped = False
        for k in list(free):
            if proposed[k] < lower - 1e-12:
                result[k] = lower
                remaining -= lower
                free.remove(k)
                clamped = True
            elif proposed[k] > upper + 1e-12:
                result[k] = upper
                remaining -= upper
                free.remove(k)
                clamped = True
        if not clamped:
            result.update(proposed)
            break
        if remaining < -1e-9:
            return None
    # Correct floating point drift without violating bounds.
    delta = float(budget) - sum(result.values())
    if abs(delta) > 1e-10:
        for k in keys:
            room = (upper - result[k]) if delta > 0 else (result[k] - lower)
            change = math.copysign(min(abs(delta), max(0.0, room)), delta)
            result[k] += change
            delta -= change
            if abs(delta) <= 1e-10:
                break
    if abs(sum(result.values()) - budget) > 1e-7:
        return None
    return result


def allocate(
    selected: List[str],
    performance: Optional[Dict[str, Any]] = None,
    budget: float = DEFAULT_TOTAL_BUDGET,
    min_weight: float = 0.05,
    max_weight: float = 0.6,
    exposure: Optional[Dict[str, float]] = None,
    correlation: Optional[Dict[str, Dict[str, float]]] = None,
    uncertainty_z: float = 1.96,
    **kwargs,
):
    """Return (weights_dict, rationale_str, status).

    Missing/insufficient performance data fails closed with WAIT. Bounds are
    enforced on the final weights; they are never broken by re-normalization.
    """
    selected = list(dict.fromkeys(str(s) for s in (selected or []) if str(s)))
    if not selected:
        return {}, "no selected strategies -> WAIT", "WAIT"

    budget = _to_float(budget)
    min_weight = _to_float(min_weight)
    max_weight = _to_float(max_weight)
    uncertainty_z = _to_float(uncertainty_z)
    if (budget is None or budget <= 0 or min_weight is None or max_weight is None
            or uncertainty_z is None or min_weight < 0 or max_weight < min_weight):
        return {}, "invalid allocation limits -> NO_VALID", "NO_VALID"
    n = len(selected)
    # max_weight is a hard per-strategy cap. If the selected set cannot
    # deploy the whole budget under that cap, keep the remainder in cash.
    target_budget = min(budget, n * max_weight)
    if n * min_weight > target_budget + 1e-12:
        return {}, "infeasible min/max allocation bounds -> NO_VALID", "NO_VALID"

    perf = performance or {}
    metrics_by = {}
    if isinstance(perf, dict):
        for key in ("by_strategy", "by_strategy_regime", "strategy_by_regime"):
            source = perf.get(key)
            if not isinstance(source, dict):
                continue
            for strat, val in source.items():
                if not isinstance(val, dict):
                    continue
                if any(k in val for k in ("trades", "trade_count", "n_trades")):
                    metrics_by[str(strat)] = val
                else:
                    # Regime -> metrics: combine conservatively by requiring
                    # a usable aggregate rather than silently choosing first.
                    regimes = [v for v in val.values() if isinstance(v, dict)]
                    if len(regimes) == 1:
                        metrics_by[str(strat)] = regimes[0]
        for k, v in perf.items():
            if isinstance(v, dict) and any(x in v for x in ("trades", "trade_count", "n_trades")):
                metrics_by.setdefault(str(k), v)

    scores = {}
    reasons = []
    for strategy in selected:
        m = metrics_by.get(strategy)
        if not isinstance(m, dict):
            return {}, f"{strategy}: missing performance data -> WAIT", "WAIT"
        try:
            trades = int(m.get("trades", m.get("trade_count", m.get("n_trades", 0))) or 0)
        except (TypeError, ValueError):
            trades = 0
        mean = _to_float(m.get("mean_net_return_pct", m.get("avg_net_return_pct", m.get("average_net_return_pct"))))
        std = _to_float(m.get("std", m.get("stddev", m.get("std_net_return_pct"))))
        if trades <= 1 or mean is None or std is None or std < 0:
            return {}, f"{strategy}: insufficient or invalid metrics -> WAIT", "WAIT"
        lower = mean - uncertainty_z * (std / math.sqrt(trades))
        score = max(0.0, 0.7 * lower + 0.3 * mean) * _uncertainty_penalty(m)
        scores[strategy] = score

    if not any(v > 0 for v in scores.values()):
        return {}, "all risk-adjusted scores are non-positive -> WAIT", "WAIT"

    # Exposure and correlation only reduce relative scores; final projection
    # reapplies all hard bounds and the exact budget constraint.
    if isinstance(exposure, dict):
        for strategy in selected:
            exp = _to_float(exposure.get(strategy))
            if exp is not None:
                if exp < 0 or exp > 1:
                    return {}, f"{strategy}: invalid exposure -> NO_VALID", "NO_VALID"
                scores[strategy] *= max(0.0, 1.0 - exp)
                if exp > 0.5:
                    reasons.append(f"{strategy}: existing exposure penalized")
    if isinstance(correlation, dict):
        for i, a in enumerate(selected):
            for b in selected[i + 1:]:
                try:
                    corr = _to_float((correlation.get(a) or {}).get(b))
                except AttributeError:
                    corr = None
                if corr is not None:
                    if abs(corr) > 1.0:
                        return {}, f"invalid correlation for {a}/{b} -> NO_VALID", "NO_VALID"
                    if abs(corr) > 0.8:
                        weaker = a if scores[a] <= scores[b] else b
                        scores[weaker] *= 0.5
                        reasons.append(f"{a}/{b}: correlation penalty")

    weights = _project_bounded(scores, target_budget, min_weight, max_weight)
    if weights is None:
        return {}, "unable to satisfy allocation constraints -> NO_VALID", "NO_VALID"
    rationale = "; ".join(reasons) if reasons else "bounded uncertainty-adjusted allocation"
    return weights, rationale, "OK"

def allocate_portfolio(*args, **kwargs):
    return allocate(*args, **kwargs)


__all__ = ["allocate", "allocate_portfolio"]
