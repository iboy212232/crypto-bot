"""Strategy Contract — common manifest + signal format (Stage: Etap 1).

This module defines the unified, versioned contract that every strategy
(arm) must expose so that Strategy Intelligence can compare, rank, select
and adapt strategies on equal footing.  It is DECLARATIVE ONLY: it never
executes trades, changes sizing or risk limits.

Strategy Manifest  — describes a strategy (id, version, status, type,
parameters with allowed ranges, requirements, risk profile, horizon, ...).
Strategy Signal    — the output of a strategy for one asset/market at one
moment (direction, confidence, reasons, levels, recommended risk, snapshot id).
"""

# Spis treści (główne elementy):
# - StrategyStatus
# - SignalDirection
# - ParamSpec
# - StrategyManifest
# - StrategySignal
# - registry helpers
# - default_manifests

import json
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

STRATEGY_STATUSES = ("active", "candidate", "paused", "disabled", "retired")
SIGNAL_DIRECTIONS = ("BUY", "SELL", "HOLD", "NO_SIGNAL")

DEFAULT_CODE_VERSION = 1
DEFAULT_CONFIG_VERSION = 1


class StrategyStatus:
    ACTIVE = "active"
    CANDIDATE = "candidate"
    PAUSED = "paused"
    DISABLED = "disabled"
    RETIRED = "retired"
    ALL = STRATEGY_STATUSES


class SignalDirection:
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"
    NO_SIGNAL = "NO_SIGNAL"
    ALL = SIGNAL_DIRECTIONS


@dataclass
class ParamSpec:
    """Specification of one tunable strategy parameter."""
    name: str
    default: Any = None
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    validation: str = ""
    description: str = ""

    def validate_value(self, value):
        v = value
        try:
            v = float(v)
        except (TypeError, ValueError):
            return False, f"{self.name}: not a number"
        if self.min is not None and v < float(self.min):
            return False, f"{self.name}: {v} < min {self.min}"
        if self.max is not None and v > float(self.max):
            return False, f"{self.name}: {v} > max {self.max}"
        if self.step is not None and self.step > 0:
            try:
                import math
                # check divisibility within tolerance
                base = v - (self.min if self.min is not None else 0.0)
                if abs(base % self.step) > 1e-9 and abs(base % self.step - self.step) > 1e-9:
                    return False, f"{self.name}: {v} not multiple of step {self.step}"
            except Exception:
                pass
        return True, "ok"

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        d = dict(d or {})
        return cls(
            name=str(d.get("name")),
            default=d.get("default"),
            min=d.get("min"),
            max=d.get("max"),
            step=d.get("step"),
            validation=str(d.get("validation", "")),
            description=str(d.get("description", "")),
        )


@dataclass
class StrategyManifest:
    """Immutable-ish description of one strategy (arm)."""
    strategy_id: str
    version: int = 1
    status: str = "active"
    strategy_type: str = ""
    description: str = ""
    supported_markets: List[str] = field(default_factory=lambda: ["solana_memecoin"])
    required_features: List[str] = field(default_factory=list)
    entry_conditions: List[str] = field(default_factory=list)
    exit_conditions: List[str] = field(default_factory=list)
    params: Dict[str, Any] = field(default_factory=dict)
    param_specs: List[ParamSpec] = field(default_factory=list)
    min_liquidity_usd: float = 0.0
    risk_profile: str = "medium"
    signal_horizon_min: int = 15
    code_version: int = DEFAULT_CODE_VERSION
    config_version: int = DEFAULT_CONFIG_VERSION
    last_validated_at: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.status not in STRATEGY_STATUSES:
            raise ValueError(f"invalid status: {self.status}")
        if not self.strategy_id or not str(self.strategy_id).strip():
            raise ValueError("strategy_id is required")
        try:
            self.version = int(self.version)
        except (TypeError, ValueError):
            self.version = 1

    def validate(self):
        errors = []
        if self.status not in STRATEGY_STATUSES:
            errors.append(f"invalid status {self.status}")
        # params must satisfy specs
        for spec in self.param_specs:
            if spec.name in self.params:
                ok, msg = spec.validate_value(self.params[spec.name])
                if not ok:
                    errors.append(msg)
        # range coverage: all params should have a spec (soft)
        return (len(errors) == 0, errors)

    def bump_version(self, reason=None):
        self.version = int(self.version) + 1
        if reason is not None:
            self.metadata = dict(self.metadata or {})
            self.metadata["last_bump_reason"] = str(reason)
        return self.version

    def to_dict(self):
        d = asdict(self)
        d["param_specs"] = [s.to_dict() if isinstance(s, ParamSpec) else s for s in self.param_specs]
        return d

    @classmethod
    def from_dict(cls, d):
        d = dict(d or {})
        specs = [ParamSpec.from_dict(s) if isinstance(s, dict) else s for s in (d.get("param_specs") or [])]
        return cls(
            strategy_id=str(d.get("strategy_id")),
            version=d.get("version", 1),
            status=str(d.get("status", "active")),
            strategy_type=str(d.get("strategy_type", "")),
            description=str(d.get("description", "")),
            supported_markets=list(d.get("supported_markets") or []),
            required_features=list(d.get("required_features") or []),
            entry_conditions=list(d.get("entry_conditions") or []),
            exit_conditions=list(d.get("exit_conditions") or []),
            params=dict(d.get("params") or {}),
            param_specs=specs,
            min_liquidity_usd=float(d.get("min_liquidity_usd", 0.0) or 0.0),
            risk_profile=str(d.get("risk_profile", "medium")),
            signal_horizon_min=int(d.get("signal_horizon_min", 15) or 15),
            code_version=int(d.get("code_version", DEFAULT_CODE_VERSION) or DEFAULT_CODE_VERSION),
            config_version=int(d.get("config_version", DEFAULT_CONFIG_VERSION) or DEFAULT_CONFIG_VERSION),
            last_validated_at=d.get("last_validated_at"),
            metadata=dict(d.get("metadata") or {}),
        )

    def to_json(self):
        return json.dumps(self.to_dict(), default=str, sort_keys=True)

    @classmethod
    def from_json(cls, s):
        return cls.from_dict(json.loads(s))


@dataclass
class StrategySignal:
    """Output of one strategy for one asset at one moment."""
    strategy_id: str
    version: int = 1
    asset: str = ""          # pool address or mint or name
    mint: Optional[str] = None
    pool: Optional[str] = None
    direction: str = "NO_SIGNAL"
    timestamp: float = 0.0
    expires_at: Optional[float] = None
    confidence: Optional[float] = None
    reasons: List[str] = field(default_factory=list)
    reason_codes: List[str] = field(default_factory=list)
    entry_levels: Dict[str, Any] = field(default_factory=dict)
    exit_levels: Dict[str, Any] = field(default_factory=dict)
    recommended_risk: Optional[float] = None
    snapshot_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.direction not in SIGNAL_DIRECTIONS:
            raise ValueError(f"invalid direction: {self.direction}")
        if self.timestamp is None or self.timestamp == 0:
            self.timestamp = time.time()
        try:
            self.version = int(self.version)
        except (TypeError, ValueError):
            self.version = 1

    def is_expired(self, now=None):
        if self.expires_at is None:
            return False
        now = time.time() if now is None else float(now)
        return now > float(self.expires_at)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        d = dict(d or {})
        return cls(
            strategy_id=str(d.get("strategy_id")),
            version=d.get("version", 1),
            asset=str(d.get("asset", "")),
            mint=d.get("mint"),
            pool=d.get("pool"),
            direction=str(d.get("direction", "NO_SIGNAL")),
            timestamp=float(d.get("timestamp", time.time()) or time.time()),
            expires_at=d.get("expires_at"),
            confidence=d.get("confidence"),
            reasons=list(d.get("reasons") or []),
            reason_codes=list(d.get("reason_codes") or []),
            entry_levels=dict(d.get("entry_levels") or {}),
            exit_levels=dict(d.get("exit_levels") or {}),
            recommended_risk=d.get("recommended_risk"),
            snapshot_id=d.get("snapshot_id"),
            metadata=dict(d.get("metadata") or {}),
        )

    def to_json(self):
        return json.dumps(self.to_dict(), default=str, sort_keys=True)

    @classmethod
    def from_json(cls, s):
        return cls.from_dict(json.loads(s))


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

STRATEGY_REGISTRY: Dict[str, StrategyManifest] = {}


def register_manifest(manifest):
    if not isinstance(manifest, StrategyManifest):
        manifest = StrategyManifest.from_dict(manifest)
    STRATEGY_REGISTRY[str(manifest.strategy_id)] = manifest
    return manifest


def get_manifest(strategy_id):
    return STRATEGY_REGISTRY.get(str(strategy_id))


def list_manifests():
    return list(STRATEGY_REGISTRY.values())


def active_manifests():
    return [m for m in STRATEGY_REGISTRY.values() if m.status == "active"]


def manifests_for_market(market):
    out = []
    for m in STRATEGY_REGISTRY.values():
        if market in (m.supported_markets or []) or not m.supported_markets:
            out.append(m)
    return out


def clear_registry():
    STRATEGY_REGISTRY.clear()


def manifest_version(strategy_id):
    m = get_manifest(strategy_id)
    return m.version if m is not None else None


# ---------------------------------------------------------------------------
# Default manifests from ARMS
# ---------------------------------------------------------------------------

def _default_param_specs_for_arm(arm, c):
    specs = []
    # common
    specs.append(ParamSpec(name="tp", default=c.get("tp"), min=0.01, max=1.0, step=0.01,
                          validation="0.01..1.0", description="take profit"))
    specs.append(ParamSpec(name="sl", default=c.get("sl"), min=0.01, max=1.0, step=0.01,
                          validation="0.01..1.0", description="stop loss"))
    specs.append(ParamSpec(name="trail", default=c.get("trail"), min=0.01, max=1.0, step=0.01,
                          validation="0.01..1.0", description="trailing"))
    specs.append(ParamSpec(name="max_min", default=c.get("max_min"), min=1, max=60, step=1,
                          validation="1..60", description="max holding minutes"))
    if c.get("kind") == "momentum":
        specs.append(ParamSpec(name="m5", default=c.get("m5"), min=-100, max=100, step=1,
                              validation="-100..100", description="m5 change threshold"))
        specs.append(ParamSpec(name="h1", default=c.get("h1"), min=-100, max=100, step=1,
                              validation="-100..100", description="h1 change threshold"))
    elif c.get("kind") == "dip":
        specs.append(ParamSpec(name="m5", default=c.get("m5"), min=-100, max=100, step=1,
                              validation="-100..100", description="m5 change threshold"))
        specs.append(ParamSpec(name="h1", default=c.get("h1"), min=-100, max=100, step=1,
                              validation="-100..100", description="h1 change threshold"))
    elif c.get("kind") == "flow":
        specs.append(ParamSpec(name="ratio", default=c.get("ratio"), min=0.1, max=10, step=0.1,
                              validation="0.1..10", description="buy/sell ratio threshold"))
        specs.append(ParamSpec(name="buyers", default=c.get("buyers"), min=1, max=1000, step=1,
                              validation="1..1000", description="min buyers"))
    return specs


def default_manifests():
    """Build manifests for the 4 built-in arms (lazy import of ARMS)."""
    try:
        import dex_bot as _db
        arms = getattr(_db, "ARMS", {}) or {}
    except Exception:
        arms = {}
    out = []
    for arm_id, c in arms.items():
        c = dict(c or {})
        manifest = StrategyManifest(
            strategy_id=str(arm_id),
            version=1,
            status="active",
            strategy_type=str(c.get("kind", "unknown")),
            description=f"Built-in arm {arm_id}",
            supported_markets=["solana_memecoin"],
            required_features=["liquidity_usd", "token_age_min", "change_m5_pct", "change_h1_pct",
                               "buys", "sells", "buyers"],
            entry_conditions=[f"entry_signal({c})"],
            exit_conditions=["target", "stop", "trailing", "time", "liq-collapse"],
            params=dict(c),
            param_specs=_default_param_specs_for_arm(arm_id, c),
            min_liquidity_usd=15000.0,
            risk_profile="medium",
            signal_horizon_min=int(c.get("max_min", 15) or 15),
            code_version=1,
            config_version=1,
            metadata={"source": "dex_bot.ARMS"},
        )
        out.append(manifest)
    return out


def load_default_manifests(register=True):
    manifests = default_manifests()
    if register:
        for m in manifests:
            register_manifest(m)
    return manifests


__all__ = [
    "StrategyStatus", "SignalDirection",
    "ParamSpec", "StrategyManifest", "StrategySignal",
    "STRATEGY_STATUSES", "SIGNAL_DIRECTIONS",
    "register_manifest", "get_manifest", "list_manifests", "active_manifests",
    "manifests_for_market", "clear_registry", "manifest_version",
    "default_manifests", "load_default_manifests",
]
