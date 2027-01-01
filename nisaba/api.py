"""REST API (FastAPI). Run with:  uvicorn nisaba.api:app

All writes accept an `Idempotency-Key` header so a client retry (double click,
network timeout) returns the original record instead of creating a duplicate.
"""
from __future__ import annotations

import hmac
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, Literal

import pandas as pd
from fastapi import Depends, FastAPI, File, Form, Header, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import (access, analysis, clock, db, estimates, knowledge, media, moisture_forecast, monitoring, records, registry, scorecard,
               sensors, twin, weather, worker)
from .agent import agent
from .errors import InvalidInput, NisabaError, NotFound
from .ml import continual, deployments
from .settings import get_settings

log = logging.getLogger("nisaba.api")
_local = threading.local()


def get_conn():
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = db.connect()
        _local.conn = conn
    return conn


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = db.connect()
    db.init_db(conn)
    records.ensure_field(conn)
    deployments.ensure_first(conn)
    conn.close()
    stop = worker.start_background() if os.environ.get("NISABA_INLINE_WORKER") == "1" else None
    yield
    if stop is not None:
        stop.set()


app = FastAPI(title="Nisaba API", version="1.0.0", lifespan=lifespan,
              description="Smart agricultural monitoring for one tomato field.")


@app.middleware("http")
async def log_requests(request: Request, call_next):
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        path = getattr(route, "path", None) or "unmatched"
        if path not in ("/metrics", "/health"):
            try:
                get_conn().execute(
                    "INSERT INTO request_log(method, route, status, latency_ms, created_at) VALUES (?, ?, ?, ?, ?)",
                    (request.method, path, status, round((time.perf_counter() - started) * 1000, 1),
                     clock.wall_iso()))
            except Exception as exc:  # noqa: BLE001 - logging must never break a request
                log.warning("request log failed: %s", exc)


OPEN_PATHS = {"/health", "/ready"}


@app.middleware("http")
async def require_key(request: Request, call_next):
    """With NISABA_API_KEY set, every route except the health checks needs the X-API-Key header.

    With NISABA_ADMIN_KEY set, the routes for operators (nisaba/access.py) need that key; it opens all others too.
    """
    s, path = get_settings(), request.url.path
    operator = bool(s.admin_key) and access.operator_only(request.method, path)
    if path not in OPEN_PATHS and (operator or s.api_key):
        sent = request.headers.get("x-api-key", "").encode()
        allowed = [k for k in (s.admin_key, None if operator else s.api_key) if k]
        if not any([hmac.compare_digest(sent, k.encode()) for k in allowed]):
            return JSONResponse(status_code=401, content={"error": "Missing or wrong X-API-Key", "type": "Unauthorized"})
    return await call_next(request)


@app.exception_handler(NisabaError)
async def nisaba_error(_: Request, exc: NisabaError):
    return JSONResponse(status_code=exc.status_code, content={"error": str(exc), "type": type(exc).__name__})


# --------------------------------------------------------------------------- health

@app.get("/health")
def health():
    return {"status": "ok", "release": get_settings().release}


@app.get("/ready")
def ready(conn=Depends(get_conn)):
    models = registry.status_all(verify_hash=False)
    w = monitoring.worker_summary(conn)
    ok = all(m["ok"] for m in models if not m["optional"])
    return JSONResponse(status_code=200 if ok else 503,
                        content={"ready": ok, "models_ok": ok, "worker_alive": w["alive"]})


# --------------------------------------------------------------------------- field, clock, environment

class ProfileChanges(BaseModel):
    changes: dict[str, Any]


@app.get("/field/profile")
def get_profile(conn=Depends(get_conn)):
    return records.get_profile(conn)


@app.patch("/field/profile")
def patch_profile(body: ProfileChanges, conn=Depends(get_conn)):
    return records.update_profile(conn, body.changes, source="api")


@app.get("/field/profile/history")
def get_profile_history(conn=Depends(get_conn)):
    return records.profile_history(conn)


class ClockBody(BaseModel):
    now: str | None = None
    advance_hours: float | None = None


@app.get("/clock")
def get_clock(conn=Depends(get_conn)):
    return {"replay_now": clock.iso(clock.replay_now(conn)), "timezone": get_settings().field_timezone,
            "sensor_coverage": sensors.coverage()}


@app.post("/clock")
def set_clock(body: ClockBody, conn=Depends(get_conn)):
    if body.now:
        clock.set_replay_now(conn, body.now)
    if body.advance_hours:
        clock.advance_replay(conn, body.advance_hours)
    return get_clock(conn)


@app.get("/field/status")
def field_status(conn=Depends(get_conn)):
    return sensors.field_status(clock.replay_now(conn))


@app.get("/twin")
def field_twin(conn=Depends(get_conn)):
    """Digital twin snapshot: per-row moisture, crop stage, fruit and alerts at the current field time."""
    return twin.snapshot(conn)


@app.get("/season")
def season_so_far(conn=Depends(get_conn)):
    """Water and crop of each row since transplanting, compared with the other rows."""
    return scorecard.scorecard(conn)


@app.get("/forecast/moisture")
def forecast_moisture(row: int | None = Query(None, ge=1), horizon_hours: int = Query(48, ge=1, le=48),
                      conn=Depends(get_conn)):
    """Soil-moisture forecast for the field and each row, assuming no watering."""
    return moisture_forecast.forecast_rows(conn, clock.replay_now(conn), horizon_hours, row)


@app.get("/handbook/search")
def handbook_search(q: str = Query(..., min_length=2), k: int = Query(3, ge=1, le=6)):
    return knowledge.search(q, k)


@app.get("/field/sensors")
def sensor_series(hours: int = 48, conn=Depends(get_conn)):
    return {"as_of": clock.iso(clock.replay_now(conn)), "series": sensors.series(clock.replay_now(conn), hours)}


@app.get("/weather/forecast")
def weather_forecast(horizon_hours: int = 48, conn=Depends(get_conn)):
    return weather.forecast(conn, clock.replay_now(conn), horizon_hours)


# --------------------------------------------------------------------------- diary events

class EventBody(BaseModel):
    kind: Literal["irrigation", "harvest", "sample_weight", "observation"]
    occurred_at: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class CorrectionBody(BaseModel):
    changes: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = None


@app.post("/events", status_code=201)
def create_event(body: EventBody, idempotency_key: str | None = Header(None), conn=Depends(get_conn)):
    return records.record_event(conn, body.kind, body.data, occurred_at=body.occurred_at, source="form",
                                idempotency_key=idempotency_key)


@app.get("/events")
def list_events(kind: str | None = None, start: str | None = None, end: str | None = None,
                limit: int = Query(50, le=500), include_deleted: bool = False, conn=Depends(get_conn)):
    return records.list_events(conn, kind, start, end, limit, include_deleted)


@app.get("/events/{event_id}")
def get_event(event_id: int, conn=Depends(get_conn)):
    return {**records.get_event(conn, event_id), "corrections": records.event_corrections(conn, event_id)}


@app.post("/events/{event_id}/corrections")
def correct_event(event_id: int, body: CorrectionBody, conn=Depends(get_conn)):
    return records.correct_event(conn, event_id, body.changes, reason=body.reason, source="form")


@app.get("/irrigation/summary")
def irrigation_summary(start: str | None = None, end: str | None = None, conn=Depends(get_conn)):
    return records.irrigation_summary(conn, start, end)


# --------------------------------------------------------------------------- photos and analyses

@app.post("/media", status_code=201)
async def upload_media(file: UploadFile = File(...), kind_hint: str = Form("unknown"),
                       sample_id: str | None = Form(None), sample_unit: str | None = Form(None),
                       sample_amount: float | None = Form(None), row_number: int | None = Form(None),
                       capture_time: str | None = Form(None), note: str | None = Form(None),
                       conn=Depends(get_conn)):
    data = await file.read(get_settings().max_upload_bytes + 1)
    return media.save_media(conn, data, filename=file.filename, kind_hint=kind_hint, sample_id=sample_id,
                            sample_unit=sample_unit or None, sample_amount=sample_amount, row_number=row_number,
                            capture_time=capture_time or None, note=note)


@app.get("/media")
def list_media(limit: int = Query(50, le=500), conn=Depends(get_conn)):
    return media.list_media(conn, limit)


@app.get("/media/{media_id}")
def get_media(media_id: int, conn=Depends(get_conn)):
    item = media.get_media(conn, media_id)
    item["runs"] = analysis.list_runs(conn, media_id=media_id, limit=20)
    return item


@app.patch("/media/{media_id}")
def patch_media(media_id: int, body: ProfileChanges, conn=Depends(get_conn)):
    return media.update_media(conn, media_id, body.changes)


@app.get("/media/{media_id}/file")
def media_file(media_id: int, conn=Depends(get_conn)):
    item = media.get_media(conn, media_id)
    return FileResponse(media.media_file(item), media_type=item["content_type"])


class AnalysisBody(BaseModel):
    media_id: int
    task: Literal["fruit", "leaf"]
    force: bool = False


@app.post("/analyses", status_code=202)
def request_analysis(body: AnalysisBody, idempotency_key: str | None = Header(None), conn=Depends(get_conn)):
    return analysis.enqueue(conn, body.media_id, body.task, idempotency_key=idempotency_key, force=body.force)


@app.get("/jobs")
def list_jobs(status: str | None = None, limit: int = Query(50, le=500), conn=Depends(get_conn)):
    return analysis.list_jobs(conn, status, limit)


@app.get("/jobs/{job_id}")
def get_job(job_id: int, conn=Depends(get_conn)):
    return analysis.get_job(conn, job_id)


@app.post("/jobs/{job_id}/retry")
def retry_job(job_id: int, conn=Depends(get_conn)):
    return analysis.retry(conn, job_id)


@app.get("/runs")
def list_runs(task: str | None = None, media_id: int | None = None, limit: int = Query(20, le=200),
              conn=Depends(get_conn)):
    return analysis.list_runs(conn, task, media_id, limit)


@app.get("/runs/{run_id}")
def get_run(run_id: int, conn=Depends(get_conn)):
    return analysis.get_run(conn, run_id)


@app.get("/runs/{run_id}/annotated")
def run_annotated(run_id: int, conn=Depends(get_conn)):
    run = analysis.get_run(conn, run_id)
    if not run["annotated_path"]:
        raise NotFound("This run has no annotated image")
    return FileResponse(get_settings().media_dir / run["annotated_path"], media_type="image/jpeg")


class RunCorrection(BaseModel):
    corrected_count: int | None = None
    corrected_ripe_count: int | None = None
    corrected_label: str | None = None
    note: str | None = None


@app.post("/runs/{run_id}/corrections")
def correct_run(run_id: int, body: RunCorrection, conn=Depends(get_conn)):
    return analysis.correct_run(conn, run_id, **body.model_dump(), source="form")


# --------------------------------------------------------------------------- estimates and tasks

class QuantityBody(BaseModel):
    run_ids: list[int]
    unit: Literal["row", "plant", "truss"]
    units_in_field: int | None = None
    mean_fruit_mass_g: float | None = None


class HarvestBody(BaseModel):
    cultivar: str | None = None
    transplant_date: str | None = None


@app.post("/estimates/quantity", status_code=201)
def quantity_estimate(body: QuantityBody, conn=Depends(get_conn)):
    return estimates.estimate_quantity(conn, body.run_ids, unit=body.unit, units_in_field=body.units_in_field,
                                       mean_fruit_mass_g=body.mean_fruit_mass_g)


@app.post("/estimates/first-harvest", status_code=201)
def harvest_estimate(body: HarvestBody, conn=Depends(get_conn)):
    return estimates.estimate_first_harvest(conn, body.cultivar, body.transplant_date)


@app.get("/estimates")
def list_estimates(kind: str | None = None, limit: int = Query(20, le=200), conn=Depends(get_conn)):
    return estimates.list_estimates(conn, kind, limit)


class TaskBody(BaseModel):
    title: str
    reason: str | None = None
    evidence: list[str] = Field(default_factory=list)
    due_date: str | None = None


@app.post("/tasks", status_code=201)
def create_task(body: TaskBody, idempotency_key: str | None = Header(None), conn=Depends(get_conn)):
    return records.create_task(conn, body.title, reason=body.reason, evidence=body.evidence,
                               due_date=body.due_date, idempotency_key=idempotency_key)


@app.get("/tasks")
def list_tasks(status: str | None = "open", conn=Depends(get_conn)):
    return records.list_tasks(conn, status or None)


@app.post("/tasks/{task_id}/complete")
def complete_task(task_id: int, conn=Depends(get_conn)):
    return records.complete_task(conn, task_id)


# --------------------------------------------------------------------------- assistant

class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    media_ids: list[int] = Field(default_factory=list)


@app.post("/conversations", status_code=201)
def create_conversation(conn=Depends(get_conn)):
    return {"conversation_id": agent.new_conversation(conn)}


@app.get("/conversations")
def list_conversations(conn=Depends(get_conn)):
    rows = conn.execute("SELECT c.id, c.created_at, COUNT(m.id) messages FROM conversations c "
                        "LEFT JOIN chat_messages m ON m.conversation_id = c.id GROUP BY c.id ORDER BY c.id DESC "
                        "LIMIT 50").fetchall()
    return [dict(r) for r in rows]


@app.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: int, conn=Depends(get_conn)):
    return {"conversation_id": conversation_id, "messages": agent.transcript(conn, conversation_id)}


@app.post("/conversations/{conversation_id}/messages")
def send_message(conversation_id: int, body: MessageBody, conn=Depends(get_conn)):
    text = body.text
    for media_id in body.media_ids:
        item = media.get_media(conn, media_id)
        text += (f"\n[Attached photo: media_id={media_id}, kind_hint={item['kind_hint']}, "
                 f"sample_id={item['sample_id'] or 'none'}, sample_unit={item['sample_unit'] or 'none'}]")
    return agent.chat(conn, conversation_id, text)


# --------------------------------------------------------------------------- operations

class FaultBody(BaseModel):
    task: Literal["fruit", "leaf"]
    failures: int = Field(ge=0, le=10)


@app.get("/models")
def models(verify: bool = False):
    return registry.status_all(verify_hash=verify)


@app.get("/ml/status")
def ml_status(conn=Depends(get_conn)):
    """The trained moisture model in production: health, versions, events and error per day."""
    return monitoring.moisture_model(conn, detail=True)


@app.post("/ml/rollback")
def ml_rollback(conn=Depends(get_conn)):
    """Manual override: put the previous version back into service."""
    last = db.kv_get(conn, continual.LAST_TICK)
    previous = deployments.rollback(conn, pd.Timestamp(last)) if last else None
    if previous is None:
        raise InvalidInput("There is no earlier version to return to")
    return {"serving": previous["version"]}


@app.get("/monitoring")
def monitoring_overview(conn=Depends(get_conn)):
    return monitoring.overview(conn)


@app.get("/metrics", response_class=PlainTextResponse)
def metrics(conn=Depends(get_conn)):
    return monitoring.prometheus(conn)


@app.post("/admin/faults")
def set_fault(body: FaultBody, conn=Depends(get_conn)):
    analysis.set_fault(conn, body.task, body.failures)
    return analysis.faults(conn)
