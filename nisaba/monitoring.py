"""Operational monitoring computed from the shared SQLite store.

API, worker and assistant all write their logs to the database, so one query
layer serves the monitoring page, the /metrics endpoint (Prometheus text
format) and alert rules, regardless of which process produced the data.
"""
from __future__ import annotations

import json
import sqlite3

import pandas as pd
from datetime import timedelta
from statistics import mean

from . import analysis, clock, db, registry, sensors
from .ml import continual, deployments, params
from .settings import get_settings

WORKER_ALIVE_SECONDS = 30
BACKLOG_ALERT = 5
CONFIDENCE_DROP_ALERT = 0.10


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 2)


def _since(hours: float) -> str:
    return clock.iso(clock.utc_now() - timedelta(hours=hours))


def _ts(value: str):
    return clock.parse_time(value)


def requests_summary(conn: sqlite3.Connection, hours: float = 24) -> dict:
    rows = conn.execute("SELECT route, method, status, latency_ms, created_at FROM request_log").fetchall()
    cutoff = _ts(_since(hours))
    rows = [r for r in rows if _ts(r["created_at"]) >= cutoff]
    by_route: dict[str, list] = {}
    for r in rows:
        by_route.setdefault(f"{r['method']} {r['route']}", []).append(r)
    routes = []
    for route, items in sorted(by_route.items()):
        lat = [i["latency_ms"] for i in items]
        routes.append({"route": route, "count": len(items),
                       "errors_5xx": sum(1 for i in items if i["status"] >= 500),
                       "errors_4xx": sum(1 for i in items if 400 <= i["status"] < 500),
                       "p50_ms": percentile(lat, 0.5), "p95_ms": percentile(lat, 0.95)})
    lat_all = [r["latency_ms"] for r in rows]
    return {"window_hours": hours, "count": len(rows), "errors_5xx": sum(1 for r in rows if r["status"] >= 500),
            "p50_ms": percentile(lat_all, 0.5), "p95_ms": percentile(lat_all, 0.95), "routes": routes}


def jobs_summary(conn: sqlite3.Connection) -> dict:
    counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}
    oldest = conn.execute("SELECT MIN(created_at) t FROM jobs WHERE status = 'queued'").fetchone()["t"]
    runs = conn.execute("SELECT task, latency_ms FROM analysis_runs ORDER BY id DESC LIMIT 200").fetchall()
    latency = {}
    for task in analysis.TASKS:
        values = [r["latency_ms"] for r in runs if r["task"] == task]
        latency[task] = {"runs": len(values), "p50_ms": percentile(values, 0.5), "p95_ms": percentile(values, 0.95)}
    retried = conn.execute("SELECT COUNT(*) n FROM jobs WHERE attempts > 1").fetchone()["n"]
    return {
        "by_status": {s: counts.get(s, 0) for s in ("queued", "running", "succeeded", "failed")},
        "oldest_queued_age_s": round((clock.utc_now() - _ts(oldest)).total_seconds()) if oldest else None,
        "jobs_needing_retry": retried,
        "latency": latency,
        "recent_failures": [{k: j[k] for k in ("id", "media_id", "task", "attempts", "last_error", "finished_at")}
                            for j in analysis.list_jobs(conn, "failed", 5)],
        "armed_faults": analysis.faults(conn),
    }


def worker_summary(conn: sqlite3.Connection) -> dict:
    now = clock.utc_now()
    workers = []
    for r in conn.execute("SELECT * FROM worker_heartbeat ORDER BY seen_at DESC LIMIT 10"):
        age = (now - _ts(r["seen_at"])).total_seconds()
        workers.append({"worker": r["worker"], "state": r["state"], "seen_seconds_ago": round(age, 1),
                        "alive": age <= WORKER_ALIVE_SECONDS and r["state"] != "stopped"})
    return {"alive": any(w["alive"] for w in workers), "workers": workers}


def llm_summary(conn: sqlite3.Connection, hours: float = 24) -> dict:
    cutoff = _ts(_since(hours))
    rows = [r for r in conn.execute("SELECT * FROM llm_calls ORDER BY id DESC LIMIT 2000")
            if _ts(r["created_at"]) >= cutoff]
    ok = [r for r in rows if r["error"] is None]
    tools = conn.execute("SELECT tool, COUNT(*) n, SUM(is_error) errors, AVG(latency_ms) avg_ms "
                         "FROM tool_calls GROUP BY tool ORDER BY n DESC").fetchall()
    return {
        "window_hours": hours, "calls": len(rows), "errors": len(rows) - len(ok),
        "p50_ms": percentile([r["latency_ms"] for r in ok], 0.5),
        "p95_ms": percentile([r["latency_ms"] for r in ok], 0.95),
        "input_tokens": sum(r["input_tokens"] or 0 for r in ok),
        "output_tokens": sum(r["output_tokens"] or 0 for r in ok),
        "cache_hit_tokens": sum(r["cache_hit_tokens"] or 0 for r in ok),
        "last_error": next((r["error"][:160] for r in rows if r["error"]), None),
        "models": sorted({r["model"] for r in rows}),
        "tools": [{"tool": t["tool"], "calls": t["n"], "errors": t["errors"],
                   "avg_ms": round(t["avg_ms"], 1)} for t in tools],
    }


def model_quality(conn: sqlite3.Connection, window: int = 20) -> dict:
    """Prediction-confidence drift, user corrections and photo quality flags."""
    fruit = [json.loads(r["result"]) for r in
             conn.execute("SELECT result FROM analysis_runs WHERE task = 'fruit' ORDER BY id")]
    conf = [r["mean_detection_confidence"] for r in fruit if r.get("mean_detection_confidence") is not None]
    baseline = None
    report = get_settings().reports_dir / "evaluation.json"
    if report.is_file():
        baseline = json.loads(report.read_text()).get("fruit", {}).get("mean_detection_confidence")
    if baseline is None and len(conf) >= 2 * window:
        baseline = round(mean(conf[:window]), 4)
    recent = round(mean(conf[-window:]), 4) if conf else None
    leaf = [json.loads(r["result"]) for r in
            conn.execute("SELECT result FROM analysis_runs WHERE task = 'leaf' ORDER BY id DESC LIMIT ?", (window,))]
    corrections = conn.execute(
        "SELECT r.result, c.corrected_count FROM run_corrections c JOIN analysis_runs r ON r.id = c.run_id "
        "WHERE r.task = 'fruit' AND c.corrected_count IS NOT NULL").fetchall()
    deltas = [abs(json.loads(c["result"])["count"] - c["corrected_count"]) for c in corrections]
    total_runs = conn.execute("SELECT COUNT(*) n FROM analysis_runs").fetchone()["n"]
    corrected_runs = conn.execute("SELECT COUNT(DISTINCT run_id) n FROM run_corrections").fetchone()["n"]
    flags = [json.loads(r["quality"])["flags"] for r in
             conn.execute("SELECT quality FROM media ORDER BY id DESC LIMIT ?", (window,))]
    return {
        "fruit_confidence": {"baseline": baseline, "recent_mean": recent, "recent_runs": min(window, len(conf)),
                             "drop": round(baseline - recent, 4) if baseline is not None and recent is not None
                             else None},
        "leaf_low_confidence_rate": round(sum(1 for r in leaf if r["top_score"] < 0.6) / len(leaf), 3) if leaf else None,
        "leaf_runs_with_warnings": sum(1 for r in leaf if r.get("warnings")),
        "corrections": {"runs_corrected": corrected_runs, "runs_total": total_runs,
                        "rate": round(corrected_runs / total_runs, 3) if total_runs else None,
                        "fruit_count_mae_vs_corrections": round(mean(deltas), 3) if deltas else None},
        "photo_quality_flag_rate": round(sum(1 for f in flags if f) / len(flags), 3) if flags else None,
    }


def data_summary(conn: sqlite3.Connection) -> dict:
    now = clock.replay_now(conn)
    try:
        status = sensors.field_status(now)
        sensor = {k: status.get(k) for k in ("status", "latest_reading_time", "reading_age_minutes")}
        sensor["coverage"] = sensors.coverage()
    except Exception as exc:  # noqa: BLE001
        sensor = {"status": "error", "error": str(exc)}
    weather_rows = conn.execute("SELECT COUNT(*) n, MAX(fetched_at) last FROM weather_cache").fetchone()
    return {"replay_now": clock.iso(now), "sensor": sensor,
            "weather_cache": {"runs": weather_rows["n"], "last_fetched": weather_rows["last"]}}


def moisture_model(conn: sqlite3.Connection, detail: bool = False) -> dict:
    """Live health of the trained moisture model at the last tick of the production loop."""
    last = db.kv_get(conn, continual.LAST_TICK)
    out = {"last_tick": last, "sensor_check": db.kv_get(conn, "ml_data_state", "ok"), "health": None, "shadow": None}
    if last is None:
        return out
    at = min(pd.Timestamp(last), pd.Timestamp(clock.replay_now(conn)).tz_localize(None))
    out["health"] = continual.health(conn, at)
    challenger = deployments.shadow(conn)
    if challenger is not None:
        current = deployments.champion(conn, at)
        out["shadow"] = {"version": challenger["version"], "since": challenger["shadow_from"],
                         "reason": challenger["reason"],
                         "so_far": continual.compare(conn, current["version"], challenger["version"],
                                                     pd.Timestamp(challenger["shadow_from"]))}
    if detail:
        out["versions"] = [{k: v for k, v in d.items() if k not in ("path", "created_at")}
                           for d in deployments.history(conn)]
        out["events"] = deployments.events(conn)
        out["daily"] = [dict(r) for r in conn.execute(
            "SELECT substr(target_time, 1, 10) day, version, COUNT(*) forecasts, ROUND(AVG(ABS(actual - p50)), 4) mae, "
            "ROUND(AVG(ABS(actual - base)), 4) persistence_mae FROM forecast_log WHERE role = 'champion' "
            "AND label_state = 'ok' GROUP BY day, version ORDER BY day")]
        out["labels"] = {r["label_state"]: r["n"] for r in conn.execute(
            "SELECT label_state, COUNT(*) n FROM forecast_log WHERE role = 'champion' GROUP BY label_state")}
        out["settings"] = params()["continual"]
    return out


def overview(conn: sqlite3.Connection) -> dict:
    out = {
        "generated_at": clock.wall_iso(),
        "requests": requests_summary(conn),
        "jobs": jobs_summary(conn),
        "worker": worker_summary(conn),
        "llm": llm_summary(conn),
        "model_quality": model_quality(conn),
        "data": data_summary(conn),
        "moisture_model": moisture_model(conn),
        "models": registry.status_all(verify_hash=False),
    }
    out["alerts"] = alerts(out)
    return out


def alerts(o: dict) -> list[dict]:
    """`kind` is stable for clients that write their own text; `message` is the plain English version."""
    found = []

    def add(level: str, kind: str, message: str) -> None:
        found.append({"level": level, "kind": kind, "message": message})

    if not o["worker"]["alive"]:
        add("critical", "worker_down", "No live inference worker (no heartbeat in the last 30 s).")
    jobs = o["jobs"]
    if jobs["by_status"]["queued"] >= BACKLOG_ALERT:
        add("warning", "jobs_waiting", f"{jobs['by_status']['queued']} analysis jobs are waiting.")
    if jobs["recent_failures"]:
        add("warning", "jobs_failed", f"{jobs['by_status']['failed']} analysis job(s) failed; "
                      "see recent failures.")
    if o["data"]["sensor"].get("status") in ("stale", "no_data", "error"):
        add("warning", "sensor", f"Sensor feed is {o['data']['sensor'].get('status')} at the "
                      "current replay time.")
    if o["llm"]["errors"]:
        add("warning", "assistant", f"{o['llm']['errors']} assistant LLM call(s) failed in 24 h. "
                      f"Last: {o['llm']['last_error']}")
    if o["requests"]["errors_5xx"]:
        add("warning", "api_errors", f"{o['requests']['errors_5xx']} API 5xx responses in 24 h.")
    drop = o["model_quality"]["fruit_confidence"]["drop"]
    if drop is not None and drop > CONFIDENCE_DROP_ALERT:
        add("warning", "photo_confidence", f"Fruit detection confidence fell by {drop:.2f} versus the "
                      "baseline; recent photos may differ from the evaluation set.")
    rate = o["model_quality"]["photo_quality_flag_rate"]
    if rate is not None and rate > 0.5:
        add("info", "photo_quality", "Over half of recent photos have quality flags (dark/blurry).")
    mm = o["moisture_model"]
    if mm["sensor_check"] != "ok":
        add("critical", "sensor_rejected", f"Live sensor data was rejected ({mm['sensor_check']}). Moisture "
                      "forecasts and retraining are paused. Check the probe and the gateway's units.")
    h, limits = mm["health"], params()["continual"]
    if h and h["error_ratio"] is not None and h["error_ratio"] >= limits["mae_ratio"]:
        add("warning", "model_error", f"Moisture forecast error is {h['error_ratio']:.1f}x the expected "
                      f"level (v{h['version']}). A challenger is trained automatically; see the Model page of the operators' site.")
    if h and len(h["drift"]["drifted"]) >= limits["drift_features"]:
        add("info", "model_drift", f"Inputs of the moisture model have shifted since training: "
                      f"{', '.join(h['drift']['drifted'])}.")
    if not all(m["ok"] for m in o["models"] if not m["optional"]):
        add("critical", "model_file", "A pinned model file is missing or has the wrong size.")
    return found


def prometheus(conn: sqlite3.Connection) -> str:
    o = overview(conn)
    lines = []

    def metric(name: str, value, help_text: str, labels: dict | None = None, kind: str = "gauge"):
        if value is None:
            return
        if not any(line.startswith(f"# HELP {name} ") for line in lines):
            lines.append(f"# HELP {name} {help_text}")
            lines.append(f"# TYPE {name} {kind}")
        label = "" if not labels else "{" + ",".join(f'{k}="{v}"' for k, v in labels.items()) + "}"
        lines.append(f"{name}{label} {value}")

    metric("nisaba_build_info", 1, "Release that is running", {"release": get_settings().release})
    metric("nisaba_field_time_seconds", int(_ts(o["data"]["replay_now"]).timestamp()), "Field time (Unix seconds)")
    for status, n in o["jobs"]["by_status"].items():
        metric("nisaba_jobs", n, "Analysis jobs by status", {"status": status})
    for task, lat in o["jobs"]["latency"].items():
        metric("nisaba_analysis_latency_p95_ms", lat["p95_ms"], "p95 analysis latency (last 200 runs)", {"task": task})
    metric("nisaba_worker_alive", int(o["worker"]["alive"]), "1 if a worker heartbeat is recent")
    metric("nisaba_http_requests_24h", o["requests"]["count"], "API requests in the last 24 h")
    metric("nisaba_http_5xx_24h", o["requests"]["errors_5xx"], "API 5xx responses in the last 24 h")
    metric("nisaba_http_latency_p95_ms", o["requests"]["p95_ms"], "p95 API latency in the last 24 h")
    metric("nisaba_llm_calls_24h", o["llm"]["calls"], "Assistant LLM calls in the last 24 h")
    metric("nisaba_llm_errors_24h", o["llm"]["errors"], "Failed assistant LLM calls in the last 24 h")
    metric("nisaba_llm_latency_p95_ms", o["llm"]["p95_ms"], "p95 LLM latency in the last 24 h")
    metric("nisaba_llm_tokens_24h", o["llm"]["input_tokens"], "LLM tokens in the last 24 h", {"kind": "input"})
    metric("nisaba_llm_tokens_24h", o["llm"]["output_tokens"], "LLM tokens in the last 24 h", {"kind": "output"})
    fc = o["model_quality"]["fruit_confidence"]
    metric("nisaba_fruit_confidence_recent", fc["recent_mean"], "Mean detection confidence, recent fruit runs")
    metric("nisaba_fruit_confidence_baseline", fc["baseline"], "Mean detection confidence on the evaluation set")
    metric("nisaba_correction_rate", o["model_quality"]["corrections"]["rate"], "Share of runs corrected by growers")
    sensor = o["data"]["sensor"]
    metric("nisaba_sensor_reading_age_minutes", sensor.get("reading_age_minutes"), "Age of latest replayed reading")
    mm, h = o["moisture_model"], o["moisture_model"]["health"]
    metric("nisaba_moisture_data_ok", int(mm["sensor_check"] == "ok"), "1 if live sensor data passes its checks")
    if h:
        metric("nisaba_moisture_model_version", h["version"], "Version of the moisture model in service")
        metric("nisaba_moisture_mae_live", h["live"].get("mae"), "Error on forecasts whose outcome is known, 7 days")
        metric("nisaba_moisture_mae_expected", h["expected_mae"], "Error measured on held-out days at training time")
        limits = params()["continual"]
        metric("nisaba_moisture_mae_trigger", round(h["expected_mae"] * limits["mae_ratio"], 4),
               "Live error at which the model is retrained")
        metric("nisaba_moisture_input_ks_limit", limits["drift_ks"], "KS distance that counts as drift")
        metric("nisaba_moisture_coverage_live", h["live"].get("coverage"), "Share of outcomes inside the 10-90 % band")
        for name, v in h["drift"]["features"].items():
            metric("nisaba_moisture_input_ks", v["ks"], "KS distance of live inputs to training inputs",
                   {"feature": name, "used_by_model": "yes" if v["used_by_model"] else "no"})
    if mm["shadow"]:
        metric("nisaba_moisture_shadow_version", mm["shadow"]["version"], "Version of the challenger in shadow")
    for stage, n in conn.execute("SELECT stage, COUNT(*) FROM model_deployments GROUP BY stage"):
        metric("nisaba_moisture_versions", n, "Model versions by stage", {"stage": stage})
    metric("nisaba_alerts", len(o["alerts"]), "Active alert count")
    for a in o["alerts"]:
        metric("nisaba_alert", 1, "Active alerts by kind", {"kind": a["kind"], "level": a["level"]})
    return "\n".join(lines) + "\n"
