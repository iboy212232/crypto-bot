"""Decision-time feature schema. Values are captured before outcomes are known."""

# Table of contents (main elements):
# - validate_features


import math

FEATURE_COLUMNS = [
    "liquidity_usd", "token_age_min", "change_m5_pct", "change_h1_pct",
    "price_usd", "buys", "sells", "buyers", "sellers", "buy_sell_ratio",
    "smart_money_count", "kol_count", "rug_ratio", "bundler_rate", "holder_count",
]
CATEGORICAL_COLUMNS = ["strategy", "source", "flow_window"]
REQUIRED_COLUMNS = FEATURE_COLUMNS + CATEGORICAL_COLUMNS
SCHEMA_VERSION = 2

def validate_features(features: dict) -> dict:
    missing = [k for k in REQUIRED_COLUMNS if k not in features]
    if missing:
        raise ValueError("Missing decision-time features: " + ", ".join(missing))
    clean = {}
    for key in FEATURE_COLUMNS:
        value = features[key]
        if value is None:
            clean[key] = None
        elif isinstance(value, bool):
            clean[key] = int(value)
        else:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"{key} must be finite or None")
            clean[key] = number
    for key in CATEGORICAL_COLUMNS:
        clean[key] = str(features[key]).strip()
        if not clean[key]:
            raise ValueError(f"{key} cannot be empty")
    return clean
