"""Lifecycle of the one model this project trains: the soil-moisture (drying) forecaster.

data.py        unpack the public dataset, check it, resample to hours
features.py    the single feature definition used by training and by serving
model.py       the trained bundle: predict, uncertainty band, save/load with checksum
train.py       baselines, candidates, time-ordered validation, MLflow tracking
deployments.py which model version served when (champion, shadow, retired)
continual.py   the production loop: log, label, monitor, retrain, shadow, promote or reject
"""
from __future__ import annotations

from functools import lru_cache

import yaml

from ..settings import PROJECT_ROOT


@lru_cache(maxsize=1)
def params() -> dict:
    return yaml.safe_load((PROJECT_ROOT / "params.yaml").read_text(encoding="utf-8"))
