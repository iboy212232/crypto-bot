"""Canonical event normalization (Stage 3 historical)."""

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import hashlib, json

SCHEMA_VERSION = 1
NORMALIZER_VERSION = "1.0.0"

STATUS_NORMALIZED = "NORMALIZED"
STATUS_PARTIAL = "PARTIAL"
STATUS_REJECTED = "REJECTED"
STATUS_DUPLICATE = "DUPLICATE"
STATUS_CONFLICT = "CONFLICT"
STATUS_UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"

KNOWN_EVENT_TYPES = (
    "TOKEN_MINT", "TOKEN_TRANSFER", "SWAP", "POOL_CREATE", "POOL_CLOSE",
    "LIQUIDITY_ADD", "LIQUIDITY_REMOVE", "BONDING_CURVE_ACTIVITY",
    "MIGRATION", "METADATA_UPDATE", "UNKNOWN",
)


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _safe_int(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _parse_time(v):
    # returns (iso_or_none, quality)
    if v is None:
        return None, "missing"
    if isinstance(v, (int, float)):
        # assume unix seconds
        try:
            return datetime.fromtimestamp(v, tz=timezone.utc).isoformat(), "from_unix"
        except (ValueError, OSError, OverflowError):
            return None, "invalid"
    s = str(v).strip()
    if not s:
        return None, "missing"
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat(), "parsed"
    except ValueError:
        return None, "invalid"


@dataclass
class CanonicalEvent:
    event_id: str
    event_type: str
    mint: Optional[str] = None
    signature: Optional[str] = None
    slot: Optional[int] = None
    instruction_index: Optional[int] = None
    inner_instruction_index: Optional[int] = None
    program_id: Optional[str] = None
    pool_address: Optional[str] = None
    event_time: Optional[str] = None
    event_time_quality: str = "unknown"
    observed_at: Optional[str] = None
    ingested_at: str = field(default_factory=_utc_now)
    source_id: Optional[str] = None
    source_ref: Optional[str] = None
    raw_record_ref: Optional[str] = None
    normalization_status: str = STATUS_NORMALIZED
    validation_errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    schema_version: int = SCHEMA_VERSION
    normalizer_version: str = NORMALIZER_VERSION
    amount_raw: Optional[str] = None
    amount_adjusted: Optional[float] = None
    quote_amount: Optional[float] = None
    decimals: Optional[int] = None
    side: Optional[str] = None
    usd_price: Optional[float] = None
    usd_price_source: Optional[str] = None

    def to_dict(self):
        return asdict(self)


def _is_index_record(raw):
    return isinstance(raw, dict) and isinstance(raw.get("files"), list) and "event_type" not in raw


def _stable_event_id(raw, source_id, normalizer_version):
    # deterministic hash of key fields
    key = {
        "source_id": source_id,
        "signature": raw.get("signature"),
        "slot": raw.get("slot"),
        "instruction_index": raw.get("instruction_index"),
        "inner_instruction_index": raw.get("inner_instruction_index"),
        "mint": raw.get("mint"),
        "event_type": raw.get("event_type"),
        "event_time": raw.get("event_time") or raw.get("block_time") or raw.get("timestamp"),
    }
    h = hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()
    return h


def normalize_record(raw, source_id="unknown", normalizer_version=NORMALIZER_VERSION):
    """Normalize a single raw record. Returns (event_or_None, status, errors)."""
    errors = []
    warnings = []

    if not isinstance(raw, dict):
        return None, STATUS_REJECTED, ["raw record must be dict"]

    if _is_index_record(raw):
        return None, STATUS_UNSUPPORTED_FORMAT, ["index/manifest record is not a data record"]

    # format/version detection
    fmt = raw.get("format") or raw.get("record_format")
    if fmt is not None and fmt not in ("solarchive", "pumpdata", "canonical", "generic"):
        return None, STATUS_UNSUPPORTED_FORMAT, [f"unsupported format: {fmt}"]

    event_type = raw.get("event_type") or raw.get("type")
    if not event_type:
        # try to infer from fields
        if raw.get("swap") is True or raw.get("side") in ("BUY", "SELL"):
            event_type = "SWAP"
        elif raw.get("mint") and raw.get("signature") and raw.get("amount") is not None and raw.get("side") is None:
            event_type = "TOKEN_TRANSFER"
        else:
            event_type = "UNKNOWN"
    if event_type not in KNOWN_EVENT_TYPES:
        warnings.append(f"unknown event_type: {event_type}")

    mint = raw.get("mint")
    # validate mint if present
    if mint is not None:
        if not (isinstance(mint, str) and 32 <= len(mint) <= 44):
            errors.append("invalid mint format")
            mint = None

    signature = raw.get("signature")
    slot = _safe_int(raw.get("slot"))
    instruction_index = _safe_int(raw.get("instruction_index"))
    inner = _safe_int(raw.get("inner_instruction_index"))
    program_id = raw.get("program_id")
    pool_address = raw.get("pool_address") or raw.get("pool")

    event_time_raw = raw.get("event_time") or raw.get("block_time") or raw.get("timestamp")
    event_time, time_quality = _parse_time(event_time_raw)
    if event_time is None and event_time_raw is not None:
        errors.append("invalid event_time")
    if event_time is None and event_time_raw is None:
        warnings.append("missing event_time")

    observed_at, _ = _parse_time(raw.get("observed_at"))
    # ingested_at set deterministically below

    amount_raw = raw.get("amount_raw") or raw.get("amount")
    if amount_raw is not None:
        amount_raw = str(amount_raw)
    amount_adjusted = None
    if raw.get("amount_adjusted") is not None:
        try:
            amount_adjusted = float(raw.get("amount_adjusted"))
        except (TypeError, ValueError):
            errors.append("invalid amount_adjusted")
    elif raw.get("amount") is not None and raw.get("decimals") is not None:
        try:
            amount_adjusted = float(raw.get("amount")) / (10 ** int(raw.get("decimals")))
        except (TypeError, ValueError, ZeroDivisionError):
            warnings.append("could not compute amount_adjusted")
    decimals = _safe_int(raw.get("decimals"))
    quote_amount = None
    if raw.get("quote_amount") is not None:
        try:
            quote_amount = float(raw.get("quote_amount"))
        except (TypeError, ValueError):
            warnings.append("invalid quote_amount")
    side = raw.get("side")
    if side is not None:
        side = str(side).upper()
        if side not in ("BUY", "SELL", "UNKNOWN"):
            warnings.append(f"unexpected side: {side}")
    usd_price = None
    if raw.get("usd_price") is not None:
        try:
            usd_price = float(raw.get("usd_price"))
        except (TypeError, ValueError):
            warnings.append("invalid usd_price")
    usd_price_source = raw.get("usd_price_source")

    status = STATUS_NORMALIZED
    if errors:
        status = STATUS_REJECTED
    elif warnings or amount_adjusted is None and amount_raw is not None:
        # partial if some optional issues
        if warnings:
            status = STATUS_PARTIAL

    if status == STATUS_REJECTED:
        return None, status, errors

    event = CanonicalEvent(
        event_id=_stable_event_id(raw, source_id, normalizer_version),
        event_type=event_type,
        mint=mint,
        signature=signature,
        slot=slot,
        instruction_index=instruction_index,
        inner_instruction_index=inner,
        program_id=program_id,
        pool_address=pool_address,
        event_time=event_time,
        event_time_quality=time_quality,
        observed_at=observed_at,
        source_id=source_id,
        source_ref=raw.get("source_record_id") or raw.get("source_ref"),
        raw_record_ref=raw.get("raw_record_ref"),
        normalization_status=status,
        validation_errors=errors,
        warnings=warnings,
        amount_raw=amount_raw,
        amount_adjusted=amount_adjusted,
        quote_amount=quote_amount,
        decimals=decimals,
        side=side,
        usd_price=usd_price,
        usd_price_source=usd_price_source,
    )
    # Set ingested_at deterministically: use event_time if available,
    # otherwise a fixed epoch-derived timestamp so that repeated normalizations
    # produce identical output (idempotency).
    if event.event_time is not None:
        event.ingested_at = event.event_time
    else:
        event.ingested_at = "1970-01-01T00:00:00+00:00"
    return event, status, errors + warnings


def normalize_batch(records, source_id="unknown", normalizer_version=NORMALIZER_VERSION):
    events = []
    rejected = []
    duplicates = []
    seen_ids = set()
    conflicts = []
    for raw in records or []:
        event, status, errs = normalize_record(raw, source_id=source_id, normalizer_version=normalizer_version)
        if event is None:
            if status == STATUS_UNSUPPORTED_FORMAT:
                rejected.append({"status": status, "errors": errs, "raw": raw})
            else:
                rejected.append({"status": status, "errors": errs, "raw": raw})
            continue
        if event.event_id in seen_ids:
            duplicates.append(event.event_id)
            # mark as duplicate but still include? We'll skip to avoid dup.
            continue
        seen_ids.add(event.event_id)
        events.append(event)
    # conflict detection: same signature+slot with different mint
    by_sig = {}
    for ev in events:
        if ev.signature:
            by_sig.setdefault(ev.signature, []).append(ev)
    for sig, evs in by_sig.items():
        mints = {e.mint for e in evs if e.mint}
        if len(mints) > 1:
            conflicts.append({"signature": sig, "mints": list(mints)})
    return events, {
        "input_count": len(records or []),
        "normalized": len(events),
        "rejected": len(rejected),
        "duplicates": len(duplicates),
        "conflicts": len(conflicts),
        "conflict_details": conflicts,
        "rejected_details": rejected,
    }


def reconstruct_lifecycle(events):
    """Build per-mint timeline and edges from canonical events."""
    by_mint = {}
    for ev in events or []:
        if ev.mint:
            by_mint.setdefault(ev.mint, []).append(ev)
    timelines = {}
    for mint, evs in by_mint.items():
        evs_sorted = sorted(evs, key=lambda e: (e.slot if e.slot is not None else 0, e.event_time or ""))
        timeline = []
        for ev in evs_sorted:
            timeline.append({
                "event_id": ev.event_id,
                "event_type": ev.event_type,
                "event_time": ev.event_time,
                "slot": ev.slot,
                "pool_address": ev.pool_address,
                "status": ev.normalization_status,
            })
        timelines[mint] = timeline
    # edges: token->pool for POOL_CREATE events
    edges = []
    for ev in events or []:
        if ev.event_type == "POOL_CREATE" and ev.mint and ev.pool_address:
            edges.append({
                "edge_type": "token->pool",
                "from_id": ev.mint,
                "to_id": ev.pool_address,
                "status": "CONFIRMED",
                "source": ev.source_id,
                "evidence": [ev.signature] if ev.signature else [],
            })
    return {"timelines": timelines, "edges": edges}


def quality_report(events, rejected_details=None, normalizer_version=NORMALIZER_VERSION):
    by_source = {}
    by_type = {}
    unknown_time = 0
    missing_mint = 0
    missing_pool = 0
    missing_sig = 0
    for ev in events or []:
        by_source[ev.source_id or "unknown"] = by_source.get(ev.source_id or "unknown", 0) + 1
        by_type[ev.event_type] = by_type.get(ev.event_type, 0) + 1
        if ev.event_time is None:
            unknown_time += 1
        if ev.mint is None:
            missing_mint += 1
        if ev.pool_address is None:
            missing_pool += 1
        if ev.signature is None:
            missing_sig += 1
    return {
        "normalizer_version": normalizer_version,
        "schema_version": SCHEMA_VERSION,
        "total_events": len(events or []),
        "by_source": by_source,
        "by_type": by_type,
        "unknown_event_time": unknown_time,
        "missing_mint": missing_mint,
        "missing_pool": missing_pool,
        "missing_signature": missing_sig,
        "rejected_count": len(rejected_details or []),
    }
