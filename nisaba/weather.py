"""Archived weather forecasts (Open-Meteo Single Runs API, ECMWF IFS).

For a replay time T we use the newest model run that would already have been
published at T (run time + publication delay). Realised future weather is
never used as a "forecast". Responses are cached in SQLite and, for offline
demos, can be pre-seeded as JSON files under data/demo/weather/.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import httpx

from . import clock, db
from .errors import InvalidInput, Unavailable
from .settings import get_settings

ENDPOINT = "https://single-runs-api.open-meteo.com/v1/forecast"
VARIABLES = ("temperature_2m", "precipitation", "relative_humidity_2m", "wind_speed_10m")
RUN_HOURS = (0, 12)  # IFS runs with the 10-day horizon
MAX_HORIZON_HOURS = 240
PROVENANCE = ("ECMWF IFS forecast run via Open-Meteo Single Runs API, selected so that the run was "
              "published before the field time; grid-cell value, not an on-site measurement.")


def available_run(as_of: datetime) -> datetime:
    """Newest run (UTC) published by as_of."""
    delay = timedelta(hours=get_settings().weather_publication_delay_hours)
    t = as_of.astimezone(timezone.utc)
    run = t.replace(minute=0, second=0, microsecond=0, hour=max(h for h in RUN_HOURS if h <= t.hour))
    while run + delay > t:
        run -= timedelta(hours=12)
    return run


def _cache_key(model: str, run: datetime, lat: float, lon: float) -> str:
    return f"{model}:{run:%Y-%m-%dT%H}:{lat:.3f}:{lon:.3f}"


def _seed_file(model: str, run: datetime):
    return get_settings().demo_dir / "weather" / f"{model}_{run:%Y%m%dT%H}.json"


def _validate(payload: dict) -> dict:
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict) or "time" not in hourly:
        raise Unavailable(f"Unexpected weather response: {str(payload)[:200]}")
    n = len(hourly["time"])
    for var in VARIABLES:
        if len(hourly.get(var, [])) != n:
            raise Unavailable(f"Weather variable {var} is missing or misaligned")
    return payload


def fetch_run(conn: sqlite3.Connection, run: datetime) -> dict:
    s = get_settings()
    key = _cache_key(s.weather_model, run, s.latitude, s.longitude)
    row = conn.execute("SELECT payload FROM weather_cache WHERE key = ?", (key,)).fetchone()
    if row is not None:
        return {"source": "cache", **json.loads(row["payload"])}
    seed = _seed_file(s.weather_model, run)
    if seed.is_file():
        payload = _validate(json.loads(seed.read_text(encoding="utf-8")))
        source = "seed_file"
    else:
        if s.weather_offline:
            raise Unavailable(f"Weather run {run:%Y-%m-%d %H}Z is not cached and offline mode is on")
        params = {"latitude": s.latitude, "longitude": s.longitude, "hourly": ",".join(VARIABLES),
                  "models": s.weather_model, "run": f"{run:%Y-%m-%dT%H:%M}", "forecast_days": 10,
                  "timezone": "GMT"}
        try:
            response = httpx.get(ENDPOINT, params=params, timeout=20)
        except httpx.HTTPError as exc:
            raise Unavailable(f"Weather service unreachable: {exc}") from exc
        if response.status_code != 200:
            raise Unavailable(f"Weather service returned {response.status_code}: {response.text[:200]}")
        payload = _validate(response.json())
        source = "open-meteo"
    conn.execute(
        "INSERT OR REPLACE INTO weather_cache(key, model, run, latitude, longitude, payload, fetched_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (key, s.weather_model, clock.iso(run), s.latitude, s.longitude, json.dumps(payload), clock.wall_iso()),
    )
    return {"source": source, **payload}


def _hours(payload: dict) -> list[dict]:
    tz = clock.field_tz()
    h = payload["hourly"]
    out = []
    for i, t in enumerate(h["time"]):
        when = datetime.fromisoformat(t).replace(tzinfo=timezone.utc).astimezone(tz)
        out.append({"time": when, "temperature_c": h["temperature_2m"][i], "precipitation_mm": h["precipitation"][i],
                    "relative_humidity_pct": h["relative_humidity_2m"][i], "wind_kmh": h["wind_speed_10m"][i]})
    return out


def forecast(conn: sqlite3.Connection, as_of: datetime, horizon_hours: int = 48) -> dict:
    if not 1 <= int(horizon_hours) <= MAX_HORIZON_HOURS:
        raise InvalidInput(f"horizon_hours must be between 1 and {MAX_HORIZON_HOURS}")
    run = available_run(as_of)
    payload = fetch_run(conn, run)
    end = as_of + timedelta(hours=int(horizon_hours))
    hours = [h for h in _hours(payload) if as_of <= h["time"] <= end]
    temps = [h["temperature_c"] for h in hours if h["temperature_c"] is not None]
    precip = [h["precipitation_mm"] for h in hours if h["precipitation_mm"] is not None]
    return {
        "as_of": clock.iso(as_of),
        "model": get_settings().weather_model,
        "run_utc": clock.iso(run),
        "assumed_published_utc": clock.iso(run + timedelta(hours=get_settings().weather_publication_delay_hours)),
        "fetched_from": payload["source"],
        "location": {"latitude": payload.get("latitude"), "longitude": payload.get("longitude")},
        "summary": {
            "hours": len(hours),
            "temperature_min_c": min(temps) if temps else None,
            "temperature_max_c": max(temps) if temps else None,
            "precipitation_total_mm": round(sum(precip), 2) if precip else None,
            "precipitation_missing_hours": sum(1 for h in hours if h["precipitation_mm"] is None),
        },
        "hourly": [{**h, "time": clock.iso(h["time"])} for h in hours],
        "note": "Missing values stay missing (not zero).",
        "provenance": PROVENANCE,
    }


def forecast_daily_minmax(conn: sqlite3.Connection, as_of: datetime, min_hours: int = 12) -> list[dict]:
    """Per local day from as_of's date onward: min/max of forecast hours, if enough hours exist."""
    run = available_run(as_of)
    hours = [h for h in _hours(fetch_run(conn, run)) if h["temperature_c"] is not None]
    by_day: dict[date, list[float]] = {}
    for h in hours:
        if h["time"].date() >= as_of.date():
            by_day.setdefault(h["time"].date(), []).append(h["temperature_c"])
    days = []
    for d in sorted(by_day):
        values = by_day[d]
        if len(values) < min_hours:
            continue
        days.append({"day": d, "tmin_c": min(values), "tmax_c": max(values), "hours": len(values),
                     "provenance": f"forecast:{get_settings().weather_model}:{run:%Y-%m-%dT%H}Z"
                                   + ("" if len(values) >= 24 else f" ({len(values)}h partial day)")})
    return days
