"""Shared UTC time and window parsing helpers for historical features/labels."""

from datetime import datetime, timezone, timedelta
from typing import Optional, Tuple


def parse_utc(value) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            v = float(value)
            if abs(v) > 1e12:
                v = v / 1000.0
            return datetime.fromtimestamp(v, tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    s = str(value).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def window_to_minutes(window) -> Optional[int]:
    if window is None:
        return None
    if isinstance(window, (int, float)) and not isinstance(window, bool):
        try:
            return int(window)
        except (TypeError, ValueError):
            return None
    s = str(window).strip().lower()
    if not s:
        return None
    num = ""
    unit = ""
    for ch in s:
        if ch.isdigit() or ch == ".":
            if unit:
                return None
            num += ch
        else:
            unit += ch
    if not num:
        return None
    try:
        value = float(num)
    except ValueError:
        return None
    unit = unit.strip() or "m"
    multipliers = {
        "s": 1 / 60.0,
        "m": 1,
        "min": 1,
        "mins": 1,
        "minutes": 1,
        "h": 60,
        "hr": 60,
        "hrs": 60,
        "hours": 60,
        "hour": 60,
        "d": 1440,
        "day": 1440,
        "days": 1440,
        "w": 10080,
        "week": 10080,
        "weeks": 10080,
    }
    mult = multipliers.get(unit)
    if mult is None:
        return None
    mins = value * mult
    if mins <= 0:
        return None
    return int(mins)


def window_bounds(snapshot_dt: datetime, window) -> Tuple[Optional[datetime], datetime]:
    mins = window_to_minutes(window)
    if mins is None:
        return None, snapshot_dt
    start = snapshot_dt - timedelta(minutes=mins)
    return start, snapshot_dt
