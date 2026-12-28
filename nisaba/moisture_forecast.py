"""Soil-moisture forecast for the field and each row (karık).

Field level, in this order:
  1. the trained model that was champion at the field time (nisaba/ml), ~50 KB, a few ms;
  2. Chronos-2 zero-shot, if its optional files are installed and no trained model exists for that time;
  3. "it keeps drying as in the last 24 h", marked as degraded.
Watering and rain show up as sudden rises and are removed from the history, so
every forecast answers "if nobody waters".

Row level: the field forecast plus each row's current deviation from the digital
twin, kept constant: every row dries at the forecast field rate.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Protocol

import pandas as pd

from . import clock, registry, sensors, weather
from .ml import continual, data as ml_data, deployments, features as F, params
from .errors import InvalidInput, NisabaError, Unavailable

METHOD_VERSION = "drying-forecast-v2"
CONTEXT_HOURS = 21 * 24
MAX_HORIZON = F.MAX_HORIZON
QUANTILES = (0.1, 0.5, 0.9)
JUMP_PCT = params()["features"]["jump_pct"]  # an hourly rise above this is watering or rain, not drying
# The backtest showed no gain from the forecast air temperature as a covariate (MAE 0.227 vs 0.221 without),
# so it is off by default; the code path stays for other fields and longer forecast archives.
USE_AIR_TEMPERATURE = False


class Forecaster(Protocol):
    version: str

    def predict(self, context: pd.DataFrame, future: pd.DataFrame | None, horizon: int) -> pd.DataFrame:
        """context: timestamp,target[,air_temperature_c]; future: timestamp,air_temperature_c.
        Returns rows timestamp, p10, p50, p90."""


class ChronosForecaster:
    def __init__(self):
        import torch
        from chronos import Chronos2Pipeline
        device = "cuda" if torch.cuda.is_available() else "cpu"
        self.pipeline = Chronos2Pipeline.from_pretrained(str(registry.require("moisture_forecaster")),
                                                         device_map=device)
        self.version = registry.version_tag("moisture_forecaster")
        self.device = device

    def predict(self, context, future, horizon):
        ctx = context.assign(item_id="field")
        fut = None if future is None else future.assign(item_id="field")
        if fut is None and "air_temperature_c" in ctx:
            ctx = ctx.drop(columns="air_temperature_c")
        out = self.pipeline.predict_df(ctx, future_df=fut, prediction_length=horizon,
                                       quantile_levels=list(QUANTILES))
        return pd.DataFrame({"timestamp": out["timestamp"], "p10": out["0.1"], "p50": out["0.5"],
                             "p90": out["0.9"]})


_lock = threading.Lock()
_forecaster: Forecaster | None = None  # Chronos-2, loaded on first use
_override: Forecaster | None = None    # tests put a stub here
_cache: dict[tuple, dict] = {}


def set_forecaster(forecaster: Forecaster | None) -> None:
    """Swap the model (tests use a stub); clears the cache."""
    global _override
    with _lock:
        _override = forecaster
        _cache.clear()


def get_forecaster() -> Forecaster:
    global _forecaster
    if _override is not None:
        return _override
    with _lock:
        if _forecaster is None:
            _forecaster = ChronosForecaster()
        return _forecaster


def hourly_history(as_of: datetime, hours: int = CONTEXT_HOURS) -> pd.DataFrame:
    """Complete hours up to as_of, field-local naive timestamps."""
    visible = sensors.frame()[["soil_moisture_pct", "air_temperature_c"]]
    visible = visible.loc[:pd.Timestamp(as_of)]
    hourly = visible.resample("1h").mean()
    if len(hourly) and hourly.index[-1] + pd.Timedelta(hours=1) > pd.Timestamp(as_of):
        hourly = hourly.iloc[:-1]  # drop the hour still in progress
    hourly = hourly.iloc[-hours:].interpolate(limit=3).dropna()
    rises = hourly["soil_moisture_pct"].diff().fillna(0)
    hourly["drying"] = rises.where(rises <= JUMP_PCT, 0.0).cumsum()  # level without watering/rain jumps
    hourly["jumps"] = (rises > JUMP_PCT).astype(int)
    out = hourly.reset_index().rename(columns={"time": "timestamp", "soil_moisture_pct": "target"})
    out["timestamp"] = out["timestamp"].dt.tz_localize(None)
    return out


def future_temperature(conn, origin: pd.Timestamp, horizon: int, as_of: datetime) -> pd.DataFrame | None:
    """Hourly forecast air temperature for the horizon, from the run available at as_of; None if incomplete."""
    try:
        fc = weather.forecast(conn, as_of, min(240, horizon + 24))
    except NisabaError:
        return None
    temps = {pd.Timestamp(clock.parse_time(h["time"])).tz_localize(None).floor("h"): h["temperature_c"]
             for h in fc["hourly"] if h["temperature_c"] is not None}
    stamps = [origin + pd.Timedelta(hours=i) for i in range(1, horizon + 1)]
    if any(t not in temps for t in stamps):
        return None
    return pd.DataFrame({"timestamp": stamps, "air_temperature_c": [temps[t] for t in stamps]})


def predict_drying(model: Forecaster, context: pd.DataFrame, future: pd.DataFrame | None, horizon: int,
                   remove_jumps: bool = True) -> pd.DataFrame:
    """Forecast on the jump-free drying curve, then shift back onto the last real value."""
    cols = ["timestamp", "target"] + (["air_temperature_c"] if future is not None else [])
    ctx = context[cols].copy()
    if remove_jumps:
        ctx["target"] = context["drying"]
    pred = model.predict(ctx, future, horizon)
    shift = float(context["target"].iloc[-1]) - float(ctx["target"].iloc[-1])
    return pred.assign(p10=pred["p10"] + shift, p50=pred["p50"] + shift, p90=pred["p90"] + shift)


def _trained(conn, as_of: datetime, deployment: dict, horizon: int) -> tuple[pd.DataFrame, float, pd.Timestamp] | None:
    """Forecast path of the champion, its starting value and origin; None if its inputs are incomplete."""
    at = pd.Timestamp(as_of).tz_convert(clock.field_tz()).tz_localize(None)
    readings = continual.replay_feed().live(at, continual.HISTORY_HOURS)
    problems = continual.check_live(readings, at)
    if problems:
        raise Unavailable("The sensor data failed its checks, so no forecast is given: " + "; ".join(problems))
    hourly = continual.complete_hours(ml_data.to_hourly(readings), at)
    x = F.build(hourly, JUMP_PCT, last_only=True)
    if x[F.FEATURES].isna().any().any():
        return None
    return deployments.load(deployment).hourly_path(x, horizon), float(hourly["moisture"].iloc[-1]), hourly.index[-1]


def _keep_drying(context: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Last resort: yesterday's drying rate continues; the band grows with the horizon."""
    rate = (context["drying"].iloc[-1] - context["drying"].iloc[-25]) / 24
    hours = pd.Series(range(1, horizon + 1))
    p50 = context["target"].iloc[-1] + rate * hours
    return pd.DataFrame({"hour": hours, "p10": p50 - 0.02 * hours, "p50": p50, "p90": p50 + 0.02 * hours})


def forecast_field(conn, as_of: datetime | None = None, horizon: int = 48) -> dict:
    as_of = as_of or clock.replay_now(conn)
    if not 1 <= int(horizon) <= MAX_HORIZON:
        raise InvalidInput(f"horizon_hours must be between 1 and {MAX_HORIZON}")
    horizon = int(horizon)
    at = pd.Timestamp(as_of).tz_convert(clock.field_tz()).tz_localize(None)
    deployment = None if _override is not None else deployments.champion(conn, at)
    key = (str(at.floor("15min")), horizon, deployment["sha256"] if deployment else None)
    if key in _cache:
        return _cache[key]
    context = hourly_history(as_of)
    if len(context) < 72:
        raise NisabaError("Fewer than 3 days of sensor history before the current field time", 422)
    trained = _trained(conn, as_of, deployment, horizon) if deployment else None
    covariates: list[str] = []
    if trained is not None:
        pred, last_value, origin = trained
        version, source = f"nisaba-moisture@v{deployment['version']}", "trained"
    else:
        origin, last_value = context["timestamp"].iloc[-1], float(context["target"].iloc[-1])
        try:
            model = get_forecaster()
            future = future_temperature(conn, origin, horizon, as_of) if USE_AIR_TEMPERATURE else None
            covariates = ["air temperature (forecast)"] if future is not None else []
            pred = predict_drying(model, context, future, horizon).assign(hour=range(1, horizon + 1))
            version, source = model.version, "zero-shot"
        except (NisabaError, ImportError, OSError):
            pred, version, source = _keep_drying(context, horizon), "last-24h-drying-rate", "degraded"
    tz = clock.field_tz()

    def iso(t: pd.Timestamp) -> str:
        return clock.iso(t.to_pydatetime().replace(tzinfo=tz))

    points = [{"time": iso(origin + pd.Timedelta(hours=int(h))), "p10": round(float(a), 3),
               "p50": round(float(b), 3), "p90": round(float(c), 3)}
              for h, a, b, c in zip(pred["hour"], pred["p10"], pred["p50"], pred["p90"])]
    result = {
        "method_version": METHOD_VERSION, "model": version, "source": source,
        "as_of": clock.iso(as_of), "last_observation": iso(origin), "last_value": round(last_value, 3),
        "horizon_hours": horizon, "context_hours": len(context), "covariates": covariates,
        "jumps_removed_in_context": int(context["jumps"].sum()),
        "points": points,
        "assumption": "If nobody waters and it does not rain: past watering and rain jumps are removed.",
    }
    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = result
    return result


def _crossing(times: list[str], values: list[float], threshold: float) -> str | None:
    for t, v in zip(times, values):
        if v < threshold:
            return t
    return None


def forecast_rows(conn, as_of: datetime | None = None, horizon: int = 48, row: int | None = None) -> dict:
    """Per-row forecast = field forecast + the twin's row deviation at each future hour."""
    from . import twin  # twin imports this module lazily too
    as_of = as_of or clock.replay_now(conn)
    field = forecast_field(conn, as_of, horizon)
    ctx = twin.moisture_context(conn, as_of)
    if row is not None and not 1 <= int(row) <= ctx["rows"]:
        raise InvalidInput(f"Row {row} does not exist; the field has {ctx['rows']} rows")
    threshold = ctx["threshold"]
    times = [p["time"] for p in field["points"]]
    now_dev = twin.row_deviations(ctx, as_of)
    # every row keeps today's difference to the field and dries at the forecast field rate
    devs = [now_dev for _ in times]
    rows_out = []
    for r in range(1, ctx["rows"] + 1):
        if row is not None and r != int(row):
            continue
        p50 = [round(p["p50"] + d[r], 3) for p, d in zip(field["points"], devs)]
        p10 = [round(p["p10"] + d[r], 3) for p, d in zip(field["points"], devs)]
        p90 = [round(p["p90"] + d[r], 3) for p, d in zip(field["points"], devs)]
        now = None if ctx["base"] is None else round(ctx["base"] + now_dev[r], 2)
        dry_now = now is not None and threshold is not None and now < threshold
        likely = None if threshold is None else _crossing(times, p50, threshold)
        early = None if threshold is None else _crossing(times, p10, threshold)
        entry = {"row": r, "now_pct": now, "dry_now": dry_now,
                 "below_threshold_at": likely, "below_threshold_at_earliest": early,
                 "in_24h_pct": p50[min(23, len(p50) - 1)], "end_pct": p50[-1],
                 "min_pct": min(p50)}
        if row is not None:
            entry["points"] = [{"time": t, "p10": a, "p50": b, "p90": c} for t, a, b, c in zip(times, p10, p50, p90)]
        rows_out.append(entry)
    return {"as_of": field["as_of"], "model": field["model"], "source": field["source"], "method_version": METHOD_VERSION,
            "horizon_hours": field["horizon_hours"], "review_threshold_pct": threshold,
            "covariates": field["covariates"], "field": field["points"],
            "rows": rows_out, "assumption": field["assumption"],
            "how": "A model trained on this sensor forecasts how the field dries (past watering/rain removed); each row "
                   "adds its current difference to the field (from row-specific watering), kept constant. "
                   "below_threshold_at uses the median, _earliest the 10 % quantile. Watering resets a row; this forecast assumes none."}
