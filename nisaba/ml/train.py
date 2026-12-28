"""Train and select the moisture model.

    python -m nisaba.ml.train            # fit the configured model, write models/moisture
    python -m nisaba.ml.train --search   # compare baselines, model kinds, features and training farms

All choices are made on data before `split.production_start` with time-ordered
folds. A training row is used only if its label was already known at the
training time (origin + horizon <= cutoff), so no future moisture leaks in.
Every run is logged to MLflow with its parameters, metrics and data version.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..settings import PROJECT_ROOT, get_settings
from . import data, params
from . import features as F
from . import model as M

BUNDLE = PROJECT_ROOT / "models" / "moisture"
EXPERIMENT = "moisture-forecast"
MODEL_NAME = "nisaba-moisture"


# ------------------------------------------------------------------ baselines (no training)

def baseline_change(x: pd.DataFrame, name: str) -> np.ndarray:
    if name == "persistence":
        return np.zeros(len(x))
    if name == "linear":
        return (x["dried_24h"] / 24 * x["horizon"]).to_numpy()
    if name == "yesterday":  # full days first, then the matching clock hours
        return (x["dried_24h"] * (np.ceil(x["horizon"] / 24) - 1) + x["same_hours_yesterday"]).to_numpy()
    raise ValueError(name)


BASELINES = ("persistence", "linear", "yesterday")


# ------------------------------------------------------------------ fitting

def known(table: pd.DataFrame, cutoff: pd.Timestamp, cfg: dict) -> pd.DataFrame:
    rows = table[table["label_time"] <= cutoff]
    return rows if cfg["train"]["farms"] == "both" else rows[rows["farm"] == cfg["data"]["own_farm"]]


def _fit_estimators(kind: str, rows: pd.DataFrame, cfg: dict, columns: list[str] = F.FEATURES) -> list:
    return [e.fit(rows[columns], rows["label"]) for e in M.make_estimators(kind, cfg["train"])]


def _predict(estimators: list, x: pd.DataFrame, columns: list[str] = F.FEATURES) -> np.ndarray:
    return np.mean([e.predict(x[columns]) for e in estimators], axis=0)


def fit(table: pd.DataFrame, cutoff: pd.Timestamp, cfg: dict, kind: str | None = None) -> M.MoistureModel:
    """Fit on everything known at `cutoff`. The newest days first act as a held-out set for the band."""
    kind = kind or cfg["train"]["model"]
    rows = known(table, cutoff, cfg)
    split = cutoff - pd.Timedelta(days=cfg["train"]["calibration_days"])
    held_out = rows[rows.index > split]
    held_out = held_out[held_out["farm"] == cfg["data"]["own_farm"]]
    first = _fit_estimators(kind, known(table, split, cfg), cfg)
    residual = held_out["label"] - _predict(first, held_out)
    band = {}
    for h in F.HORIZONS:  # pool neighbouring horizons: one horizon alone has few independent windows
        near = residual[(held_out["horizon"] - h).abs() <= max(3, h * 0.15)]
        band[h] = (min(0.0, float(near.quantile(0.1))), max(0.0, float(near.quantile(0.9))))
    final = _fit_estimators(kind, rows, cfg)
    own = rows[rows["farm"] == cfg["data"]["own_farm"]]
    reference = own[own["horizon"] == F.HORIZONS[0]][F.MONITORED].astype("float32")
    return M.MoistureModel(kind=kind, estimators=final, trained_through=str(cutoff), band=band,
                           expected_mae=round(float(residual.abs().mean()), 4), reference=reference,
                           info={"rows": len(rows), "farms": cfg["train"]["farms"],
                                 "baseline_mae": round(float(held_out["label"].abs().mean()), 4)})


# ------------------------------------------------------------------ validation

def folds(cfg: dict) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    end = pd.Timestamp(cfg["split"]["production_start"])
    days = pd.Timedelta(days=cfg["split"]["cv_fold_days"])
    return [(end - (i + 1) * days, end - i * days) for i in reversed(range(cfg["split"]["cv_folds"]))]


def cross_validate(table: pd.DataFrame, cfg: dict, kind: str, columns: list[str] = F.FEATURES) -> dict:
    """MAE on the own farm over expanding, time-ordered folds."""
    errors = []
    for start, end in folds(cfg):
        test = table[(table.index >= start) & (table["label_time"] <= end)
                     & (table["farm"] == cfg["data"]["own_farm"])]
        if kind in BASELINES:
            p = baseline_change(test, kind)
        else:
            p = _predict(_fit_estimators(kind, known(table, start, cfg), cfg, columns), test, columns)
        errors.append(pd.DataFrame({"e": np.abs(test["label"] - p), "h": test["horizon"], "fold": str(start.date())}))
    e = pd.concat(errors)
    return {"mae": round(float(e["e"].mean()), 4), "mae_24h": round(float(e[e["h"] == 24]["e"].mean()), 4),
            "mae_48h": round(float(e[e["h"] == 48]["e"].mean()), 4),
            "fold_mae": {k: round(float(v), 4) for k, v in e.groupby("fold")["e"].mean().items()}}


# ------------------------------------------------------------------ MLflow

def mlflow_client():
    """Local MLflow (SQLite + files under var/) unless MLFLOW_TRACKING_URI points to a server."""
    import logging
    import os
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    os.environ.setdefault("GIT_PYTHON_REFRESH", "quiet")
    import mlflow
    for name in ("alembic", "mlflow"):
        logging.getLogger(name).setLevel(logging.WARNING)
    var = get_settings().db_path.parent
    var.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI") or f"sqlite:///{var / 'mlflow.db'}")
    if mlflow.get_experiment_by_name(EXPERIMENT) is None:
        mlflow.create_experiment(EXPERIMENT, artifact_location=os.environ.get("NISABA_MLFLOW_ARTIFACTS")
                                 or (var / "mlflow-artifacts").as_uri())
    mlflow.set_experiment(EXPERIMENT)
    return mlflow


def data_version(table: pd.DataFrame) -> str:
    return hashlib.sha256(pd.util.hash_pandas_object(table[["label", "farm"]]).values.tobytes()).hexdigest()[:12]


def log_params(mlflow, cfg: dict, kind: str) -> None:
    mlflow.log_params({"model": kind, "farms": cfg["train"]["farms"], "ridge_alpha": cfg["train"]["ridge_alpha"],
                       **{f"gbdt_{k}": v for k, v in cfg["train"]["gbdt"].items()},
                       "jump_pct": cfg["features"]["jump_pct"]})


# ------------------------------------------------------------------ search

def _with(cfg: dict, **train) -> dict:
    return {**cfg, "train": {**cfg["train"], **train}}


def experiments(cfg: dict) -> list[tuple[str, dict, str, list[str]]]:
    kind = cfg["train"]["model"]
    runs = [(f"baseline: {b}", cfg, b, F.FEATURES) for b in BASELINES]
    runs += [(f"model: {k}", cfg, k, F.FEATURES) for k in M.KINDS]
    runs += [("train on own farm only", _with(cfg, farms="own"), kind, F.FEATURES)]
    for leaves, rate in ((3, 0.04), (6, 0.04), (16, 0.04), (4, 0.08)):
        runs.append((f"gbdt leaves={leaves} rate={rate}",
                     _with(cfg, gbdt={**cfg["train"]["gbdt"], "max_leaf_nodes": leaves, "learning_rate": rate}),
                     "gbdt", F.FEATURES))
    for alpha in (1.0, 100.0):
        runs.append((f"ridge alpha={alpha:g}", _with(cfg, ridge_alpha=alpha), "ridge", F.FEATURES))
    groups = {"watering history": ["hours_since_wet", "wet_72h"],
              "clock hours": ["origin_sin", "origin_cos", "target_sin", "target_cos"],
              "drying history": [*[f"dried_{k}h" for k in F.LAGS], "same_hours_yesterday"]}
    runs += [(f"without {g}", cfg, kind, [c for c in F.FEATURES if c not in cols]) for g, cols in groups.items()]
    runs += [("with moisture level", cfg, kind, [*F.FEATURES, "moisture"]),
             ("with weather levels", cfg, kind, [*F.FEATURES, *F.LEVELS[1:]])]
    return runs


def search(table: pd.DataFrame, cfg: dict) -> list[dict]:
    mlflow = mlflow_client()
    results, version = [], data_version(table)
    with mlflow.start_run(run_name="offline search"):
        for name, run_cfg, kind, columns in experiments(cfg):
            started = time.perf_counter()
            score = cross_validate(table, run_cfg, kind, columns)
            seconds = round(time.perf_counter() - started, 2)
            with mlflow.start_run(run_name=name, nested=True):
                log_params(mlflow, run_cfg, kind)
                mlflow.set_tags({"stage": "search", "data_version": version, "features": len(columns)})
                mlflow.log_metrics({k: v for k, v in score.items() if k != "fold_mae"} | {"seconds": seconds})
            results.append({"name": name, "model": kind, **score, "seconds": seconds})
    return results


# ------------------------------------------------------------------ command line

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--search", action="store_true")
    args = parser.parse_args()
    cfg = params()
    table = F.usable(F.training_table(data.load_hourly(), cfg["features"]["jump_pct"],
                                      cfg["features"]["origin_step_hours"]))
    reports = PROJECT_ROOT / "reports" / "ml"
    reports.mkdir(parents=True, exist_ok=True)
    if args.search:
        table = table[table["label_time"] <= pd.Timestamp(cfg["split"]["production_start"])]
        results = search(table, cfg)
        (reports / "search.json").write_text(json.dumps(results, indent=2))
        print(pd.DataFrame(results).drop(columns="fold_mae").to_string(index=False))
        return
    cutoff = pd.Timestamp(cfg["split"]["production_start"])
    model = fit(table, cutoff, cfg)
    model.info["data_version"] = data_version(table[table["label_time"] <= cutoff])
    M.save(model, BUNDLE)
    print(f"{model.kind} trained through {model.trained_through}: held-out MAE {model.expected_mae} "
          f"(persistence {model.info['baseline_mae']}) -> {BUNDLE}")


if __name__ == "__main__":
    main()
