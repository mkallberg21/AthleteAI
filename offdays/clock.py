"""What day it is, where the program is.

Every timestamp in the database is UTC, and until now every "day" was the UTC day too. For a club in Tennessee that
means anything done after 6pm lands on tomorrow: a Tuesday evening workout is dated Wednesday, and an athlete who
trains Tuesday evening and Thursday morning is shown a missed day that never happened.

This module is the one place that knows the program's time zone. Timestamps stay UTC; a *day* is the local calendar
day in that zone.

* Python asks `clock.today()` instead of `datetime.now(timezone.utc).date()`, and `clock.day_of(when)` for the day a
  moment belongs to.
* SQL asks `local_day(some_timestamp)` instead of `date(some_timestamp)`, and `local_hour(...)` for the hour. Both are
  registered on every connection by `db.connect`.

The zone comes from OFFDAYS_TIMEZONE (an IANA name such as America/Chicago) and is UTC when unset, so nothing changes
for a deployment that has not chosen one. It is one zone for the whole deployment, not one per program: a second
program in another zone would need this to take a program, and that is the place to add it.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone, tzinfo

from .config import CONFIG

logger = logging.getLogger(__name__)

_zone: tzinfo | None = None
_zone_name = ""


def set_zone(name: str | None) -> tzinfo:
    """Choose the zone by IANA name. An unknown name falls back to UTC, loudly, and never stops the app starting."""
    global _zone, _zone_name
    wanted = (name or "").strip() or "UTC"
    if wanted.upper() == "UTC":
        _zone, _zone_name = timezone.utc, "UTC"
        return _zone
    try:
        from zoneinfo import ZoneInfo

        _zone, _zone_name = ZoneInfo(wanted), wanted
    except Exception:  # noqa: BLE001 - a typo in an env file must not take the service down
        logger.error("OFFDAYS_TIMEZONE=%r is not a time zone this server knows; using UTC", wanted)
        _zone, _zone_name = timezone.utc, "UTC"
    return _zone


def zone() -> tzinfo:
    return _zone if _zone is not None else set_zone(CONFIG.timezone)


def zone_name() -> str:
    zone()
    return _zone_name


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def day_of(when: datetime) -> date:
    """The local calendar day a moment falls on. A time with no zone is taken to be UTC, as everything stored is."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(zone()).date()


def today() -> date:
    return day_of(now_utc())


def _parse(value) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00") if text.endswith("Z") else text)
    except ValueError:
        return None


def sql_local_day(value) -> str | None:
    """`local_day(ts)` in SQL. A value that is already a plain date is returned as it is."""
    if value is None:
        return None
    text = str(value)
    if len(text) == 10:
        return text
    when = _parse(text)
    return day_of(when).isoformat() if when is not None else (text[:10] or None)


def sql_local_hour(value) -> int | None:
    """`local_hour(ts)` in SQL: 0 to 23 on the local clock."""
    when = _parse(value)
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(zone()).hour


def register(conn) -> None:
    """Make local_day() and local_hour() available to SQL on this connection."""
    conn.create_function("local_day", 1, sql_local_day)
    conn.create_function("local_hour", 1, sql_local_hour)
