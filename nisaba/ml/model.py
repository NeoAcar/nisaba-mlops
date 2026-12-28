"""The trained model bundle: point forecast, uncertainty band, drift reference, checksum."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ..errors import Unavailable
from . import features as F

KINDS = ("ridge", "gbdt", "blend")


def make_estimators(kind: str, cfg: dict) -> list:
    if kind not in KINDS:
        raise ValueError(f"Unknown model kind {kind!r}")
    ridge = make_pipeline(StandardScaler(), Ridge(alpha=cfg["ridge_alpha"]))
    # absolute-error loss: the target is the median path and rare sensor spikes should not dominate
    gbdt = HistGradientBoostingRegressor(loss="absolute_error", random_state=cfg["seed"], **cfg["gbdt"])
    return {"ridge": [ridge], "gbdt": [gbdt], "blend": [ridge, gbdt]}[kind]


@dataclass
class MoistureModel:
    kind: str
    estimators: list
    trained_through: str                      # labels up to this field time were used
    band: dict[int, tuple[float, float]]      # horizon -> (10 %, 90 %) quantile of (actual - predicted)
    expected_mae: float                       # error on the newest held-out days, the yardstick in production
    reference: pd.DataFrame                   # sample of training inputs, compared with live inputs
    info: dict = field(default_factory=dict)

    def change(self, x: pd.DataFrame) -> np.ndarray:
        """Predicted moisture change; the blend is the plain mean of its members."""
        return np.mean([e.predict(x[F.FEATURES]) for e in self.estimators], axis=0)

    def predict(self, x: pd.DataFrame) -> pd.DataFrame:
        p = self.change(x)
        h = x["horizon"].astype(int)
        base = x["moisture"].to_numpy()
        low = base + p + h.map(lambda k: self.band[k][0]).to_numpy()
        high = base + p + h.map(lambda k: self.band[k][1]).to_numpy()
        mid = base + p
        return pd.DataFrame({"horizon": h.to_numpy(), "p10": np.minimum(low, mid), "p50": mid,
                             "p90": np.maximum(high, mid)}, index=x.index)

    def hourly_path(self, x: pd.DataFrame, horizon: int) -> pd.DataFrame:
        """Every hour 1..horizon from the predicted horizons (straight lines between them)."""
        out = self.predict(x)
        knots = np.concatenate([[0], out["horizon"]])
        start = float(x["moisture"].iloc[0])
        hours = np.arange(1, horizon + 1)
        return pd.DataFrame({"hour": hours, **{q: np.interp(hours, knots, np.concatenate([[start], out[q]]))
                                               for q in ("p10", "p50", "p90")}})


def save(model: MoistureModel, folder: Path) -> str:
    """Write model.joblib and model.json; returns the SHA-256 that loading will require."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "model.joblib"
    joblib.dump(model, path, compress=3)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    card = {"kind": model.kind, "trained_through": model.trained_through, "expected_mae": model.expected_mae,
            "sha256": digest, "features": F.FEATURES, "horizons": F.HORIZONS,
            "band_10_90": {str(k): [round(v[0], 4), round(v[1], 4)] for k, v in model.band.items()}, **model.info}
    (folder / "model.json").write_text(json.dumps(card, indent=2), encoding="utf-8")
    return digest


def load(folder: Path, sha256: str | None = None) -> MoistureModel:
    """joblib files can run code when opened, so the checksum is compared before reading the file."""
    path = Path(folder) / "model.joblib"
    if not path.is_file():
        raise Unavailable(f"No trained moisture model in {folder}; run `dvc repro`")
    expected = sha256 or json.loads((Path(folder) / "model.json").read_text())["sha256"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise Unavailable(f"{path} does not match its recorded checksum")
    return joblib.load(path)
