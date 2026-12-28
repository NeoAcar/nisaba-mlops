"""What is the shadow test worth?  python -m nisaba.ml.bad_release

Weekly retraining from 1 March to 1 April. The training of 15 March contains a mistake that
raises no error. The same month is run with and without the shadow test. Two mistakes
were chosen beforehand: a typo in the watering filter and a partly loaded history.
Writes reports/ml/bad_release.json.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from ..settings import PROJECT_ROOT

BAD_DAY, END = pd.Timestamp("2025-03-15"), "2025-04-01"
MISTAKES = {"none": "no mistake", "filter_typo": "watering filter 2.5 instead of 0.25",
            "partial_history": "only the last 20 days were loaded"}


def run(mistake: str, shadow_test: bool) -> dict:
    os.environ["OMP_NUM_THREADS"] = "2"
    with tempfile.TemporaryDirectory(prefix="nisaba-release-") as folder:
        os.environ["NISABA_VAR_DIR"] = folder
        from .. import db
        from ..settings import reset_settings
        from . import continual, deployments, params
        reset_settings()
        cfg = copy.deepcopy(params())
        cfg["continual"].update(policy="scheduled", shadow_test=shadow_test)
        correct = continual.retrain

        def retrain(conn, feed, at, reason, cfg, track=True):
            if at == BAD_DAY and mistake == "filter_typo":
                cfg = {**cfg, "features": {**cfg["features"], "jump_pct": 2.5}}
            if at == BAD_DAY and mistake == "partial_history":
                full = feed.training
                feed = continual.Feed(feed.live, lambda t: {n: h[h.index > t - pd.Timedelta(days=20)]
                                                            for n, h in full(t).items()})
            return correct(conn, feed, at, reason, cfg, track)

        continual.retrain = retrain
        try:
            conn = db.connect()
            db.init_db(conn)
            continual.catch_up(conn, END, cfg=cfg, track=False)
        finally:
            continual.retrain = correct
        log = pd.read_sql_query("SELECT * FROM forecast_log WHERE label_state = 'ok'", conn)
        versions = deployments.history(conn)
        bad = next(v for v in versions if v["trained_through"] == str(BAD_DAY))
        week = log[(log["origin"] >= str(BAD_DAY + pd.Timedelta(days=1))) & (log["origin"] < str(BAD_DAY + pd.Timedelta(days=8)))]
        served = week[week["role"] == "champion"]
        conn.close()
        return {"mistake": MISTAKES[mistake], "shadow_test": shadow_test, "version": bad["version"], "stage": bad["stage"],
                "decision": bad["decision"], "claimed_error_at_training": bad["expected_mae"],
                "error_served_in_following_week": round(float((served["actual"] - served["p50"]).abs().mean()), 4),
                "forecasts": len(served)}


def main() -> None:
    cases = [(m, g) for m in MISTAKES for g in (True, False)]
    with ProcessPoolExecutor(max_workers=6) as pool:
        results = [f.result() for f in [pool.submit(run, *c) for c in cases]]
    (PROJECT_ROOT / "reports" / "ml" / "bad_release.json").write_text(json.dumps(results, indent=2))
    print(pd.DataFrame(results).to_string(index=False))


if __name__ == "__main__":
    main()
