"""Label registry (Stage 4: Feature Engineering + Label Generation).

Central registry of all label definitions, their horizons, required features,
censorship rules and versioning. Mirrors the pattern of feature_registry.py.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional

LABEL_SET_VERSION = "1.0.0"

@dataclass
class LabelDef:
    name: str
    description: str
    horizon: str  # e.g. "1h", "6h", "24h", "7d"
    required_features: List[str]  # feature names needed
    label_type: str  # "binary", "continuous", "censored", etc.
    positive_value: Optional[float] = None
    negative_value: Optional[float] = None
    censorship_rule: str = "END_OBSERVATION"  # when label becomes CENSORED
    quality_rule: str = "VALID"
    implementation_status: str = "NOT_IMPLEMENTED"  # IMPLEMENTED / SOURCE_BLOCKED
    # What source evidence the calculator requires before it may emit a label.
    required_coverage: str = ""
    calculator_version: str = "1.0.0"
    description_ext: str = ""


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
# Pre-registered base labels for meme-coin historical analysis
# ---------------------------------------------------------------------------

# Max-return labels (continuous)

register_label(LabelDef(
    name="max_return_1h",
    description="Maximum return (in percent) over a 1h horizon from snapshot_time.",
    horizon="1h",
    required_features=["price_change_1h", "max_price_1h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Requires reliable USD prices in the 1h window.",
))

register_label(LabelDef(
    name="max_return_6h",
    description="Maximum return (in percent) over a 6h horizon from snapshot_time.",
    horizon="6h",
    required_features=["price_change_6h", "max_price_6h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Requires reliable USD prices in the 6h window.",
))

register_label(LabelDef(
    name="max_return_24h",
    description="Maximum return (in percent) over a 24h horizon from snapshot_time.",
    horizon="24h",
    required_features=["price_change_24h", "max_price_24h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Requires reliable USD prices in the 24h window.",
))

# Binary hit threshold labels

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
    implementation_status="IMPLEMENTED",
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
))

# Drawdown labels (continuous, negative value represents loss)

register_label(LabelDef(
    name="drawdown_6h",
    description="Maximum drawdown (in percent) over a 6h horizon.",
    horizon="6h",
    required_features=["price_change_6h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Drawdown = (running_peak - price) / running_peak, returned as a positive percent of loss.",
))

register_label(LabelDef(
    name="drawdown_24h",
    description="Maximum drawdown over a 24h horizon.",
    horizon="24h",
    required_features=["price_change_24h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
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
    positive_value=1.0,  # inactivity observed (label=1 means inactive)
    negative_value=0.0,  # activity observed (label=0 means active)
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    required_coverage="full confirmed source coverage of the 24h window",
    calculator_version="4.2.1",
    description_ext="Inactivity only marked if completeness_24h indicates sufficient coverage.",
))

# Migration label (using Stage 2 edge data)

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

# Censored label

register_label(LabelDef(
    name="censored",
    description="The observation ended before the horizon elapsed or the data breaks off.",
    horizon="variable",
    required_features=[],
    label_type="censored",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="CENSORED when observation_end_time < snapshot_time + horizon.",
))

# ---------------------------------------------------------------------------

__all__ = [
    "LABEL_REGISTRY",
    "LabelDef",
    "list_labels",
    "get_label",
    "register_label",
]