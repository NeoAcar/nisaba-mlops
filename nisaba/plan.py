"""Watering plan: which row needs water, and by when, over the next 48 hours.

It puts the row forecasts in the order a grower works in: a deadline per row and the last cool hours (early morning
or evening) before it. It never says how much to water.

Rain is shown but never moves a deadline. In the archived forecasts for this field, a forecast of 10 mm or more was
followed by wetter soil in only 2 of 5 spells (scripts/check_rain_forecast.py), so "skip it, rain is coming" would be bad
advice.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from . import clock, weather
from .errors import NisabaError

RAIN_MM = 10.0
COOL_HOURS = ((5, 9, "morning"), (17, 20, "evening"))  # field time: less water is lost to the sun


def last_cool_window(now: datetime, deadline: datetime) -> dict | None:
    """The last cool window that starts before the deadline and is not over yet; None if there is none."""
    found = None
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= deadline:
        for start_h, end_h, part in COOL_HOURS:
            start, end = max(now, day + timedelta(hours=start_h)), min(deadline, day + timedelta(hours=end_h))
            if end - start >= timedelta(hours=1):  # an hour is the least that is worth planning for
                found = {"part": part, "start": clock.iso(start), "end": clock.iso(end)}
        day += timedelta(days=1)
    return found


def expected_rain(conn: sqlite3.Connection, as_of: datetime, hours: int = 48) -> dict | None:
    """Forecast rain in the plan's period, if it is enough to matter."""
    try:
        hourly = weather.forecast(conn, as_of, hours)["hourly"]
    except NisabaError:
        return None
    total = sum(h["precipitation_mm"] or 0 for h in hourly)
    if total < RAIN_MM:
        return None
    starts = next(h["time"] for h in hourly if (h["precipitation_mm"] or 0) >= 0.5)
    return {"mm": round(total, 1), "starts": starts}


def watering_plan(conn: sqlite3.Connection, as_of: datetime, forecast: dict | None) -> dict | None:
    """Rows grouped by when they need water. `forecast` is the result of moisture_forecast.forecast_rows."""
    if not forecast:
        return None
    groups: dict[tuple, dict] = {}
    for f in forecast["rows"]:
        likely, earliest = f["below_threshold_at"], f["below_threshold_at_earliest"]
        window = None
        if f["dry_now"]:
            when, by = "now", None
        elif likely:
            by = likely
            window = last_cool_window(as_of, clock.parse_time(likely))
            when = "window" if window else "now"
        elif earliest:
            when, by = "watch", earliest
        else:
            when, by = "fine", None
        key = (when, window["start"] if window else None)
        g = groups.setdefault(key, {"when": when, "window": window, "by": by, "rows": []})
        g["rows"].append(f["row"])
        if by and (g["by"] is None or by < g["by"]):
            g["by"] = by  # the group is due when its first row is
            if window:
                g["window"] = {**window, "end": min(window["end"], g["window"]["end"])}
    order = {"now": 0, "window": 1, "watch": 2, "fine": 3}
    return {"horizon_hours": forecast["horizon_hours"], "rain": expected_rain(conn, as_of, forecast["horizon_hours"]),
            "groups": sorted(groups.values(), key=lambda g: (order[g["when"]], g["by"] or ""))}
