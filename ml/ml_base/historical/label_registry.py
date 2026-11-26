"""Label registry (Etap 4: Feature Engineering + Label Generation).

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
    description="Maksymalny zwrot (w procentach) w horyzoncie 1h od snapshot_time.",
    horizon="1h",
    required_features=["price_change_1h", "max_price_1h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Wymaga wiarygodnych cen USD w oknie 1h.",
))

register_label(LabelDef(
    name="max_return_6h",
    description="Maksymalny zwrot (w procentach) w horyzoncie 6h od snapshot_time.",
    horizon="6h",
    required_features=["price_change_6h", "max_price_6h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Wymaga wiarygodnych cen USD w oknie 6h.",
))

register_label(LabelDef(
    name="max_return_24h",
    description="Maksymalny zwrot (w procentach) w horyzoncie 24h od snapshot_time.",
    horizon="24h",
    required_features=["price_change_24h", "max_price_24h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Wymaga wiarygodnych cen USD w oknie 24h.",
))

# Binary hit threshold labels

register_label(LabelDef(
    name="hit_+50pct_1h",
    description="Czy cena osiągnęła +50% względem ceny bazowej w horyzoncie 1h.",
    horizon="1h",
    required_features=["price_change_1h"],
    label_type="binary",
    positive_value=1.0,
    negative_value=0.0,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Cena bazowa: ostatni poprawny punkt <= snapshot_time.",
))

register_label(LabelDef(
    name="hit_+50pct_6h",
    description="Czy cena osiągnęła +50% w horyzoncie 6h.",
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
    description="Czy cena osiągnęła +50% w horyzoncie 24h.",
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
    description="Maksymalny drawdown (w procentach) w horyzoncie 6h.",
    horizon="6h",
    required_features=["price_change_6h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Drawdown = (running_peak - price) / running_peak, zwracany jako dodatni procent straty.",
))

register_label(LabelDef(
    name="drawdown_24h",
    description="Maksymalny drawdown w horyzoncie 24h.",
    horizon="24h",
    required_features=["price_change_24h"],
    label_type="continuous",
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
))

# Survival label

register_label(LabelDef(
    name="survived_24h",
    description="Wymaga potwierdzonego dowodu survival; pełny horyzont obserwacji nie jest dowodem.",
    horizon="24h",
    required_features=["event_count_24h"],
    label_type="binary",
    positive_value=1.0,
    negative_value=0.0,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Survival requires sufficient event coverage, not just absence of events.",
))

# Inactivity label

register_label(LabelDef(
    name="inactivity_24h",
    description="Brak zdarzeń w pełnym oknie 24h przy wystarczającej obserwowalności.",
    horizon="24h",
    required_features=["event_count_24h", "completeness_24h"],
    label_type="binary",
    positive_value=1.0,  # inactivity observed (label=1 means inactive)
    negative_value=0.0,  # activity observed (label=0 means active)
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Inactivity only marked if completeness_24h indicates sufficient coverage.",
))

# Migration label (using Etap 2 edge data)

register_label(LabelDef(
    name="migration_observed_24h",
    description="Potwierdzona relacja migracji w horyzoncie 24h; status INFERRED nie jest akceptowany.",
    horizon="24h",
    required_features=["event_count_24h"],
    label_type="binary",
    positive_value=1.0,
    negative_value=0.0,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    implementation_status="IMPLEMENTED",
    description_ext="Must use confirmed token->pool edges from Etap 2, not name-based inference.",
))

# Censored label

register_label(LabelDef(
    name="censored",
    description="Obserwacja zakończyła się przed upływem horyzontu lub dane urywają się.",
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
    "LabelRegistry",
    "list_labels",
    "get_label",
    "register_label",
]