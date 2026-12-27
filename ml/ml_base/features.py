"""Build an ML row only from values observed at the decision timestamp."""

# Table of contents (main elements):
# - features_from_pool




def features_from_pool(strategy: str, pool: dict) -> dict:
    """Map a normalized pool to the versioned feature contract.

    Missing measurements remain None. Provider-specific flow counts are
    labeled by their actual window; GMGN's absent sells/h1 values are not
    converted into synthetic zero-ratios or zero-changes.
    """
    source = pool.get("_source") or "unknown"
    flow_window = pool.get("_flow_window") or "unknown"
    sells = pool.get("sells")
    buys = pool.get("buys")
    ratio = None
    if flow_window == "m5" and buys is not None and sells is not None and sells > 0:
        ratio = float(buys) / float(sells)

    return {
        "liquidity_usd": pool.get("liq"),
        "token_age_min": pool.get("age"),
        "change_m5_pct": pool.get("pc_m5"),
        "change_h1_pct": pool.get("pc_h1") if source == "geckoterminal" else None,
        "price_usd": pool.get("price"),
        "buys": buys,
        "sells": sells if flow_window == "m5" else None,
        "buyers": pool.get("buyers") if flow_window == "m5" else None,
        "sellers": pool.get("sellers") if flow_window == "m5" else None,
        "buy_sell_ratio": ratio,
        "smart_money_count": pool.get("_smart"),
        "kol_count": pool.get("_kol"),
        "rug_ratio": pool.get("_rug"),
        "bundler_rate": pool.get("_bundler"),
        "holder_count": pool.get("_holders"),
        "strategy": strategy,
        "source": source,
        "flow_window": flow_window,
    }
