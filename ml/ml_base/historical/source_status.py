"""Source status / access result helpers."""

from dataclasses import dataclass, asdict
from typing import Optional


@dataclass
class SourceStatus:
    available: bool
    status: str  # ok, unavailable, requires_paid, rate_limited, error
    message: str
    http_status: Optional[int] = None
    retry_after: Optional[float] = None

    def to_dict(self):
        return asdict(self)
