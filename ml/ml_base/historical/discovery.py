"""Token Discovery & Protocol Coverage (Stage 2 historical).

Source-neutral, deterministic, idempotent. Registries keyed by stable IDs.
No trading impact. No network by default.
"""

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional
import json, os
from pathlib import Path

SCHEMA_VERSION = 1
RULES_VERSION = 1

CONFIRMED = "CONFIRMED"
PARTIAL = "PARTIAL"
UNKNOWN = "UNKNOWN"
MISSING = "MISSING"
INFERRED = "INFERRED"


@dataclass
class TokenRecord:
    mint: str
    first_seen_at: Optional[str] = None
    first_seen_slot: Optional[int] = None
    first_seen_signature: Optional[str] = None
    token_name: Optional[str] = None
    token_symbol: Optional[str] = None
    decimals: Optional[int] = None
    supply: Optional[str] = None
    launch_protocol: str = "UNKNOWN"
    launch_program_id: Optional[str] = None
    discovery_status: str = UNKNOWN
    confidence: Optional[float] = None
    source_refs: List[str] = field(default_factory=list)
    first_seen_source: Optional[str] = None
    recorded_at: Optional[str] = None
    schema_version: int = SCHEMA_VERSION
    rules_version: int = RULES_VERSION

    def to_dict(self):
        return asdict(self)


@dataclass
class ProtocolRecord:
    protocol_id: str
    protocol_type: str  # launchpad/amm/dex/bonding_curve
    program_id: Optional[str] = None
    verification_status: str = UNKNOWN  # CONFIRMED/PARTIAL/UNKNOWN
    source: Optional[str] = None
    basis: Optional[str] = None
    rules_version: int = RULES_VERSION
    observed_from: Optional[str] = None
    observed_to: Optional[str] = None

    def to_dict(self):
        return asdict(self)


@dataclass
class PoolRecord:
    pool_address: str
    protocol_id: Optional[str] = None
    program_id: Optional[str] = None
    base_mint: Optional[str] = None
    quote_mint: Optional[str] = None
    created_at: Optional[str] = None
    created_slot: Optional[int] = None
    created_signature: Optional[str] = None
    source_refs: List[str] = field(default_factory=list)
    verification_status: str = UNKNOWN

    def to_dict(self):
        return asdict(self)


@dataclass
class Edge:
    edge_type: str  # token->bonding_curve, bonding_curve->pool, token->pool, pool->pool
    from_id: str
    to_id: str
    status: str = UNKNOWN  # CONFIRMED/INFERRED/UNKNOWN
    source: Optional[str] = None
    evidence: List[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


# --- Registries ---

class TokenRegistry:
    def __init__(self):
        self._by_mint = {}

    def add_or_update(self, rec: TokenRecord):
        existing = self._by_mint.get(rec.mint)
        if existing is None:
            self._by_mint[rec.mint] = rec
        else:
            # merge: keep confirmed over unknown, append source_refs
            if rec.discovery_status == CONFIRMED and existing.discovery_status != CONFIRMED:
                self._by_mint[rec.mint] = rec
            else:
                for r in rec.source_refs:
                    if r not in existing.source_refs:
                        existing.source_refs.append(r)
                if existing.first_seen_at is None:
                    existing.first_seen_at = rec.first_seen_at
                if existing.launch_protocol == "UNKNOWN" and rec.launch_protocol != "UNKNOWN":
                    existing.launch_protocol = rec.launch_protocol
                    existing.launch_program_id = rec.launch_program_id
        return self._by_mint[rec.mint]

    def get(self, mint):
        return self._by_mint.get(mint)

    def all(self):
        return list(self._by_mint.values())

    def count(self):
        return len(self._by_mint)


class ProtocolRegistry:
    def __init__(self):
        self._by_id = {}

    def register(self, rec: ProtocolRecord):
        self._by_id[rec.protocol_id] = rec
        return rec

    def get(self, pid):
        return self._by_id.get(pid)

    def all(self):
        return list(self._by_id.values())

    def find_by_program(self, program_id):
        return [p for p in self._by_id.values() if p.program_id == program_id]


class PoolRegistry:
    def __init__(self):
        self._by_addr = {}

    def add_or_update(self, rec: PoolRecord):
        existing = self._by_addr.get(rec.pool_address)
        if existing is None:
            self._by_addr[rec.pool_address] = rec
        else:
            for r in rec.source_refs:
                if r not in existing.source_refs:
                    existing.source_refs.append(r)
            if existing.verification_status != CONFIRMED and rec.verification_status == CONFIRMED:
                existing.verification_status = CONFIRMED
        return self._by_addr[rec.pool_address]

    def get(self, addr):
        return self._by_addr.get(addr)

    def all(self):
        return list(self._by_addr.values())


class EdgeRegistry:
    def __init__(self):
        self._edges = []

    def add(self, edge: Edge):
        # dedup by (edge_type, from_id, to_id)
        for e in self._edges:
            if (e.edge_type, e.from_id, e.to_id) == (edge.edge_type, edge.from_id, edge.to_id):
                # upgrade status if new is more certain
                if edge.status == CONFIRMED and e.status != CONFIRMED:
                    e.status = CONFIRMED
                for ev in edge.evidence:
                    if ev not in e.evidence:
                        e.evidence.append(ev)
                return e
        self._edges.append(edge)
        return edge

    def all(self):
        return list(self._edges)

    def for_node(self, node_id):
        return [e for e in self._edges if e.from_id == node_id or e.to_id == node_id]


# --- Discovery ---

def validate_mint(mint):
    if not mint or not isinstance(mint, str):
        return False
    # Solana base58 mint length roughly 32-44
    if not (32 <= len(mint) <= 44):
        return False
    return True


class DiscoveryEngine:
    def __init__(self, token_registry=None, protocol_registry=None, pool_registry=None, edge_registry=None):
        self.tokens = token_registry or TokenRegistry()
        self.protocols = protocol_registry or ProtocolRegistry()
        self.pools = pool_registry or PoolRegistry()
        self.edges = edge_registry or EdgeRegistry()
        self.rejected = []
        self.unrecognized = []

    def ingest_token_candidate(self, rec: dict):
        mint = rec.get("mint")
        if not validate_mint(mint):
            self.rejected.append({"reason": "invalid_mint", "record": rec})
            return None
        tr = TokenRecord(
            mint=mint,
            first_seen_at=rec.get("first_seen_at"),
            first_seen_slot=rec.get("first_seen_slot"),
            first_seen_signature=rec.get("first_seen_signature"),
            token_name=rec.get("token_name"),
            token_symbol=rec.get("token_symbol"),
            decimals=rec.get("decimals"),
            supply=rec.get("supply"),
            launch_protocol=rec.get("launch_protocol", "UNKNOWN") or "UNKNOWN",
            launch_program_id=rec.get("launch_program_id"),
            discovery_status=rec.get("discovery_status", UNKNOWN) or UNKNOWN,
            confidence=rec.get("confidence"),
            source_refs=list(rec.get("source_refs") or []),
            first_seen_source=rec.get("first_seen_source"),
            recorded_at=rec.get("recorded_at"),
        )
        return self.tokens.add_or_update(tr)

    def ingest_protocol(self, rec: dict):
        pid = rec.get("protocol_id")
        if not pid:
            self.rejected.append({"reason": "missing_protocol_id", "record": rec})
            return None
        pr = ProtocolRecord(
            protocol_id=pid,
            protocol_type=rec.get("protocol_type", "unknown"),
            program_id=rec.get("program_id"),
            verification_status=rec.get("verification_status", UNKNOWN) or UNKNOWN,
            source=rec.get("source"),
            basis=rec.get("basis"),
            observed_from=rec.get("observed_from"),
            observed_to=rec.get("observed_to"),
        )
        return self.protocols.register(pr)

    def ingest_pool(self, rec: dict):
        addr = rec.get("pool_address")
        if not addr:
            self.rejected.append({"reason": "missing_pool_address", "record": rec})
            return None
        pr = PoolRecord(
            pool_address=addr,
            protocol_id=rec.get("protocol_id"),
            program_id=rec.get("program_id"),
            base_mint=rec.get("base_mint"),
            quote_mint=rec.get("quote_mint"),
            created_at=rec.get("created_at"),
            created_slot=rec.get("created_slot"),
            created_signature=rec.get("created_signature"),
            source_refs=list(rec.get("source_refs") or []),
            verification_status=rec.get("verification_status", UNKNOWN) or UNKNOWN,
        )
        return self.pools.add_or_update(pr)

    def add_edge(self, edge_type, from_id, to_id, status=UNKNOWN, source=None, evidence=None):
        return self.edges.add(Edge(edge_type=edge_type, from_id=from_id, to_id=to_id,
                                  status=status, source=source, evidence=list(evidence or [])))

    def classify_protocol(self, program_id):
        # returns protocol_id or None; uses registered protocols
        matches = self.protocols.find_by_program(program_id)
        if not matches:
            self.unrecognized.append(program_id)
            return None
        return matches[0].protocol_id

    def export(self):
        return {
            "schema_version": SCHEMA_VERSION,
            "rules_version": RULES_VERSION,
            "tokens": [t.to_dict() for t in self.tokens.all()],
            "protocols": [p.to_dict() for p in self.protocols.all()],
            "pools": [p.to_dict() for p in self.pools.all()],
            "edges": [e.to_dict() for e in self.edges.all()],
            "rejected": self.rejected,
            "unrecognized_programs": self.unrecognized,
        }


# --- Coverage matrix ---

def build_coverage(records, key_fields=("source", "protocol", "year", "month")):
    """Build coverage matrix from list of discovery records (dicts).

    Each record should have: source, protocol (or None), year, month, data_type, status.
    Returns dict: source -> protocol -> (year,month) -> {status, count}.
    """
    matrix = {}
    for r in records or []:
        source = r.get("source", "unknown")
        protocol = r.get("protocol") or "UNKNOWN"
        year = r.get("year")
        month = r.get("month")
        dtype = r.get("data_type", "unknown")
        status = r.get("status", UNKNOWN)
        matrix.setdefault(source, {}).setdefault(protocol, {}).setdefault((year, month), {"status": status, "count": 0, "data_type": dtype})
        matrix[source][protocol][(year, month)]["count"] += 1
        # upgrade status: CONFIRMED > PARTIAL > UNKNOWN; MISSING stays if no records
    # Convert tuples to strings for JSON
    out = {}
    for s, prots in matrix.items():
        out[s] = {}
        for prot, ym in prots.items():
            out[s][prot] = {}
            for (y, m), v in ym.items():
                out[s][prot][f"{y}-{m}"] = v
    return out


def coverage_summary(matrix):
    total = 0
    by_status = {}
    for s, prots in matrix.items():
        for prot, ym in prots.items():
            for k, v in ym.items():
                total += v.get("count", 0)
                st = v.get("status", UNKNOWN)
                by_status[st] = by_status.get(st, 0) + v.get("count", 0)
    return {"total_records": total, "by_status": by_status}
