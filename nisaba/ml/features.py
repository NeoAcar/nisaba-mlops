"""Features and labels for the drying forecast.

One row = one forecast origin and one horizon. The horizon is an input feature,
so a single model covers 1-48 h. Training and serving both call `build`, and a
test checks that a truncated history gives the same features as the full one
(no look-ahead, no train-serving skew).

Label: moisture at origin + horizon minus moisture at the origin. The product
answers "if nobody waters", so origins whose window contains watering or rain
have no valid label and are dropped (`jumps_ahead` > 0).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HORIZONS = [1, 2, 3, *range(6, 49, 3)]
MAX_HORIZON = HORIZONS[-1]
LAGS = (1, 3, 6, 12, 24, 48)
MIN_HISTORY_HOURS = 96
SINCE_CAP = 240

STATE = ["moisture", *[f"dried_{k}h" for k in LAGS], "hours_since_wet", "wet_72h",
         "air_temp", "air_temp_24h", "soil_temp_24h", "pressure_change_24h", "origin_sin", "origin_cos"]
# Moisture level and weather levels drift with the season, so trees meet values they never saw; leaving them out
# lowered the validation error (reports/ml/search.json). They stay in the table: drift monitoring watches them.
LEVELS = ["moisture", "air_temp", "air_temp_24h", "soil_temp_24h", "pressure_change_24h"]
FEATURES = [*[c for c in STATE if c not in LEVELS], "horizon", "target_sin", "target_cos", "same_hours_yesterday"]
MONITORED = ["dried_6h", "dried_24h", "dried_48h", "hours_since_wet", "wet_72h",   # read by the model
             "moisture", "air_temp_24h", "soil_temp_24h", "pressure_change_24h"]   # context only


def _clock(hours) -> tuple[np.ndarray, np.ndarray]:
    angle = 2 * np.pi * np.asarray(hours) / 24
    return np.sin(angle), np.cos(angle)


def drying(hourly: pd.DataFrame, jump_pct: float) -> tuple[pd.Series, pd.Series]:
    """Moisture path without watering/rain (rises above jump_pct removed) and the size of each removed rise."""
    rise = hourly["moisture"].diff().fillna(0.0)
    jump = rise.where(rise > jump_pct, 0.0)
    return (rise - jump).cumsum(), jump


def state_features(hourly: pd.DataFrame, jump_pct: float) -> pd.DataFrame:
    """Horizon-independent features for every hour; row t uses only hours <= t."""
    dry, jump = drying(hourly, jump_pct)
    x = pd.DataFrame(index=hourly.index)
    x["moisture"] = hourly["moisture"]
    for k in LAGS:
        x[f"dried_{k}h"] = dry - dry.shift(k)
    step = np.arange(len(hourly))
    last_wet = pd.Series(np.where(jump > 0, step, np.nan), index=hourly.index).ffill()
    x["hours_since_wet"] = np.minimum(step - last_wet.fillna(-SINCE_CAP), SINCE_CAP)
    x["wet_72h"] = jump.rolling(72, min_periods=1).sum()
    x["air_temp"] = hourly["air_temp"]
    x["air_temp_24h"] = hourly["air_temp"].rolling(24).mean()
    x["soil_temp_24h"] = hourly["soil_temp"].rolling(24).mean()
    x["pressure_change_24h"] = hourly["pressure"] - hourly["pressure"].shift(24)
    x["origin_sin"], x["origin_cos"] = _clock(hourly.index.hour)
    x["_dry"] = dry
    return x


def build(hourly: pd.DataFrame, jump_pct: float, horizons: list[int] = HORIZONS, last_only: bool = False,
          origin_step: int = 1) -> pd.DataFrame:
    """Feature rows (index = origin) for each horizon."""
    state = state_features(hourly, jump_pct)
    dry = state.pop("_dry")
    if last_only:
        keep = np.zeros(len(state), dtype=bool)
        keep[-1] = True
    else:
        keep = (state.index.hour % origin_step) == 0
    base = state[keep]
    n, m = len(base), len(horizons)
    # one block of rows per horizon, built in one go (this runs on every tick)
    x = base.iloc[np.tile(np.arange(n), m)].copy()
    h = np.repeat(np.asarray(horizons), n)
    x["horizon"] = h
    x["target_sin"], x["target_cos"] = _clock((x.index.hour.to_numpy() + h) % 24)
    # how much it dried between these same clock hours on the last complete day
    path = dry.to_numpy()
    here = np.tile(np.flatnonzero(keep), m)
    days = np.ceil(h / 24).astype(int)
    before, after = here - 24 * days, here - 24 * days + h
    moved = path[np.maximum(after, 0)] - path[np.maximum(before, 0)]
    x["same_hours_yesterday"] = np.where(before >= 0, moved, np.nan)
    return x


def training_table(hourly_by_farm: dict[int, pd.DataFrame], jump_pct: float, origin_step: int = 1) -> pd.DataFrame:
    """Features + label for every farm. `label_time` is when the label becomes known."""
    tables = []
    for farm, hourly in hourly_by_farm.items():
        x = build(hourly, jump_pct, origin_step=origin_step)
        _, jump = drying(hourly, jump_pct)
        wet_total = (jump > 0).cumsum()
        hours = pd.to_timedelta(x["horizon"].to_numpy(), unit="h")
        target = x.index + hours
        future = hourly["moisture"].reindex(target).to_numpy()
        x["label"] = future - x["moisture"].to_numpy()
        x["jumps_ahead"] = wet_total.reindex(target).to_numpy() - wet_total.reindex(x.index).to_numpy()
        x["label_time"] = target
        x["farm"] = farm
        tables.append(x)
    return pd.concat(tables)


def usable(table: pd.DataFrame) -> pd.DataFrame:
    """Rows with complete features and a valid no-watering label."""
    return table.dropna(subset=[*FEATURES, "label"]).query("jumps_ahead == 0")
