"""Business-day helpers (Asia/Kolkata default, 03:00 rollover; EC-16)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def parse_cutoff(value: str) -> time:
    """Parse HH:MM cutoff string."""
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def local_now(now_utc: datetime, timezone: str) -> datetime:
    return now_utc.astimezone(ZoneInfo(timezone))


def business_date_for(
    now_utc: datetime,
    *,
    timezone: str = "Asia/Kolkata",
    cutoff: str = "03:00",
) -> date:
    """Return the operating business date for an instant.

    Before the configured local cutoff the previous calendar day is still the
    active business date, so a 00:43 IST revision belongs to the prior night.
    """
    local = local_now(now_utc, timezone)
    business_date = local.date()
    if local.time() < parse_cutoff(cutoff):
        business_date -= timedelta(days=1)
    return business_date
