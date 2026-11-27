"""Feature registry (Etap 4: Feature Engineering + Label Generation).

Central registry of all feature definitions, their types, required sources,
windows, quality rules and versioning. Mirrors the pattern of existing
registries from Etap 2 (discovery.py) and Etap 1 (contracts.py).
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
    description=("Czas od jawnie potwierdzonego TOKEN_MINT do snapshotu. Wymaga "
                 "normalization_status=NORMALIZED, zgodnego mintu oraz pól tożsamości "
                 "event_id/source_id/normalizer_version/schema_version. Bez dowodu: UNKNOWN."),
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
    description="Czas od pierwszego zaobserwowania tokena (niekoniecznie utworzenia) do snapshotu.",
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
    description="Liczba zdarzeń w oknie 1 minuty przed snapshot_time.",
    required_fields=["mint", "event_time"],
    window="1m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_5m",
    unit="count",
    description="Liczba zdarzeń w oknie 5 minut przed snapshot_time.",
    required_fields=["mint", "event_time"],
    window="5m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_15m",
    unit="count",
    description="Liczba zdarzeń w oknie 15 minut przed snapshot_time.",
    required_fields=["mint", "event_time"],
    window="15m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_1h",
    unit="count",
    description="Liczba zdarzeń w oknie 1 godziny przed snapshot_time.",
    required_fields=["mint", "event_time"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_6h",
    unit="count",
    description="Liczba zdarzeń w oknie 6 godzin przed snapshot_time.",
    required_fields=["mint", "event_time"],
    window="6h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume"],
))

register_feature(FeatureDef(
    name="event_count_24h",
    unit="count",
    description="Liczba zdarzeń w oknie 24 godzin przed snapshot_time.",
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
    description="Liczba zdarzeń BUY w oknie 1 minuty.",
    required_fields=["mint", "event_time", "side"],
    window="1m",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["activity", "volume", "side"],
))

register_feature(FeatureDef(
    name="sell_count_1m",
    unit="count",
    description="Liczba zdarzeń SELL w oknie 1 minuty.",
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
    description="Zmiana ceny w oknie 1 godziny kończącym się na snapshot_time.",
    required_fields=["mint", "event_time", "usd_price"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="price_change_6h",
    unit="percent",
    description="Zmiana ceny w oknie 6 godzin kończącym się na snapshot_time.",
    required_fields=["mint", "event_time", "usd_price"],
    window="6h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="price_change_24h",
    unit="percent",
    description="Zmiana ceny w oknie 24 godzin kończącym się na snapshot_time.",
    required_fields=["mint", "event_time", "usd_price"],
    window="24h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="max_price_1h",
    unit="float",
    description="Maksymalna cena obserwowana w oknie 1 godziny.",
    required_fields=["mint", "event_time", "usd_price"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="max_price_6h",
    unit="float",
    description="Maksymalna cena obserwowana w oknie 6 godzin.",
    required_fields=["mint", "event_time", "usd_price"],
    window="6h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["price", "momentum"],
))

register_feature(FeatureDef(
    name="max_price_24h",
    unit="float",
    description="Maksymalna cena obserwowana w oknie 24 godzin.",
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
    description="Ostatnio znana wartość płynności wraz z timestampem i źródłem.",
    required_fields=["mint", "pool_address", "event_time"],
    window=None,
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["liquidity", "market"],
))

register_feature(FeatureDef(
    name="liquidity_change_1h",
    unit="float",
    description="Zmiana płynności w oknie 1 godziny przed snapshot_time.",
    required_fields=["mint", "pool_address", "event_time"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["liquidity", "market"],
))

register_feature(FeatureDef(
    name="active_pools_count",
    unit="count",
    description="Liczba poolów potwierdzonych jako aktywne w snapshot przez wiarygodne lifecycle edges.",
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
    description="Liczba unikalnych walletów aktywnych w oknie 1 godziny.",
    required_fields=["mint", "event_time", "side"],
    window="1h",
    quality_rule="VALID",
    missing_behavior="INSUFFICIENT_DATA",
    tags=["wallets", "concentration"],
))

register_feature(FeatureDef(
    name="hhi_1h",
    unit="float",
    description="Herfindahl-Hirschman Index koncentracji walletów w oknie 1h (0 = idealny, 1 = monopoly).",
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
    description="Procent okna 1h potwierdzony metadanymi pokrycia źródła (0-100), nie przez aktywność eventów.",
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
    description="Liczba minut bez potwierdzonego pokrycia źródła w oknie 1h.",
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
    description="Procent okna 24h potwierdzony metadanymi pokrycia źródła (0-100), nie przez aktywność eventów.",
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
    description="Liczba minut bez potwierdzonego pokrycia źródła w oknie 24h.",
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
    description="Maksymalny zwrot (w procentach) w horyzoncie 1h od snapshot_time.",
    horizon="1h",
    required_features=["price_change_1h", "max_price_1h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Wymaga wiarygodnych cen USD w oknie 1h.",
))

register_label(LabelDef(
    name="max_return_6h",
    description="Maksymalny zwrot (w procentach) w horyzoncie 6h od snapshot_time.",
    horizon="6h",
    required_features=["price_change_6h", "max_price_6h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Wymaga wiarygodnych cen USD w oknie 6h.",
))

register_label(LabelDef(
    name="max_return_24h",
    description="Maksymalny zwrot (w procentach) w horyzoncie 24h od snapshot_time.",
    horizon="24h",
    required_features=["price_change_24h", "max_price_24h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Wymaga wiarygodnych cen USD w oknie 24h.",
))

# Hit threshold labels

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
    description_ext="",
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
    description_ext="",
))

# Drawdown labels

register_label(LabelDef(
    name="drawdown_6h",
    description="Maksymalny drawdown (w procentach) w horyzoncie 6h.",
    horizon="6h",
    required_features=["price_change_6h"],
    label_type="continuous",
    positive_value=None,
    negative_value=None,
    censorship_rule="END_OBSERVATION",
    quality_rule="VALID",
    description_ext="Drawdown = (running_peak - price) / running_peak, dodatni procent straty.",
))

register_label(LabelDef(
    name="drawdown_24h",
    description="Maksymalny drawdown w horyzoncie 24h.",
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
    description="Wymaga potwierdzonego ciągłego dowodu survival (interwał + provenance) oraz pełnego pokrycia źródłowego 24h.",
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
    description_ext="Pojedynczy swap/POOL_CREATE/cytat nie jest dowodem. Bez dowodu: SOURCE_BLOCKED/CENSORED, nigdy POSITIVE.",
))

# Inactivity label

register_label(LabelDef(
    name="inactivity_24h",
    description="Brak zdarzeń w pełnym oknie 24h przy wystarczającej obserwowalności.",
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
    description="Potwierdzona relacja migracji w horyzoncie 24h; INFERRED/pozbawione provenance lub znacznika czasu nie są akceptowane.",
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
    description_ext="Negatyw wymaga jawnie zadeklarowanego zakresu protokołów i pełnego pokrycia każdego z nich.",
))

# Censored label - when observation ends before horizon

register_label(LabelDef(
    name="censored",
    description="Obserwacja zakończyła się przed upływem horyzontu lub dane urywają się.",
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
    "FeatureRegistry",
    "list_features",
    "get_feature",
    "register_feature",
    "LABEL_REGISTRY",
    "LabelDef",
    "LabelRegistry",
    "list_labels",
    "get_label",
    "register_label",
]