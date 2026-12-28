"""Data engineering: unpack, validate and resample the soil-sensor data.

The repository carries the published file (CC BY 4.0) compressed; it is accepted
only if its SHA-256 matches the publisher's. `quarantine` is the same check for training data and for live data: a
reading outside its physical range, stuck, or in the wrong unit becomes missing
instead of silently reaching the model.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import pandas as pd

from ..errors import NisabaError
from ..settings import PROJECT_ROOT

ARCHIVE = PROJECT_ROOT / "data" / "raw" / "ecoirrigate_kolkata.csv.gz"
RAW = PROJECT_ROOT / "data" / "interim" / "ecoirrigate_kolkata.csv"
HOURLY = PROJECT_ROOT / "data" / "processed" / "hourly.parquet"

COLUMNS = {"Volumetric_Moisture_Pct": "moisture", "Soil_Temperature_C": "soil_temp",
           "Atm_Temperature_C": "air_temp", "Atm_Pressure_inHg": "pressure"}
# Physically possible ranges, wide on purpose. Moisture: this probe type in soil; temperatures: Kolkata, in Celsius.
RANGES = {"moisture": (1.0, 60.0), "soil_temp": (0.0, 50.0), "air_temp": (0.0, 50.0), "pressure": (27.0, 32.0)}
STUCK_READINGS = 48  # 12 h of identical 15-minute moisture values
MAX_BAD_SHARE = 0.05


class DataRejected(NisabaError):
    status_code = 422


def unpack(archive: Path = ARCHIVE, target: Path = RAW) -> Path:
    """Unpack the published file and accept it only if it is byte-for-byte the pinned version."""
    source = json.loads((PROJECT_ROOT / "data" / "sources.json").read_text())["ecoirrigate_kolkata"]
    content = gzip.decompress(archive.read_bytes())
    if hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise DataRejected(f"{archive.name} does not match the SHA-256 pinned in data/sources.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


def quarantine(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Set impossible or stuck values to missing. Returns the cleaned frame and a report per column."""
    clean, report = frame.copy(), {}
    for col, (low, high) in RANGES.items():
        if col not in clean:
            raise DataRejected(f"Column {col} is missing from the sensor data")
        values = clean[col]
        outside = (values < low) | (values > high)
        bad = outside.copy()
        stuck = pd.Series(False, index=clean.index)
        if col == "moisture":
            run = values.ne(values.shift()).cumsum()
            stuck = values.groupby(run).transform("size") >= STUCK_READINGS
            bad |= stuck
        clean.loc[bad, col] = float("nan")
        report[col] = {"missing": int(values.isna().sum()), "out_of_range": int(outside.sum()),
                       "stuck": int(stuck.sum()), "bad_share": round(float((bad | values.isna()).mean()), 4)}
    return clean, report


def validate(frame: pd.DataFrame, step_minutes: int = 15) -> dict:
    """Checks on a whole series (index = time). `ok` is False if it must not be used for training."""
    clean, columns = quarantine(frame)
    gaps = frame.index.to_series().diff().dropna()
    problems = []
    if frame.index.has_duplicates:
        problems.append(f"{int(frame.index.duplicated().sum())} duplicate timestamps")
    if not frame.index.is_monotonic_increasing:
        problems.append("timestamps are not in order")
    long_gaps = int((gaps > pd.Timedelta(minutes=step_minutes * 12)).sum())
    if long_gaps:
        problems.append(f"{long_gaps} gaps longer than {step_minutes * 12 // 60} h")
    for col, r in columns.items():
        if r["bad_share"] > MAX_BAD_SHARE:
            problems.append(f"{col}: {r['bad_share']:.0%} of the readings are missing, stuck or out of range")
    return {"ok": not problems, "rows": len(frame), "start": str(frame.index.min()), "end": str(frame.index.max()),
            "problems": problems, "columns": columns}


def read_raw(path: Path = RAW) -> dict[int, pd.DataFrame]:
    """15-minute readings per farm number, indexed by field-local time."""
    df = pd.read_csv(path, parse_dates=["Timestamp"])
    missing = {"Farm_ID", *COLUMNS} - set(df.columns)
    if missing:
        raise DataRejected(f"Schema changed, missing columns: {sorted(missing)}")
    out = {}
    for farm, g in df.groupby("Farm_ID"):
        out[int(str(farm).rsplit("_", 1)[1])] = (
            g.set_index("Timestamp")[list(COLUMNS)].rename(columns=COLUMNS).sort_index())
    return out


def to_hourly(readings: pd.DataFrame) -> pd.DataFrame:
    """Hourly means of the checked readings; gaps of up to 3 h are bridged, longer ones stay missing."""
    clean, _ = quarantine(readings)
    hourly = clean.resample("1h").mean()
    # forward fill, not interpolation: at serving time the value after a gap is not known yet
    return hourly.ffill(limit=3)


def load_hourly(path: Path = HOURLY) -> dict[int, pd.DataFrame]:
    df = pd.read_parquet(path)
    return {int(f): g.drop(columns="farm").set_index("time") for f, g in df.groupby("farm")}
