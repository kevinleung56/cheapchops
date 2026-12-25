from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SYDNEY = ZoneInfo("Australia/Sydney")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def default_promotion_end(fetched_at: datetime, timezone_name: str = "Australia/Sydney") -> date:
    """End of the current/next catalogue week: Tuesday 23:59 in the source timezone."""
    local = ensure_aware(fetched_at).astimezone(ZoneInfo(timezone_name))
    days_ahead = (1 - local.weekday()) % 7  # Tuesday == 1
    return local.date() + timedelta(days=days_ahead)


def local_today(now: datetime | None = None, timezone_name: str = "Australia/Sydney") -> date:
    return ensure_aware(now or utcnow()).astimezone(ZoneInfo(timezone_name)).date()
