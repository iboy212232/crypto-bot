"""Observation-only pool condition labels and paper decision autopsy payloads."""

# Table of contents (main elements):
# - pool_condition



try:
    from .strategy_performance import strategy_performance_by_regime as autopsy_by_regime
except Exception:
    pass


def pool_condition(features: dict) -> str:
    """Describe token-local momentum; this is not a market-wide regime label."""
    m5 = features.get("change_m5_pct")
    h1 = features.get("change_h1_pct")
    if m5 is None or h1 is None:
        return "unknown"
    m5, h1 = float(m5), float(h1)
    if h1 >= 10 and m5 <= -3:
        return "pullback"
    if h1 >= 10 and m5 > 0:
        return "uptrend"
    if h1 <= -10 and m5 < 0:
        return "downtrend"
    if abs(h1) < 10 and abs(m5) < 5:
        return "range"
    return "mixed"
