"""Quiet hours calculation and IANA timezone utilities (Asia/Kolkata default)."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate_iana_timezone(tz_name: str) -> str:
    """Validate an IANA timezone string cleanly; raise ValueError on invalid names."""
    cleaned = (tz_name or "").strip()
    if not cleaned:
        raise ValueError("Timezone must be a valid IANA timezone name (e.g. Asia/Kolkata).")
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(
            f"Invalid IANA timezone '{cleaned}'. Expected e.g. 'Asia/Kolkata' or 'UTC'."
        ) from exc
    return cleaned


def is_in_quiet_hours(
    *,
    now_utc: datetime,
    quiet_start: time,
    quiet_end: time,
    tz_name: str,
) -> bool:
    """Return True if local wall-clock time at `now_utc` falls within quiet hours."""
    if quiet_start == quiet_end:
        return False
    tz = ZoneInfo(validate_iana_timezone(tz_name))
    local_t = now_utc.astimezone(tz).time().replace(tzinfo=None)
    start_naive = quiet_start.replace(tzinfo=None)
    end_naive = quiet_end.replace(tzinfo=None)
    if start_naive < end_naive:
        return start_naive <= local_t < end_naive
    # Overnight window (e.g. 21:00 to 07:00)
    return local_t >= start_naive or local_t < end_naive


def next_quiet_end_utc(
    *,
    now_utc: datetime,
    quiet_start: time,
    quiet_end: time,
    tz_name: str,
) -> datetime | None:
    """
    If `now_utc` falls inside quiet hours, return the next quiet-hours end instant in UTC.
    Otherwise return None.
    """
    if not is_in_quiet_hours(
        now_utc=now_utc,
        quiet_start=quiet_start,
        quiet_end=quiet_end,
        tz_name=tz_name,
    ):
        return None

    tz = ZoneInfo(validate_iana_timezone(tz_name))
    local_now = now_utc.astimezone(tz)
    end_naive = quiet_end.replace(tzinfo=None)
    candidate_local = datetime.combine(local_now.date(), end_naive, tzinfo=tz)
    if candidate_local <= local_now:
        candidate_local = datetime.combine(
            local_now.date() + timedelta(days=1), end_naive, tzinfo=tz
        )
    return candidate_local.astimezone(UTC)
