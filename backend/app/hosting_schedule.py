"""Cron schedule helpers for account hosting."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter


def _load_timezone(tz_name: str) -> ZoneInfo:
    if not tz_name or not isinstance(tz_name, str):
        raise ValueError("Invalid hosting timezone: must be a non-empty IANA name")
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid hosting timezone: {tz_name!r}") from exc


def validate_schedule(expr: str, tz_name: str) -> None:
    """Validate the cron expression and IANA timezone name."""
    _load_timezone(tz_name)
    if not isinstance(expr, str) or not expr.strip() or not croniter.is_valid(expr):
        raise ValueError(f"Invalid hosting schedule cron expression: {expr!r}")


def next_occurrence(expr: str, tz_name: str, after: datetime) -> datetime:
    """Return the next schedule occurrence strictly after ``after`` in UTC."""
    validate_schedule(expr, tz_name)
    tz = _load_timezone(tz_name)
    if after.tzinfo is None:
        after = after.replace(tzinfo=timezone.utc)
    local_after = after.astimezone(tz)
    nxt = croniter(expr, local_after).get_next(datetime)
    return nxt.astimezone(timezone.utc)


def to_iso(dt: datetime) -> str:
    """Format a datetime as a UTC ISO 8601 string."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def from_iso(value: str) -> datetime:
    """Parse an ISO 8601 string into a UTC-aware datetime."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid ISO datetime: {value!r}")
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
