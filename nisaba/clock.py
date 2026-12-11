"""Two clocks: wall time and the field's replay clock.

Wall time (UTC) stamps when something was entered, run or logged.
The replay clock is "now" inside the demonstration field: the historical
sensor stream, weather runs and default event times are read relative to it.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import db
from .settings import get_settings

REPLAY_KEY = "replay_now"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def wall_iso() -> str:
    return iso(utc_now())


def iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Refusing to serialise a naive datetime")
    return value.isoformat(timespec="seconds")


def field_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().field_timezone)


def parse_time(value: str | datetime, tz: ZoneInfo | None = None) -> datetime:
    """Parse ISO text; a value without an offset is field-local time."""
    tz = tz or field_tz()
    if isinstance(value, datetime):
        dt = value
    else:
        text = value.strip().replace("Z", "+00:00")
        if len(text) == 10:  # plain date
            text += "T00:00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def parse_date(value: str | date) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value)[:10])


def replay_now(conn: sqlite3.Connection) -> datetime:
    stored = db.kv_get(conn, REPLAY_KEY)
    return parse_time(stored or get_settings().replay_start)


def set_replay_now(conn: sqlite3.Connection, value: str | datetime) -> datetime:
    dt = parse_time(value)
    db.kv_set(conn, REPLAY_KEY, iso(dt), wall_iso())
    return dt


def advance_replay(conn: sqlite3.Connection, hours: float) -> datetime:
    return set_replay_now(conn, replay_now(conn) + timedelta(hours=hours))
