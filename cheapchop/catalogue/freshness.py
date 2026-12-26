from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

Freshness = Literal["fresh", "stale", "expired", "unavailable"]


@lru_cache(maxsize=8)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def local_today(now: datetime, timezone_name: str = "Australia/Sydney") -> date:
    return _aware(now).astimezone(_zone(timezone_name)).date()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def compute_freshness(
    *,
    source_type: str,
    availability: str,
    observed_at: datetime,
    last_checked_at: datetime | None,
    valid_until: date | None,
    now: datetime,
    source_stale_minutes: int | None,
    manual_freshness_days: int = 14,
    timezone_name: str = "Australia/Sydney",
    today: date | None = None,
) -> Freshness:
    """Single source of truth for offer freshness.

    - unavailable stock / missing offer -> unavailable
    - valid_until before today in Sydney -> expired
    - manual offers age from observed_at (or explicit valid_until), never import time
    - automated offers age from last_checked_at using the source window (36 h default)
    """
    tz = _zone(timezone_name)
    now = _aware(now)
    observed_at = _aware(observed_at)
    last_checked_at = _aware(last_checked_at) if last_checked_at is not None else None
    if today is None:
        today = now.astimezone(tz).date()

    if availability == "unavailable":
        return "unavailable"
    if valid_until is not None and today > valid_until:
        return "expired"

    if source_type == "manual":
        observed_local_date = observed_at.astimezone(tz).date()
        end_date = (
            valid_until
            if valid_until is not None
            else observed_local_date + timedelta(days=manual_freshness_days)
        )
        return "fresh" if today <= end_date else "stale"

    window = source_stale_minutes if source_stale_minutes is not None else 36 * 60
    if last_checked_at is None:
        return "stale"
    return "fresh" if now - last_checked_at <= timedelta(minutes=window) else "stale"
