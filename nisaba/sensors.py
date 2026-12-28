"""Historical sensor replay (EcoIrrigate, Kolkata farm 1).

The CSV timestamps are naive; they are interpreted in the field timezone
(Asia/Kolkata by default). This is a documented demo assumption, not a fact
established by the dataset. Only readings at or before the replay clock are
visible, so nothing from the "future" leaks into answers.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache

import pandas as pd

from . import clock
from .errors import Unavailable
from .settings import get_settings

COLUMNS = {
    "Volumetric_Moisture_Pct": "soil_moisture_pct",
    "Soil_Temperature_C": "soil_temperature_c",
    "Atm_Temperature_C": "air_temperature_c",
    "Atm_Pressure_inHg": "pressure_inhg",
}
PROVENANCE = ("Replayed historical readings from the public EcoIrrigate dataset (Kolkata farm 1). "
              "They are sample telemetry, not measurements of the photographed plants.")


@lru_cache(maxsize=2)
def _frame(path: str, farm_id: str, tz: str) -> pd.DataFrame:
    try:
        df = pd.read_csv(path)
    except FileNotFoundError as exc:
        raise Unavailable(f"Sensor replay file is missing: {path}") from exc
    df = df[df["Farm_ID"] == farm_id]
    if df.empty:
        raise Unavailable(f"No rows for farm {farm_id} in {path}")
    df = df[["Timestamp", *COLUMNS]].rename(columns=COLUMNS)
    df["time"] = pd.to_datetime(df.pop("Timestamp")).dt.tz_localize(tz)
    return df.sort_values("time").set_index("time")


def frame() -> pd.DataFrame:
    s = get_settings()
    return _frame(str(s.sensor_csv), s.sensor_farm_id, s.field_timezone)


def coverage() -> dict:
    df = frame()
    return {"start": clock.iso(df.index[0].to_pydatetime()), "end": clock.iso(df.index[-1].to_pydatetime()),
            "rows": int(len(df)), "step_minutes": 15}


def _visible(as_of: datetime) -> pd.DataFrame:
    return frame().loc[: pd.Timestamp(as_of)]


def field_status(as_of: datetime) -> dict:
    s = get_settings()
    visible = _visible(as_of)
    if visible.empty:
        return {"status": "no_data", "as_of": clock.iso(as_of), "coverage": coverage(),
                "message": "No sensor readings exist before the current field time.", "provenance": PROVENANCE}
    last_time = visible.index[-1].to_pydatetime()
    latest = visible.iloc[-1]
    age_min = (as_of - last_time).total_seconds() / 60
    day_ago = visible.loc[pd.Timestamp(as_of - timedelta(hours=24)):]
    # only readings up to now: the whole file would leak future moisture into today's decision
    low_threshold = float(visible["soil_moisture_pct"].quantile(0.10))
    moisture = float(latest["soil_moisture_pct"])
    reading = {name: round(float(latest[name]), 3) for name in COLUMNS.values()}
    out = {
        "status": "stale" if age_min > s.stale_after_minutes else "ok",
        "as_of": clock.iso(as_of),
        "latest_reading_time": clock.iso(last_time),
        "reading_age_minutes": round(age_min, 1),
        "latest": reading,
        "last_24h": {
            "soil_moisture_min": round(float(day_ago["soil_moisture_pct"].min()), 3),
            "soil_moisture_max": round(float(day_ago["soil_moisture_pct"].max()), 3),
            "soil_moisture_change": round(moisture - float(day_ago["soil_moisture_pct"].iloc[0]), 3),
            "readings": int(len(day_ago)),
        } if not day_ago.empty else {"readings": 0},
        "review_rule": {
            "low_moisture_threshold_pct": round(low_threshold, 3),
            "below_threshold": moisture < low_threshold,
            "origin": "10th percentile of this sensor's readings so far; a review prompt, not an agronomic "
                      "dryness threshold or irrigation dose.",
        },
        "units": {"soil_moisture_pct": "% volumetric", "soil_temperature_c": "°C",
                  "air_temperature_c": "°C", "pressure_inhg": "inHg"},
        "provenance": PROVENANCE,
    }
    if out["status"] == "stale":
        out["message"] = (f"Latest reading is {age_min:.0f} min old (limit {s.stale_after_minutes} min); "
                          "the sensor feed may have stopped.")
    return out


def series(as_of: datetime, hours: int = 48) -> list[dict]:
    hours = max(1, min(int(hours), 24 * 14))
    window = _visible(as_of).loc[pd.Timestamp(as_of - timedelta(hours=hours)):]
    return [{"time": clock.iso(t.to_pydatetime()), **{k: round(float(v), 3) for k, v in row.items()}}
            for t, row in window.iterrows()]


@lru_cache(maxsize=2)
def _daily(path: str) -> dict[date, tuple[float, float]]:
    try:
        df = pd.read_csv(path)
    except FileNotFoundError as exc:
        raise Unavailable(f"Daily temperature file is missing: {path}") from exc
    return {date.fromisoformat(str(r.Date)[:10]): (float(r.Daily_Min_C), float(r.Daily_Max_C))
            for r in df.itertuples()}


def daily_temperatures(start: date, end: date) -> dict[date, tuple[float, float]]:
    """Observed daily min/max for start..end inclusive (only days present in the file)."""
    table = _daily(str(get_settings().daily_temperature_csv))
    return {d: v for d, v in table.items() if start <= d <= end}


def daily_coverage() -> tuple[date, date]:
    table = _daily(str(get_settings().daily_temperature_csv))
    return min(table), max(table)
