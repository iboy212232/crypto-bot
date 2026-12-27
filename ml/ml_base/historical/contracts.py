"""Versioned data contracts for Historical Meme Market Data Engine (Stage 1)."""

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import json

SCHEMA_VERSION = 1
CONTRACT_VERSION = 3  # STAGE 4.2.1: explicit protocol scope on coverage intervals


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


@dataclass
class SourceDescriptor:
    source_id: str
    source_name: str
    source_type: str  # archive/api/other
    dataset_types: List[str] = field(default_factory=list)
    access_tier: str = "unknown"  # free/paid/unknown
    license: Optional[str] = None
    attribution_required: Optional[bool] = None
    documentation_url: Optional[str] = None
    adapter_version: str = "0.1.0"
    notes: Optional[str] = None

    def to_dict(self):
        return asdict(self)


@dataclass
class ImportRequest:
    source_id: str
    dataset_type: str
    start: str  # ISO UTC
    end: str    # ISO UTC
    filters: Dict[str, Any] = field(default_factory=dict)
    max_partitions: int = 1
    max_records: int = 100
    max_bytes: int = 10_000_000
    dry_run: bool = True
    sample: bool = False
    allow_network: bool = False
    max_requests: int = 5
    target_dir: Optional[str] = None

    def validate(self):
        errors = []
        try:
            s = datetime.fromisoformat(self.start.replace("Z", "+00:00"))
            e = datetime.fromisoformat(self.end.replace("Z", "+00:00"))
            if s > e:
                errors.append("start must be <= end")
        except (ValueError, TypeError):
            errors.append("invalid start/end datetime")
        if self.max_partitions <= 0:
            errors.append("max_partitions must be > 0")
        if self.max_records <= 0:
            errors.append("max_records must be > 0")
        if self.max_bytes <= 0:
            errors.append("max_bytes must be > 0")
        if self.max_requests <= 0:
            errors.append("max_requests must be > 0")
        if self.sample and self.max_records > 1000:
            errors.append("sample mode max_records > 1000")
        return (len(errors) == 0, errors)


@dataclass
class NormalizedRecord:
    record_id: str
    source_id: str
    dataset_type: str
    source_record_id: Optional[str] = None
    event_time: Optional[str] = None
    slot: Optional[int] = None
    signature: Optional[str] = None
    mint: Optional[str] = None
    pool_address: Optional[str] = None
    payload: Dict[str, Any] = field(default_factory=dict)
    ingested_at: str = field(default_factory=_utc_now)
    schema_version: int = SCHEMA_VERSION
    raw_partition: Optional[str] = None
    quality_flags: List[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


@dataclass
class ImportResult:
    status: str
    source_id: str
    dataset_type: str
    requested_range: str
    records_seen: int = 0
    records_written: int = 0
    partitions_seen: int = 0
    bytes_downloaded: int = 0
    checksum: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    errors: List[str] = field(default_factory=list)
    coverage_notes: Optional[str] = None
    manifest_id: Optional[str] = None

    def to_dict(self):
        return asdict(self)


IMPORT_STATUSES = (
    "SUCCESS", "PARTIAL", "NO_DATA", "DRY_RUN", "RATE_LIMITED",
    "UNAVAILABLE_REQUIRES_PAID_ACCESS", "SOURCE_ERROR", "CANCELLED",
)


# ---------------------------------------------------------------------------
# Source coverage intervals (Stage 4.2)
# ---------------------------------------------------------------------------

COVERAGE_STATUSES = ("CONFIRMED", "PARTIAL", "GAP", "MISSING", "UNKNOWN")


@dataclass
class SourceCoverageInterval:
    """One observed coverage interval for one source.

    Time convention: ``[start_time, end_time)``. Minute buckets are counted when
    they overlap this half-open interval; an interval ending exactly at the
    window end therefore covers minutes up to (but not including) that end.
    ``protocols`` declares which protocols/markets this interval actually
    observes; an empty list means the scope is unknown, never "all protocols".
    """

    source_id: str
    start_time: str
    end_time: str
    status: str = "CONFIRMED"
    import_id: Optional[str] = None
    partition_id: Optional[str] = None
    record_count: Optional[int] = None
    provenance: Dict[str, Any] = field(default_factory=dict)
    protocols: List[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)

    def validate(self):
        errors = []
        from .time_utils import parse_utc as _pu
        ss = _pu(self.start_time)
        ee = _pu(self.end_time)
        if ss is None:
            errors.append("invalid start_time")
        if ee is None:
            errors.append("invalid end_time")
        if ss is not None and ee is not None and ss > ee:
            errors.append("start_time must be <= end_time")
        if self.status not in COVERAGE_STATUSES:
            errors.append(f"unknown coverage status: {self.status}")
        if not self.source_id:
            errors.append("source_id required")
        return (len(errors) == 0, errors)
