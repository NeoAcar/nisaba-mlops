"""The production loop of the moisture model.

Every tick (6 h of field time) the worker
  1. checks the newest sensor readings; bad data stops forecasting and retraining, it never "looks like drift",
  2. logs the features and the forecasts of the champion and, if there is one, of the shadow challenger,
  3. joins labels: 1-48 h later the sensor itself says what the moisture was (a natural label).
Once a day it
  4. compares live error and live inputs with what the champion saw in training,
  5. retrains if a trigger fires; the new model starts in shadow, nobody sees its output,
  6. decides about a challenger that has been in shadow long enough: promote or reject.

The step is idempotent and catches up tick by tick, so a worker restart or a jump
of the replay clock loses nothing and never uses data from after the tick.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from .. import clock, db
from . import data, deployments, params
from . import features as F
from . import train as T

log = logging.getLogger("nisaba.ml")
LAST_TICK = "ml_last_tick"
HISTORY_HOURS = 21 * 24


@dataclass
class Feed:
    """Where the loop reads sensor data; every read is cut at the tick."""
    live: Callable[[pd.Timestamp, int], pd.DataFrame]              # raw readings of the own farm
    training: Callable[[pd.Timestamp], dict[int, pd.DataFrame]]    # hourly history of every farm


def replay_feed() -> Feed:
    from .. import sensors
    raw = sensors.frame().rename(columns={"soil_moisture_pct": "moisture", "soil_temperature_c": "soil_temp",
                                          "air_temperature_c": "air_temp", "pressure_inhg": "pressure"})
    raw.index = raw.index.tz_localize(None)

    def training(at: pd.Timestamp) -> dict[int, pd.DataFrame]:
        farms = data.load_hourly()
        farms[params()["data"]["own_farm"]] = data.to_hourly(raw)
        return {n: complete_hours(h, at) for n, h in farms.items()}

    return Feed(live=lambda at, hours: raw.loc[at - pd.Timedelta(hours=hours): at], training=training)


def complete_hours(hourly: pd.DataFrame, at: pd.Timestamp) -> pd.DataFrame:
    return hourly[hourly.index + pd.Timedelta(hours=1) <= at]


# ------------------------------------------------------------------ one tick

def check_live(readings: pd.DataFrame, at: pd.Timestamp) -> list[str]:
    last_day = readings.loc[at - pd.Timedelta(hours=24):]
    if last_day.empty or at - last_day.index[-1] > pd.Timedelta(minutes=45):
        return ["the sensor has not reported for more than 45 minutes"]
    report = data.validate(last_day)
    return report["problems"]


def log_forecasts(conn, hourly: pd.DataFrame, at: pd.Timestamp, cfg: dict) -> int:
    x = F.build(hourly, cfg["features"]["jump_pct"], last_only=True)
    if x[F.FEATURES].isna().any().any():
        return 0
    origin = x.index[0]
    conn.execute("INSERT OR IGNORE INTO feature_log(origin, features) VALUES (?, ?)",
                 (str(origin), json.dumps({k: round(float(x[k].iloc[0]), 5) for k in F.STATE})))
    n = 0
    for role, d in (("champion", deployments.champion(conn, at)), ("shadow", deployments.shadow(conn))):
        if d is None:
            continue
        p = deployments.load(d).predict(x)
        base = float(x["moisture"].iloc[0])
        conn.executemany(
            "INSERT OR IGNORE INTO forecast_log(origin, version, horizon, target_time, role, base, p10, p50, p90) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(str(origin), d["version"], int(r.horizon), str(origin + pd.Timedelta(hours=int(r.horizon))), role, base,
              float(r.p10), float(r.p50), float(r.p90)) for r in p.itertuples()])
        n += len(p)
    return n


def join_labels(conn, hourly: pd.DataFrame, cfg: dict) -> int:
    """Fill in what really happened. Windows with watering or rain get no error: they answer another question."""
    waiting = conn.execute("SELECT rowid, origin, target_time FROM forecast_log WHERE label_state = 'waiting' "
                           "AND target_time <= ?", (str(hourly.index[-1]),)).fetchall()
    if not waiting:
        return 0
    _, jump = F.drying(hourly, cfg["features"]["jump_pct"])
    wet = (jump > 0).cumsum()
    updates = []
    for r in waiting:
        t, o = pd.Timestamp(r["target_time"]), pd.Timestamp(r["origin"])
        actual = hourly["moisture"].get(t)
        if actual is None or np.isnan(actual) or o not in wet.index:
            updates.append((None, "missing", r["rowid"]))
        else:
            updates.append((float(actual), "watered" if wet[t] > wet[o] else "ok", r["rowid"]))
    conn.executemany("UPDATE forecast_log SET actual = ?, label_state = ? WHERE rowid = ?", updates)
    return len(updates)


# ------------------------------------------------------------------ monitoring

def live_error(conn, version: int, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    """Error of one version on forecasts whose outcome became known in (start, end]."""
    rows = pd.read_sql_query("SELECT origin, horizon, base, p10, p50, p90, actual FROM forecast_log WHERE version = ? "
                             "AND label_state = 'ok' AND target_time > ? AND target_time <= ?",
                             conn, params=(version, str(start), str(end)))
    if rows.empty:
        return {"n": 0, "origins": 0}
    err = (rows["actual"] - rows["p50"]).abs()
    return {"n": len(rows), "origins": int(rows["origin"].nunique()), "mae": round(float(err.mean()), 4),
            "bias": round(float((rows["p50"] - rows["actual"]).mean()), 4),
            "persistence_mae": round(float((rows["actual"] - rows["base"]).abs().mean()), 4),
            "coverage": round(float(((rows["actual"] >= rows["p10"]) & (rows["actual"] <= rows["p90"])).mean()), 3)}


def input_drift(conn, version: dict, start: pd.Timestamp, end: pd.Timestamp, threshold: float) -> dict:
    """Two-sample Kolmogorov-Smirnov distance per feature, training inputs against the live window.

    The distance itself is compared with a threshold. The usual p-value assumes independent samples; readings a few
    hours apart are not independent, so it would report "significant drift" almost every day.
    """
    from scipy.stats import ks_2samp
    rows = [json.loads(r["features"]) for r in
            conn.execute("SELECT features FROM feature_log WHERE origin > ? AND origin <= ?", (str(start), str(end)))]
    if len(rows) < 12:
        return {"features": {}, "drifted": [], "drifted_unused": []}
    live, reference = pd.DataFrame(rows), deployments.load(version).reference
    out = {}
    for name in F.MONITORED:
        out[name] = {"ks": round(float(ks_2samp(reference[name].dropna(), live[name]).statistic), 3),
                     "training_median": round(float(reference[name].median()), 3),
                     "live_median": round(float(live[name].median()), 3), "used_by_model": name in F.FEATURES}
    drifted = [n for n, v in out.items() if v["ks"] >= threshold]
    # shifts in inputs the model does not read are shown but cannot hurt its forecast, so they never cause an alarm
    return {"features": out, "drifted": [n for n in drifted if n in F.FEATURES],
            "drifted_unused": [n for n in drifted if n not in F.FEATURES]}


def health(conn, at: pd.Timestamp, cfg: dict | None = None) -> dict | None:
    cfg = cfg or params()
    c, current = cfg["continual"], deployments.champion(conn, at)
    if current is None:
        return None
    start = at - pd.Timedelta(days=c["window_days"])
    error = live_error(conn, current["version"], start, at)
    ratio = round(error["mae"] / current["expected_mae"], 2) if error.get("mae") is not None else None
    return {"version": current["version"], "expected_mae": current["expected_mae"], "live": error,
            "error_ratio": ratio, "drift": input_drift(conn, current, start, at, c["drift_ks"]),
            "age_days": (at - pd.Timestamp(current["trained_through"])).days}


# ------------------------------------------------------------------ retraining

def last_training(conn) -> pd.Timestamp:
    return pd.Timestamp(conn.execute("SELECT MAX(trained_through) t FROM model_deployments").fetchone()["t"])


def trigger(conn, at: pd.Timestamp, h: dict, cfg: dict) -> str | None:
    """Why the model should be retrained now, or None."""
    c = cfg["continual"]
    since = (at - last_training(conn)).days
    if c["policy"] == "frozen" or since < c["cooldown_days"]:
        return None
    if c["policy"] == "scheduled":
        return f"schedule: {since} days since the last training" if since >= 7 else None
    if h["live"]["origins"] >= 8 and h["error_ratio"] >= c["mae_ratio"]:
        return (f"performance: live error {h['live']['mae']:.3f} is {h['error_ratio']:.1f}x "
                f"the expected {h['expected_mae']:.3f}")
    if len(h["drift"]["drifted"]) >= c["drift_features"]:
        return "drift: " + ", ".join(h["drift"]["drifted"])
    if since >= c["max_age_days"]:
        return f"age: {since} days since the last training"
    return None


def retrain(conn, feed: Feed, at: pd.Timestamp, reason: str, cfg: dict, track: bool = True) -> int | None:
    """Fit the same model on everything labelled so far and start it in shadow."""
    farms = feed.training(at)
    table = F.usable(F.training_table(farms, cfg["features"]["jump_pct"], cfg["features"]["origin_step_hours"]))
    model = T.fit(table, at, cfg)
    if model.expected_mae >= model.info["baseline_mae"]:
        deployments.event(conn, at, "gate_failed", f"new model is no better than 'moisture stays the same' "
                          f"({model.expected_mae:.3f} vs {model.info['baseline_mae']:.3f}); not deployed", reason=reason)
        return None
    run_id = _track(model, table, at, reason, cfg, deployments.next_version(conn)) if track else None
    version = deployments.register(conn, model, stage="shadow", at=at, reason=reason, run_id=run_id)
    deployments.event(conn, at, "retrained", f"v{version} trained and started in shadow ({reason})", version=version,
                      expected_mae=model.expected_mae, rows=model.info["rows"])
    return version


def _track(model, table: pd.DataFrame, at, reason: str, cfg: dict, version: int) -> str | None:
    try:
        mlflow = T.mlflow_client()
        with mlflow.start_run(run_name=f"production v{version}") as run:
            T.log_params(mlflow, cfg, model.kind)
            mlflow.set_tags({"stage": "production", "version": version, "trigger": reason,
                             "trained_through": str(at), "data_version": T.data_version(T.known(table, at, cfg))})
            mlflow.log_metrics({"expected_mae": model.expected_mae, "baseline_mae": model.info["baseline_mae"],
                                "rows": model.info["rows"]})
        return run.info.run_id
    except Exception:  # noqa: BLE001 - losing a tracking server must not stop the field from being served
        log.warning("MLflow tracking failed", exc_info=True)
        return None


# ------------------------------------------------------------------ shadow evaluation

def compare(conn, champion: int, challenger: int, start: pd.Timestamp, seed: int = 0) -> dict:
    """Paired comparison on identical forecasts; whole days are resampled because errors within a day are related."""
    pairs = pd.read_sql_query(
        "SELECT a.origin, ABS(a.actual - a.p50) old, ABS(b.actual - b.p50) new FROM forecast_log a JOIN forecast_log b "
        "ON a.origin = b.origin AND a.horizon = b.horizon WHERE a.version = ? AND b.version = ? "
        "AND a.label_state = 'ok' AND a.origin >= ?", conn, params=(champion, challenger, str(start)))
    if pairs.empty:
        return {"n": 0, "days": 0}
    by_day = (pairs["old"] - pairs["new"]).groupby(pairs["origin"].str[:10]).agg(["sum", "size"]).to_numpy()
    rng = np.random.default_rng(seed)
    draws = by_day[rng.integers(0, len(by_day), (1000, len(by_day)))].sum(axis=1)
    gain = draws[:, 0] / draws[:, 1]
    return {"n": len(pairs), "days": len(by_day), "champion_mae": round(float(pairs["old"].mean()), 4),
            "challenger_mae": round(float(pairs["new"].mean()), 4),
            "probability_better": round(float((gain > 0).mean()), 3)}


def decide(conn, at: pd.Timestamp, cfg: dict) -> str | None:
    c, challenger, current = cfg["continual"], deployments.shadow(conn), deployments.champion(conn, at)
    if challenger is None or current is None:
        return None
    if not c["shadow_test"]:
        deployments.promote(conn, challenger["version"], at, "no shadow test")
        deployments.event(conn, at, "promoted", f"v{challenger['version']} replaced v{current['version']} untested",
                          version=challenger["version"])
        return "promoted"
    start = pd.Timestamp(challenger["shadow_from"])
    waited = (at - start).days
    if waited < c["shadow_days"]:
        return None
    r = compare(conn, current["version"], challenger["version"], start)
    if r["days"] < 3 and waited < 2 * c["shadow_days"]:
        return None  # it rained or was watered for days: too few comparable forecasts, wait longer
    v = challenger["version"]
    if r["days"] >= 3 and r["probability_better"] >= c["promote_probability"]:
        text = (f"error {r['challenger_mae']:.3f} against {r['champion_mae']:.3f} on {r['days']} days "
                f"(probability better {r['probability_better']:.0%})")
        deployments.promote(conn, v, at, text)
        deployments.event(conn, at, "promoted", f"v{v} replaced v{current['version']}: {text}", version=v, **r)
        return "promoted"
    text = ("too few comparable forecasts" if r["days"] < 3 else
            f"not clearly better: {r['challenger_mae']:.3f} against {r['champion_mae']:.3f} "
            f"(probability better {r['probability_better']:.0%})")
    deployments.reject(conn, v, text)
    deployments.event(conn, at, "rejected", f"v{v} stays out, v{current['version']} keeps serving: {text}",
                      version=v, **r)
    return "rejected"


# ------------------------------------------------------------------ loop

def tick(conn, feed: Feed, at: pd.Timestamp, cfg: dict, track: bool = True) -> None:
    readings = feed.live(at, HISTORY_HOURS)
    problems = check_live(readings, at)
    was_bad = db.kv_get(conn, "ml_data_state", "ok") != "ok"
    if problems:
        if not was_bad:
            deployments.event(conn, at, "data_rejected", "live sensor data failed its checks, forecasting and "
                              "retraining are paused: " + "; ".join(problems))
        db.kv_set(conn, "ml_data_state", "; ".join(problems), clock.wall_iso())
        return
    if was_bad:
        deployments.event(conn, at, "data_ok", "live sensor data passes its checks again")
        db.kv_set(conn, "ml_data_state", "ok", clock.wall_iso())
    hourly = complete_hours(data.to_hourly(readings), at)
    with db.transaction(conn):  # one commit per tick: fast, and a crash never leaves half a tick
        log_forecasts(conn, hourly, at, cfg)
        join_labels(conn, hourly, cfg)
    if at.hour == 0:
        decide(conn, at, cfg)
        h = health(conn, at, cfg)
        if h is not None and deployments.shadow(conn) is None:
            reason = trigger(conn, at, h, cfg)
            if reason:
                retrain(conn, feed, at, reason, cfg, track)


def catch_up(conn: sqlite3.Connection, now, feed: Feed | None = None, cfg: dict | None = None, track: bool = True,
             max_ticks: int | None = None) -> int:
    """Run every tick between the last one and `now` (field time). Returns how many ran."""
    cfg = cfg or params()
    now = pd.Timestamp(now)
    if now.tzinfo is not None:
        now = now.tz_convert(clock.field_tz()).tz_localize(None)
    deployments.ensure_first(conn)
    stored = db.kv_get(conn, LAST_TICK)
    if stored is None:
        first = conn.execute("SELECT MIN(serving_from) t FROM model_deployments").fetchone()["t"]
        if first is None:
            return 0
        stored = str(pd.Timestamp(first) - pd.Timedelta(hours=cfg["continual"]["tick_hours"]))
    step, at, done = pd.Timedelta(hours=cfg["continual"]["tick_hours"]), pd.Timestamp(stored), 0
    feed = feed or replay_feed()
    while at + step <= now and (max_ticks is None or done < max_ticks):
        at += step
        tick(conn, feed, at, cfg, track)
        db.kv_set(conn, LAST_TICK, str(at), clock.wall_iso())
        done += 1
    return done
