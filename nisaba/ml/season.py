"""Replay the season after deployment (1 March - 25 April) through the real production loop.

    python -m nisaba.ml.season

Runs the same code as the worker, once per retraining policy, each with its own
database, and scores what the grower would have seen. The simple baselines and
Chronos-2 (a pretrained foundation model, the previous solution) forecast from
the same origins. Nothing here was used to choose the model or its settings.
Writes reports/ml/season.json.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from ..settings import PROJECT_ROOT

END = "2025-04-25 23:00"
POLICIES = ("frozen", "scheduled", "triggered")
NO_GATE = "scheduled_no_gate"  # weekly retraining, every new model goes live: what is the shadow test worth?
OUT = PROJECT_ROOT / "reports" / "ml"


def _scale_temperature(feed, since: pd.Timestamp, until: pd.Timestamp):
    """Fault drill: a gateway update reports Fahrenheit instead of Celsius for a few days."""
    original = feed.live

    def live(at, hours):
        frame = original(at, hours).copy()
        bad = (frame.index >= since) & (frame.index < until)
        for col in ("air_temp", "soil_temp"):
            frame.loc[bad, col] = frame.loc[bad, col] * 9 / 5 + 32
        return frame

    feed.live = live
    return feed


def simulate(policy: str, fault: bool = False) -> dict:
    """One policy over the whole season in a private database."""
    os.environ["OMP_NUM_THREADS"] = "2"
    with tempfile.TemporaryDirectory(prefix="nisaba-season-") as folder:
        os.environ["NISABA_VAR_DIR"] = folder
        from .. import db
        from ..settings import reset_settings
        from . import continual, deployments, params
        reset_settings()
        cfg = copy.deepcopy(params())
        cfg["continual"]["policy"] = policy.removesuffix("_no_gate")
        if policy == NO_GATE:
            cfg["continual"]["shadow_test"] = False
        feed = continual.replay_feed()
        if fault:
            feed = _scale_temperature(feed, pd.Timestamp("2025-03-10 09:00"), pd.Timestamp("2025-03-12 09:00"))
        conn = db.connect()
        db.init_db(conn)
        started = time.perf_counter()
        ticks = continual.catch_up(conn, "2025-03-16" if fault else END, feed, cfg, track=False)
        log = pd.read_sql_query("SELECT * FROM forecast_log", conn)
        out = {"policy": policy, "ticks": ticks, "seconds": round(time.perf_counter() - started, 1), "log": log,
               "versions": [{k: d[k] for k in ("version", "stage", "trained_through", "reason", "expected_mae",
                                               "serving_from", "serving_until", "decision")}
                            for d in deployments.history(conn)],
               "events": [{k: e[k] for k in ("field_time", "kind", "message")}
                          for e in reversed(deployments.events(conn, 500))]}
        conn.close()
        return out


def score(rows: pd.DataFrame, column: str = "p50") -> dict:
    err = (rows["actual"] - rows[column]).abs()
    return {"mae": round(float(err.mean()), 4),
            **{f"mae_{h}h": round(float(err[rows["horizon"] == h].mean()), 4) for h in (6, 24, 48)}}


def dry_warning(rows: pd.DataFrame, threshold: float, column: str) -> dict:
    """The decision the grower cares about: will the field fall below the review level within 24 h?"""
    near = rows[(rows["horizon"] <= 24) & (rows["base"] >= threshold)]
    g = near.groupby("origin")
    truth, warned = g["actual"].min() < threshold, g[column].min() < threshold
    hit = int((truth & warned).sum())
    return {"origins": len(truth), "dry_events": int(truth.sum()), "warnings": int(warned.sum()), "caught": hit,
            "recall": round(hit / truth.sum(), 3) if truth.any() else None,
            "precision": round(hit / warned.sum(), 3) if warned.any() else None}


def chronos(origins: list[pd.Timestamp], hourly: pd.DataFrame, jump_pct: float) -> pd.DataFrame:
    """Chronos-2 on the jump-free series, all origins in one batch."""
    from .. import moisture_forecast as mf
    from . import features as F
    dry, _ = F.drying(hourly, jump_pct)
    parts = [pd.DataFrame({"item_id": str(o), "timestamp": dry.loc[:o].index[-mf.CONTEXT_HOURS:],
                           "target": dry.loc[:o].to_numpy()[-mf.CONTEXT_HOURS:]}) for o in origins]
    model = mf.ChronosForecaster()
    out = model.pipeline.predict_df(pd.concat(parts), prediction_length=F.MAX_HORIZON, quantile_levels=[0.1, 0.5, 0.9])
    out["horizon"] = ((out["timestamp"] - pd.to_datetime(out["item_id"])) / pd.Timedelta(hours=1)).astype(int)
    out = out[out["horizon"].isin(F.HORIZONS)]
    shift = (hourly["moisture"] - dry).reindex(pd.to_datetime(out["item_id"])).to_numpy()
    return pd.DataFrame({"origin": out["item_id"].to_numpy(), "horizon": out["horizon"].to_numpy(),
                         **{f"chronos_{q}": out[c].to_numpy() + shift
                            for q, c in (("p10", "0.1"), ("p50", "0.5"), ("p90", "0.9"))}})


def robustness(cfg: dict) -> dict:
    """What sensor noise does to the first deployed model, and how it does on the second farm."""
    from . import data, features as F, model as M
    from .train import BUNDLE
    model, start = M.load(BUNDLE), pd.Timestamp(cfg["split"]["production_start"])
    farms, jump, rng = data.load_hourly(), cfg["features"]["jump_pct"], np.random.default_rng(0)
    result = {}
    for farm, hourly in farms.items():
        clean = F.usable(F.training_table({farm: hourly}, jump, 6))
        clean = clean[clean.index >= start]
        result[f"farm_{farm}"] = {"mae": round(float((clean["label"] - model.change(clean)).abs().mean()), 4),
                                  "persistence": round(float(clean["label"].abs().mean()), 4)}
        if farm != cfg["data"]["own_farm"]:
            continue
        for sigma in (0.02, 0.05, 0.1):
            noisy = hourly.copy()
            noisy["moisture"] += rng.normal(0, sigma, len(noisy))
            x = F.build(noisy, jump, origin_step=6)
            key = pd.MultiIndex.from_arrays([x.index, x["horizon"]])
            want = pd.MultiIndex.from_arrays([clean.index, clean["horizon"]])
            x = x[key.isin(want)]
            result[f"noise_{sigma}"] = {"mae": round(float(np.abs(clean["label"].to_numpy() - model.change(x)).mean()), 4)}
    return result


def main() -> None:
    from . import data, params, features as F
    cfg = params()
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=4) as pool:
        jobs = {p: pool.submit(simulate, p) for p in (*POLICIES, NO_GATE)}
        drill_job = pool.submit(simulate, "triggered", True)
        runs, drill = {p: j.result() for p, j in jobs.items()}, drill_job.result()

    hourly = data.load_hourly()[cfg["data"]["own_farm"]]
    logs = {p: r.pop("log") for p, r in runs.items()}
    drill.pop("log")
    base = logs["frozen"].query("role == 'champion' and label_state == 'ok'").copy()
    x = F.build(hourly, cfg["features"]["jump_pct"])
    x.index = x.index.astype(str)
    x = x.set_index("horizon", append=True)[["dried_24h", "same_hours_yesterday"]]
    base = base.join(x, on=["origin", "horizon"])
    base["linear"] = base["base"] + base["dried_24h"] / 24 * base["horizon"]
    base["yesterday"] = base["base"] + base["dried_24h"] * (np.ceil(base["horizon"] / 24) - 1) + base["same_hours_yesterday"]
    for p, frame in logs.items():
        champion = frame[frame["role"] == "champion"].set_index(["origin", "horizon"])
        for q in ("p10", "p50", "p90"):
            base[f"{p}_{q}"] = champion[q].reindex(pd.MultiIndex.from_frame(base[["origin", "horizon"]])).to_numpy()
    try:
        base = base.merge(chronos([pd.Timestamp(o) for o in base["origin"].unique()], hourly,
                                  cfg["features"]["jump_pct"]), on=["origin", "horizon"], how="left")
    except Exception as exc:  # noqa: BLE001 - the 478 MB comparison model is optional
        print(f"Chronos-2 skipped: {exc}")

    before = hourly.loc[:pd.Timestamp(cfg["split"]["production_start"]), "moisture"]
    threshold = float(before.quantile(0.10))
    named = {"persistence": "base", "linear drying": "linear", "repeat yesterday": "yesterday",
             "Chronos-2 zero-shot": "chronos_p50", "trained, frozen": "frozen_p50",
             "trained, weekly retraining": "scheduled_p50", "trained, triggered retraining": "triggered_p50",
             "trained, weekly, no shadow test": f"{NO_GATE}_p50"}
    named = {k: v for k, v in named.items() if v in base}
    month = base["origin"].str[:7].replace("2025-02", "2025-03")
    since = pd.to_datetime(base["origin"]).map(F.state_features(hourly, cfg["features"]["jump_pct"])["hours_since_wet"])
    slices = {"March": month == "2025-03", "April": month == "2025-04", "within 3 days of watering": since <= 72,
              "dry spell": since > 72, "horizon 1-12 h": base["horizon"] <= 12, "horizon 13-48 h": base["horizon"] > 12}
    low = {k: v.replace("p50", "p10") for k, v in named.items() if v.endswith("p50")}
    report = {
        "period": [cfg["split"]["production_start"], END], "origins": int(base["origin"].nunique()),
        "forecasts": len(base), "watered_windows_left_out": int((logs["frozen"]["label_state"] == "watered").sum()),
        "review_threshold_pct": round(threshold, 2),
        "methods": {k: score(base, v) for k, v in named.items()},
        "coverage_10_90": {k: round(float(((base["actual"] >= base[v]) &
                                           (base["actual"] <= base[v.replace("p10", "p90")])).mean()), 3)
                           for k, v in low.items()},
        "slices": {s: {"n": int(mask.sum()), **{k: score(base[mask], v)["mae"] for k, v in named.items()}}
                   for s, mask in slices.items()},
        "dry_warning_24h": {**{f"{k} (median)": dry_warning(base, threshold, v) for k, v in named.items()},
                            **{f"{k} (cautious, 10 %)": dry_warning(base, threshold, v) for k, v in low.items()}},
        "policies": runs, "unit_error_drill": drill, "robustness_v1": robustness(cfg),
        "seconds": round(time.perf_counter() - started, 1)}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "season.json").write_text(json.dumps(report, indent=2))
    base.to_parquet(PROJECT_ROOT / "data" / "processed" / "season_forecasts.parquet", index=False)
    print(pd.DataFrame(report["methods"]).T.to_string())
    print("coverage", report["coverage_10_90"])
    print(pd.DataFrame(report["slices"]).T.to_string())
    print(pd.DataFrame(report["dry_warning_24h"]).T.to_string())
    print(json.dumps(report["robustness_v1"]))
    for name, run in {**runs, "drill": drill}.items():
        print(name, run["ticks"], "ticks", run["seconds"], "s, trainings", len(run["versions"]) - 1)
    for e in drill["events"] + runs["triggered"]["events"]:
        print("  ", e["field_time"][:16], e["message"])
    print("total", report["seconds"], "s")


if __name__ == "__main__":
    main()
