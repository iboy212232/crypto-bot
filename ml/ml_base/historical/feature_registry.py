"""Feature registry (Stage 4: Feature Engineering + Label Generation).

Central registry of all feature definitions, their types, required sources,
windows, quality rules and versioning. Mirrors the pattern of existing
registries from Stage 2 (discovery.py) and Stage 1 (contracts.py).
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

FEATURE_SET_VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# Feature definitions: name, unit, default window, required source fields,
# quality rule, description
# ---------------------------------------------------------------------------

@dataclass
class FeatureDef:
    name: str
    unit: str
    description: str
    required_fields: List[str]  # fields from CanonicalEvent needed
    window: Optional[str] = None  # e.g. "1h", "5m", "24h", None = point-in-time
    quality_rule: str = "VALID"  # min quality needed for this feature to be VALID
    missing_behavior: str = "INSUFFICIENT_DATA"  # what to return if fields missing
    tags: List[str] = field(default_factory=list)
    implementation_status: str = "NOT_IMPLEMENTED"  # IMPLEMENTED / SOURCE_BLOCKED / NOT_IMPLEMENTED


FEATURE_REGISTRY: Dict[str, FeatureDef] = {}


def register_feature(definition: FeatureDef) -> None:
    """Register a new feature definition."""
    FEATURE_REGISTRY[definition.name] = definition


def get_feature(name: str) -> Optional[FeatureDef]:
    """Get a feature definition by name."""
    return FEATURE_REGISTRY.get(name)


def list_features() -> Dict[str, FeatureDef]:
    """Return all registered feature definitions."""
    return dict(FEATURE_REGISTRY)


# ---------------------------------------------------------------------------
# Pre-register base features for meme-coin historical analysis
# ---------------------------------------------------------------------------

# --- Token age features ---

register_feature(FeatureDef(
    name="token_age",
    unit="seconds",
    description=("Time from an explicitly confirmed TOKEN_MINT to the snapshot. Requires "
                 "normalization_status=NORMALIZED, a matching mint and identity fields "
                 "event_id/source_id/normalizer_version/schema_version. Without proof: UNKNOWN."),
    required_fields=["mint", "event_time", "event_type", "event_id", "source_id",
                     "normalization_status", "normalizer_version", "schema_version"],
    window=None,
    quality_rule="VALID",
    missing_behavior="UNKNOWN",
    tags=["token", "age"],
    implementation_status="IMPLEMENTED",
))

register_feature(FeatureDef(
    name="time_since_first_observed",
    unit="seconds",
    description="Time from the first observation of the token (not necessarily its creation) to the snapshot.",
    required_fields=["mint", "event_time"],
    window=None,
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["token", "age"],
))

# --- Activity features ---

register_feature(FeatureDef(
    name="event_count_1m",
    unit="count",
    description="Number of events in the 1 minute window before the snapshot_time.",
    required_fields=["mint", "event_time"],
    window="1m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_5m",
    unit="count",
    description="Number of events in the 5 minute window before the snapshot_time.",
    required_fields=["mint", "event_time"],
    window="5m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_15m",
    unit="count",
    description="Number of events in the 15 minute window before the snapshot_time.",
    required_fields=["mint", "event_time"],
    window="15m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_1h",
    unit="count",
    description="Number of events in the 1 hour window before the snapshot_time.",
    required_fields=["mint", "event_time"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_6h",
    unit="count",
    description="Number of events in the 6 hour window before the snapshot_time.",
    required_fields=["mint", "event_time"],
    window="6h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_24h",
    unit="count",
    description="Number of events in the 24 hour window before the snapshot_time.",
    required_fields=["mint", "event_time"],
    window="24h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

# --- Swap-specific activity (when side is known) ---

register_feature(FeatureDef(
    name="buy_count_1m",
    unit="count",
    description="Number of BUY events in the 1 minute window.",
    required_fields=["mint", "event_time", "side"],
    window="1m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume", "side"],
))

register_feature(FeatureDef(
    name="sell_count_1m",
    unit="count",
    description="Number of SELL events in the 1 minute window.",
    required_fields=["mint", "event_time", "side"],
    window="1m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume", "side"],
))

# --- Price features (when price data available) ---

register_feature(FeatureDef(
    name="price_change_1h",
    unit="percent",
    description="Price change in the 1 hour window ending at the snapshot_time.",
    required_fields=["mint", "event_time", "usd_price"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="price_change_6h",
    unit="percent",
    description="Price change in the 6 hour window ending at the snapshot_time.",
    required_fields=["mint", "event_time", "usd_price"],
    window="6h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="price_change_24h",
    unit="percent",
    description="Price change in the 24 hour window ending at the snapshot_time.",
    required_fields=["mint", "event_time", "usd_price"],
    window="24h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="max_price_1h",
    unit="float",
    description="The maximum price observed in the 1 hour window.",
    required_fields=["mint", "event_time", "usd_price"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="max_price_6h",
    unit="float",
    description="The maximum price observed in the 6 hour window.",
    required_fields=["mint", "event_time", "usd_price"],
    window="6h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="max_price_24h",
    unit="float",
    description="The maximum price observed in the 24 hour window.",
    required_fields=["mint", "event_time", "usd_price"],
    window="24h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

# --- Liquidity features ---

register_feature(FeatureDef(
    name="liquidity_last_observed",
    unit="float",
    description="The last known liquidity value with a timestamp and source.",
    required_fields=["mint", "pool_address", "event_time"],
    window=None,
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["liquidity", "market"],
))

register_feature(FeatureDef(
    name="liquidity_change_1h",
    unit="float",
    description="Liquidity change in the 1 hour window before the snapshot_time.",
    required_fields=["mint", "pool_address", "event_time"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["liquidity", "market"],
))

register_feature(FeatureDef(
    name="active_pools_count",
    unit="count",
    description="Number of pools confirmed as active in the snapshot by reliable lifecycle edges.",
    required_fields=["mint", "pool_address", "lifecycle_edges"],
    window=None,
    quality_rule="VALID",
    missing_behavior="UNKNOWN",
    tags=["liquidity", "market"],
    implementation_status="IMPLEMENTED",
))

# --- Wallet/concentration features (when wallet data available) ---

register_feature(FeatureDef(
    name="unique_wallets_1h",
    unit="count",
    description="Number of unique wallets active in the 1 hour window.",
    required_fields=["mint", "event_time", "side"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["wallets", "concentration"],
))

register_feature(FeatureDef(
    name="hhi_1h",
    unit="float",
    description="Herfindahl-Hirschman Index of wallet concentration in the 1h window (0 = perfect, 1 = monopoly).",
    required_fields=["mint", "event_time", "side"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["wallets", "concentration"],
))

# --- Data quality features ---

register_feature(FeatureDef(
    name="completeness_1h",
    unit="percent",
    description="Percentage of the 1h window confirmed by source coverage metadata (0-100), not by event activity.",
    required_fields=["mint", "source_coverage"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="UNKNOWN",
    tags=["quality", "coverage"],
    implementation_status="IMPLEMENTED",
))

register_feature(FeatureDef(
    name="missing_intervals_1h",
    unit="count",
    description="Number of minutes without confirmed source coverage in the 1h window.",
    required_fields=["mint", "source_coverage"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="UNKNOWN",
    tags=["quality", "coverage"],
    implementation_status="IMPLEMENTED",
))

register_feature(FeatureDef(
    name="completeness_24h",
    unit="percent",
    description="Percentage of the 24h window confirmed by source coverage metadata (0-100), not by event activity.",
    required_fields=["mint", "source_coverage"],
    window="24h",
    quality_rule="VALID",
    missing_behavior="UNKNOWN",
    tags=["quality", "coverage"],
    implementation_status="IMPLEMENTED",
))

register_feature(FeatureDef(
    name="missing_intervals_24h",
    unit="count",
    description="Number of minutes without confirmed source coverage in the 24h window.",
    required_fields=["mint", "source_coverage"],
    window="24h",
    quality_rule="VALID",
    missing_behavior="UNKNOWN",
    tags=["quality", "coverage"],
    implementation_status="IMPLEMENTED",
))

# ---------------------------------------------------------------------------
# Label registry definitions
# ---------------------------------------------------------------------------

@dataclass
class LabelDef:
    name: str
    description: str
    horizon: str  # e.g. "1h", "6h", "24h", "7d"
    required_features: List[str]  # feature names needed
    label_type: str  # "binary", "continuous", "censored", etc.
    positive_value: Optional[float] = None  # e.g. +0.5 for +50%
    negative_value: Optional[float] = None
    censorship_rule: str = "END_OBSERVATION"  # when label becomes CENSORED
    quality_rule: str = "VALID"
    description_ext: str = ""
    implementation_status: str = "IMPLEMENTED"
    required_coverage: str = ""
    calculator_version: str = "1.0.0"


LABEL_REGISTRY: Dict[str, LabelDef] = {}


def register_label(definition: LabelDef) -> None:
    """Register a new label definition."""
    LABEL_REGISTRY[definition.name] = definition


def get_label(name: str) -> Optional[LabelDef]:
    """Get a label definition by name."""
    return LABEL_REGISTRY.get(name)


def list_labels() -> Dict[str, LabelDef]:
    """Return all registered label definitions."""
    return dict(LABEL_REGISTRY)


# ---------------------------------------------------------------------------
# Pre-register base labels for meme-coin historical analysis
# ---------------------------------------------------------------------------

# Return/max-return labels (when price data available)

register_label(LabelDef(
    name="max_return_1h",
    description="Maximum return (in percent) over a 1h horizon from snapshot_time.",
    horizon="1h",
    required_features=["price_change_1h", "max_price_1h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Requires reliable USD prices in the 1h window.",
))

register_label(LabelDef(
    name="max_return_6h",
    description="Maximum return (in percent) over a 6h horizon from snapshot_time.",
    horizon="6h",
    required_features=["price_change_6h", "max_price_6h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Requires reliable USD prices in the 6h window.",
))

register_label(LabelDef(
    name="max_return_24h",
    description="Maximum return (in percent) over a 24h horizon from snapshot_time.",
    horizon="24h",
    required_features=["price_change_24h", "max_price_24h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Requires reliable USD prices in the 24h window.",
))

# Hit threshold labels

register_label(LabelDef(
    name="hit_+50pct_1h",
    description="Whether the price reached +50% relative to the base price over a 1h horizon.",
    horizon="1h",
    required_features=["price_change_1h"],
    label_type="binary",
    positive_value=1.0,
    negative_value=0.0,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Base price: the last valid point <= snapshot_time.",
))

register_label(LabelDef(
    name="hit_+50pct_6h",
    description="Whether the price reached +50% over a 6h horizon.",
    horizon="6h",
    required_features=["price_change_6h"],
    label_type="binary",
    positive_value=1.0,
    negative_value=0.0,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="",
))

register_label(LabelDef(
    name="hit_+50pct_24h",
    description="Whether the price reached +50% over a 24h horizon.",
    horizon="24h",
    required_features=["price_change_24h"],
    label_type="binary",
    positive_value=1.0,
    negative_value=0.0,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="",
))

# Drawdown labels

register_label(LabelDef(
    name="drawdown_6h",
    description="Maximum drawdown (in percent) over a 6h horizon.",
    horizon="6h",
    required_features=["price_change_6h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Drawdown = (running_peak - price) / running_peak, a positive percent of loss.",
))

register_label(LabelDef(
    name="drawdown_24h",
    description="Maximum drawdown over a 24h horizon.",
    horizon="24h",
    required_features=["price_change_24h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="",
))

# Survival label

register_label(LabelDef(
    name="survived_24h",
    description="Requires confirmed continuous survival evidence (interval + provenance) and full 24h source coverage.",
    horizon="24h",
    required_features=["event_count_24h", "completeness_24h"],
    label_type="binary",
    positive_value=1.0,
    negative_value=0.0,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="SOURCE_BLOCKED",
    required_coverage="confirmed continuous evidence interval + full confirmed source coverage of (T,T+24h]",
    calculator_version="4.2.1",
    description_ext="A single swap/POOL_CREATE/quote is not proof. Without proof: SOURCE_BLOCKED/CENSORED, never POSITIVE.",
))

# Inactivity label

register_label(LabelDef(
    name="inactivity_24h",
    description="No events in the full 24h window with sufficient observability.",
    horizon="24h",
    required_features=["event_count_24h", "completeness_24h"],
    label_type="binary",
    positive_value=1.0,  # inactivity observed
    negative_value=0.0,  # activity observed
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    required_coverage="full confirmed source coverage of the 24h window",
    calculator_version="4.2.1",
    description_ext="Inactivity only marked if completeness_24h indicates sufficient coverage.",
))

# Migration label

register_label(LabelDef(
    name="migration_observed_24h",
    description="A confirmed migration relation within a 24h horizon; INFERRED/without provenance or a timestamp are not accepted.",
    horizon="24h",
    required_features=["event_count_24h", "completeness_24h"],
    label_type="binary",
    positive_value=1.0,
    negative_value=0.0,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="SOURCE_BLOCKED",
    required_coverage="confirmed edge with provenance and timestamp for POSITIVE; declared protocol_scope fully covered by confirmed intervals for NEGATIVE",
    calculator_version="4.2.1",
    description_ext="A negative requires an explicitly declared protocol scope and full coverage of each of them.",
))

# Censored label - when observation ends before horizon

register_label(LabelDef(
    name="censored",
    description="The observation ended before the horizon elapsed or the data breaks off.",
    horizon="variable",
    required_features=[],  # no features needed, just timing
    label_type="censored",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="CENSORED when observation_end_time < snapshot_time + horizon.",
))

# ---------------------------------------------------------------------------
# Export for CLI and manager access
# ---------------------------------------------------------------------------

__all__ = [
    "FEATURE_REGISTRY",
    "FeatureDef",
    "list_features",
    "get_feature",
    "register_feature",
    "LABEL_REGISTRY",
    "LabelDef",
    "list_labels",
    "get_label",
    "register_label",
]