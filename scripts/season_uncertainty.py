"""How sure are the season results?  python scripts/season_uncertainty.py

Reads the forecasts written by the `season` stage. Whole weeks are resampled (errors of
neighbouring days are related), and the result is repeated without 21-23 April, when the
soil went from its wettest state of the season down by 5.6 points in a day.
Writes reports/ml/uncertainty.json.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
NAMES = {"no change": "base", "Chronos-2": "chronos_p50", "never retrained": "frozen_p50",
         "weekly": "scheduled_p50", "triggered": "triggered_p50", "weekly, no shadow test": "scheduled_no_gate_p50"}
d = pd.read_parquet(ROOT / "data" / "processed" / "season_forecasts.parquet")
errors = pd.DataFrame({k: (d["actual"] - d[v]).abs() for k, v in NAMES.items()})
origin = pd.to_datetime(d["origin"])
week = ((origin - origin.min()).dt.days // 7).to_numpy()
drainage = origin.dt.strftime("%Y-%m-%d").isin(["2025-04-21", "2025-04-22", "2025-04-23"]).to_numpy()


def reduction(mask, ours: str, other: str, seed: int = 0) -> dict:
    g = errors[mask].groupby(week[mask])[[ours, other]].sum().to_numpy()
    picks = np.random.default_rng(seed).integers(0, len(g), (5000, len(g)))
    s = g[picks].sum(axis=1)
    low, high = np.percentile(1 - s[:, 0] / s[:, 1], [2.5, 97.5])
    return {"reduction": round(1 - g[:, 0].sum() / g[:, 1].sum(), 3), "low": round(low, 3), "high": round(high, 3)}


report = {}
for label, mask in (("all days", np.ones(len(d), bool)), ("without 21-23 April", ~drainage)):
    report[label] = {"forecasts": int(mask.sum()), "mae": errors[mask].mean().round(3).to_dict(),
                     "never retrained vs no change": reduction(mask, "never retrained", "no change"),
                     "never retrained vs Chronos-2": reduction(mask, "never retrained", "Chronos-2"),
                     "triggered vs never retrained": reduction(mask, "triggered", "never retrained"),
                     "weekly vs never retrained": reduction(mask, "weekly", "never retrained"),
                     "weekly vs weekly without shadow test": reduction(mask, "weekly", "weekly, no shadow test")}
april = (origin >= "2025-04-01").to_numpy()
report["share of April error on 21-23 April"] = round(errors["never retrained"][drainage].sum() / errors["never retrained"][april].sum(), 3)
report["April without 21-23"] = round(errors["never retrained"][april & ~drainage].mean(), 3)
(ROOT / "reports" / "ml" / "uncertainty.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=1))
