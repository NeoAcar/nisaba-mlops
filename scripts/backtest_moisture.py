"""Rolling-origin backtest of the soil-moisture forecast against simple baselines.

    python scripts/backtest_moisture.py

For each forecast origin (08:00 and 20:00 field time) the methods see only the
sensor history up to the origin and, for the covariate variant, the ECMWF run
that was published by then (archived runs cover 2025-02-20..03-20). Errors are
measured against the real sensor for the next 48 hours.

The product forecast answers "if nobody waters", so the main score uses windows
where the real series has no watering/rain jump; all windows are reported too.
Writes reports/moisture_backtest.json and reports/moisture_backtest.md.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NISABA_VAR_DIR", tempfile.mkdtemp(prefix="nisaba-backtest-"))
os.environ["NISABA_WEATHER_OFFLINE"] = "1"

from nisaba import clock, db, moisture_forecast as mf, sensors  # noqa: E402

HORIZON = 48
REPORT_HOURS = (6, 24, 48)


def origins(start: str, end: str) -> list[datetime]:
    tz = clock.field_tz()
    t = datetime.fromisoformat(start).replace(tzinfo=tz)
    stop = datetime.fromisoformat(end).replace(tzinfo=tz)
    out = []
    while t <= stop:
        out.append(t)
        t += timedelta(hours=12)
    return out


def baselines(context: pd.DataFrame) -> dict[str, np.ndarray]:
    last = float(context["target"].iloc[-1])
    dry = context["drying"].to_numpy()
    h = np.arange(1, HORIZON + 1)
    slope = (dry[-1] - dry[-25]) / 24
    day = dry[-24:] - dry[-25]          # last day's drying, repeated
    repeated = np.concatenate([day, day[-1] + day])[:HORIZON]
    return {"persistence": np.full(HORIZON, last),
            "linear drying (24 h slope)": last + slope * h,
            "repeat yesterday's drying": last + repeated}


def run(start: str, end: str, with_covariates: bool) -> dict:
    conn = db.connect()
    db.init_db(conn)
    model = mf.get_forecaster()
    series = sensors.frame()["soil_moisture_pct"].resample("1h").mean()
    series.index = series.index.tz_localize(None)
    errors: dict[str, list[np.ndarray]] = {}
    coverage, jumpy, used, skipped = [], [], 0, 0
    started = time.time()
    for as_of in origins(start, end):
        context = mf.hourly_history(as_of)
        origin = context["timestamp"].iloc[-1]
        actual = series.loc[origin + pd.Timedelta(hours=1): origin + pd.Timedelta(hours=HORIZON)].to_numpy()
        if len(actual) < HORIZON or len(context) < 72:
            skipped += 1
            continue
        future = mf.future_temperature(conn, origin, HORIZON, as_of) if with_covariates else None
        if with_covariates and future is None:
            skipped += 1
            continue
        preds = baselines(context)
        raw = mf.predict_drying(model, context, None, HORIZON, remove_jumps=False)
        preds["Chronos-2, raw series"] = raw["p50"].to_numpy()
        dry = mf.predict_drying(model, context, None, HORIZON)
        preds["Chronos-2, jumps removed"] = dry["p50"].to_numpy()
        main = dry  # the variant the product uses
        if with_covariates:
            cov = mf.predict_drying(model, context, future, HORIZON)
            preds["Chronos-2, jumps removed + forecast air temp."] = cov["p50"].to_numpy()
        coverage.append(((actual >= main["p10"].to_numpy()) & (actual <= main["p90"].to_numpy())).mean())
        jumpy.append(bool((np.diff(np.concatenate([[context["target"].iloc[-1]], actual])) > mf.JUMP_PCT).any()))
        for name, p in preds.items():
            errors.setdefault(name, []).append(np.abs(p - actual))
        used += 1
    jumpy_arr = np.array(jumpy)

    def table(mask):
        out = {}
        for name, errs in errors.items():
            e = np.array(errs)[mask]
            if len(e) == 0:
                continue
            out[name] = {"mae_1_48h": round(float(e.mean()), 4),
                         **{f"mae_{h}h": round(float(e[:, h - 1].mean()), 4) for h in REPORT_HOURS}}
        return out

    return {"origins_used": used, "origins_skipped": skipped, "window": [start, end],
            "covariates": with_covariates, "windows_with_jump": int(jumpy_arr.sum()),
            "no_jump_windows": table(~jumpy_arr), "all_windows": table(np.ones_like(jumpy_arr, dtype=bool)),
            "p10_p90_coverage_main": round(float(np.mean(coverage)), 3) if coverage else None,
            "seconds": round(time.time() - started, 1)}


def markdown(results: list[dict], model: str) -> str:
    lines = ["# Soil-moisture forecast backtest", "",
             f"Model: `{model}`, zero-shot (no training). Horizon {HORIZON} h, origins every 12 h. "
             "Errors are mean absolute errors in percentage points of volumetric soil moisture.", ""]
    for res in results:
        cov = "with archived ECMWF air-temperature forecasts" if res["covariates"] else "sensor history only"
        lines += [f"## {res['window'][0][:10]} to {res['window'][1][:10]} ({cov})", "",
                  f"{res['origins_used']} forecast origins ({res['windows_with_jump']} contain a watering or rain "
                  f"jump in the next 48 h). p10-p90 interval coverage of the product variant (jumps removed): "
                  f"{res['p10_p90_coverage_main']:.0%} (ideal 80 %).", ""]
        for label, key in (("Windows without watering/rain (what the product forecasts)", "no_jump_windows"),
                           ("All windows", "all_windows")):
            rows = res[key]
            if not rows:
                continue
            best = min(rows, key=lambda n: rows[n]["mae_1_48h"])
            lines += [f"**{label}**", "", "| Method | MAE 1-48 h | 6 h | 24 h | 48 h |", "|---|---|---|---|---|"]
            for name, m in sorted(rows.items(), key=lambda kv: kv[1]["mae_1_48h"]):
                mark = " **(best)**" if name == best else ""
                lines.append(f"| {name}{mark} | {m['mae_1_48h']:.3f} | {m['mae_6h']:.3f} | {m['mae_24h']:.3f} | "
                             f"{m['mae_48h']:.3f} |")
            lines.append("")
    lines += ["Watering and rain are not predictable from the sensor alone; the product forecast removes them "
              "and answers \"when does a row reach the review threshold if nobody waters\".", ""]
    return "\n".join(lines)


def main() -> None:
    results = [run("2025-02-21T08:00:00", "2025-03-18T08:00:00", with_covariates=True),
               run("2025-01-27T08:00:00", "2025-04-22T20:00:00", with_covariates=False)]
    model = mf.get_forecaster().version
    out = ROOT / "reports"
    (out / "moisture_backtest.json").write_text(json.dumps({"model": model, "results": results}, indent=2))
    (out / "moisture_backtest.md").write_text(markdown(results, model))
    print(markdown(results, model))


if __name__ == "__main__":
    main()
