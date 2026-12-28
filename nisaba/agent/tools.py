"""Tools the assistant can call. Each tool is a thin wrapper over the same
service functions the REST API and the forms use, so there is one code path
for validation, persistence and idempotency.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable

from .. import analysis, clock, estimates, knowledge, media, moisture_forecast, records, sensors, twin, weather
from ..errors import InvalidInput

ISO_HINT = ("ISO 8601 date-time in field-local time, e.g. 2025-03-01T07:00:00. "
            "Resolve words like 'this morning' against the current field time.")


@dataclass
class ToolContext:
    conn: sqlite3.Connection
    conversation_id: int | None
    call_id: str
    analysis_wait_seconds: float = 90.0

    def key(self, name: str) -> str:
        return f"chat:{self.conversation_id}:{self.call_id}:{name}"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    handler: Callable[[ToolContext, dict], Any]

    def spec(self) -> dict:
        return {"type": "function",
                "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


def obj(properties: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


S = {"type": "string"}
N = {"type": "number"}
I = {"type": "integer"}


# --------------------------------------------------------------------------- argument validation

_TYPES = {"string": str, "number": (int, float), "integer": int, "boolean": bool, "array": list, "object": dict}


def validate_args(schema: dict, args: Any, path: str = "arguments") -> None:
    if not isinstance(args, dict):
        raise InvalidInput(f"{path} must be a JSON object")
    props = schema.get("properties", {})
    for name in schema.get("required", []):
        if args.get(name) is None:
            raise InvalidInput(f"Missing required argument {name!r}")
    if schema.get("additionalProperties") is False:
        extra = set(args) - set(props)
        if extra:
            raise InvalidInput(f"Unknown arguments {sorted(extra)}")
    for name, value in args.items():
        spec = props.get(name)
        if spec is None or value is None:
            continue
        expected = _TYPES.get(spec.get("type"))
        bad_bool = isinstance(value, bool) and spec.get("type") in ("number", "integer")
        if expected and (not isinstance(value, expected) or bad_bool):
            raise InvalidInput(f"{name} must be of type {spec['type']}")
        if "enum" in spec and value not in spec["enum"]:
            raise InvalidInput(f"{name} must be one of {spec['enum']}")
        if spec.get("type") == "array" and "items" in spec:
            item_type = _TYPES.get(spec["items"].get("type"))
            if item_type and not all(isinstance(v, item_type) and not isinstance(v, bool) for v in value):
                raise InvalidInput(f"{name} items must be {spec['items']['type']}")
        if spec.get("type") == "object" and "properties" in spec:
            validate_args(spec, value, name)


# --------------------------------------------------------------------------- output shaping

def compact_run(run: dict) -> dict:
    result = dict(run["result"])
    out = {"run_id": run["id"], "media_id": run["media_id"], "task": run["task"], "created_at": run["created_at"],
           "model_versions": run["model_versions"], "correction": run["correction"]}
    if run["task"] == "fruit":
        out.update({
            "detected_count": result["count"], "ripeness_counts": result["ripeness_counts"],
            "effective_count": run["effective_count"], "effective_ripe_count": run["effective_ripe_count"],
            "mean_detection_confidence": result["mean_detection_confidence"],
            "low_confidence_detections": result["low_confidence_detections"],
            "photo_quality_flags": result.get("photo_quality_flags", []),
            "interpretation": result["interpretation"],
        })
    else:
        out.update({k: result[k] for k in ("top_display", "top_score", "healthy", "top3", "warnings",
                                           "interpretation")})
        out["effective_label"] = run["effective_label"]
        out["photo_quality_flags"] = result.get("photo_quality_flags", [])
    return out


def compact_media(item: dict) -> dict:
    return {k: item[k] for k in ("id", "kind_hint", "row_number", "sample_unit", "sample_amount", "sample_id",
                                 "capture_time", "uploaded_at", "original_name", "note")} | \
        {"quality_flags": item["quality"]["flags"]}


# --------------------------------------------------------------------------- handlers

def _record(kind: str, fields: tuple[str, ...]):
    def handler(ctx: ToolContext, args: dict) -> dict:
        payload = {k: args[k] for k in fields if args.get(k) is not None}
        event = records.record_event(ctx.conn, kind, payload, occurred_at=args.get("occurred_at"),
                                     source="assistant", idempotency_key=ctx.key(kind))
        return {"saved": True, "event": event}
    return handler


def _analyze_photo(ctx: ToolContext, args: dict) -> dict:
    job = analysis.enqueue(ctx.conn, args["media_id"], args["task"], idempotency_key=ctx.key("analyze"),
                           force=bool(args.get("force")))
    deadline = time.monotonic() + ctx.analysis_wait_seconds
    while job["status"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.5)
        job = analysis.get_job(ctx.conn, job["id"])
    if job["status"] == "succeeded":
        return {"status": "succeeded", "job_id": job["id"], "reused": job.get("reused"),
                "analysis": compact_run(analysis.get_run(ctx.conn, job["run_id"]))}
    if job["status"] == "failed":
        return {"status": "failed", "job_id": job["id"], "attempts": job["attempts"], "error": job["last_error"],
                "note": "No result was produced; do not invent one. The job can be retried from the Sistem page."}
    return {"status": job["status"], "job_id": job["id"], "attempts": job["attempts"],
            "last_error": job["last_error"],
            "note": "Still processing; tell the grower it is queued and check again with get_analysis_history."}


def _history(ctx: ToolContext, args: dict) -> dict:
    runs = analysis.list_runs(ctx.conn, args.get("task"), args.get("media_id"), int(args.get("limit") or 5))
    return {"runs": [compact_run(r) for r in runs],
            "failed_jobs": [j for j in analysis.list_jobs(ctx.conn, "failed", 5)
                            if not args.get("media_id") or j["media_id"] == args["media_id"]]}


# Data-origin fields stay in the API and the stored records; the assistant does not need them.
HIDDEN_FROM_ASSISTANT = ("provenance", "fetched_from")


def _without_origin(data: dict) -> dict:
    return {k: v for k, v in data.items() if k not in HIDDEN_FROM_ASSISTANT}


def _weather(ctx: ToolContext, args: dict) -> dict:
    data = _without_origin(weather.forecast(ctx.conn, clock.replay_now(ctx.conn), int(args.get("horizon_hours") or 48)))
    hourly = data.pop("hourly")
    step = 1 if len(hourly) <= 24 else 3
    data["hourly_sampled_every_hours"] = step
    data["hourly"] = hourly[::step]
    return data


def _quantity(ctx: ToolContext, args: dict) -> dict:
    return estimates.estimate_quantity(ctx.conn, args["run_ids"], unit=args["unit"],
                                       units_in_field=args.get("units_in_field"),
                                       mean_fruit_mass_g=args.get("mean_fruit_mass_g"))


def _status(ctx: ToolContext, args: dict) -> dict:
    return _without_origin(sensors.field_status(clock.replay_now(ctx.conn)))


def _field_map(ctx: ToolContext, args: dict) -> dict:
    snap = twin.snapshot(ctx.conn)
    if args.get("row"):
        row = next((r for r in snap["rows"] if r["row"] == int(args["row"])), None)
        if row is None:
            raise InvalidInput(f"Row {args['row']} does not exist; the field has {snap['field']['rows']} rows")
        return {"as_of": snap["as_of"], "field": snap["field"], "row": row,
                "moisture_review_threshold_pct": snap["moisture"]["review_threshold_pct"],
                "mean_fruit_mass_g": snap["totals"]["mean_fruit_mass_g"], "how_it_works": snap["how_it_works"]}
    return {k: snap[k] for k in ("as_of", "field", "moisture", "harvest", "totals", "alerts", "notes",
                                 "how_it_works")} | {"rows": twin.row_summary(snap)}


def _forecast_moisture(ctx: ToolContext, args: dict) -> dict:
    out = moisture_forecast.forecast_rows(ctx.conn, clock.replay_now(ctx.conn), int(args.get("horizon_hours") or 48),
                                          args.get("row"))
    out["field"] = out["field"][2::3]  # every 3rd hour is enough for the assistant
    for r in out["rows"]:
        if "points" in r:
            r["points"] = r["points"][2::3]
    return out


def _label_photo(ctx: ToolContext, args: dict) -> dict:
    changes = {k: args[k] for k in ("row_number", "sample_unit", "sample_amount", "sample_id", "kind_hint",
                                    "capture_time")
               if args.get(k) is not None}
    return {"photo": compact_media(media.update_media(ctx.conn, args["media_id"], changes))}


TOOLS: list[Tool] = [
    Tool("get_field_profile", "Read the single field's stored profile: cultivar, transplant date, area, row and "
         "plant counts, location. Also lists cultivars supported by the harvest estimate.",
         obj({}), lambda ctx, a: records.get_profile(ctx.conn)),
    Tool("update_field_profile", "Change stored field facts the grower states (e.g. 'there are 12 rows'). "
         "Previous values are kept in history.",
         obj({"changes": obj({"name": S, "cultivar": S, "transplant_date": {"type": "string",
                                                                            "description": "YYYY-MM-DD"},
                              "area_m2": N, "row_count": I, "row_length_m": N, "plants_per_row": I,
                              "trusses_per_plant": N})},
             ("changes",)),
         lambda ctx, a: records.update_profile(ctx.conn, a["changes"], source="assistant")),
    Tool("record_irrigation", "Save an irrigation that actually happened. Ask first if the amount or unit is "
         "unclear; convert to litres. Never record planned or hypothetical watering.",
         obj({"litres": N, "occurred_at": {"type": "string", "description": ISO_HINT},
              "duration_minutes": N, "method": S, "note": S, "rows": {"type": "array", "items": {"type": "integer"}, "description": "Row (karık) numbers this applies to; omit for the whole field"}}, ("litres",)),
         _record("irrigation", ("litres", "duration_minutes", "method", "rows", "note"))),
    Tool("record_harvest", "Save an actual harvest (fruit count, mass in kg and/or number of crates).",
         obj({"occurred_at": {"type": "string", "description": ISO_HINT}, "fruit_count": I, "mass_kg": N,
              "crates": I, "note": S, "rows": {"type": "array", "items": {"type": "integer"}, "description": "Row (karık) numbers this applies to; omit for the whole field"}}), _record("harvest", ("fruit_count", "mass_kg", "crates", "rows", "note"))),
    Tool("record_sample_weight", "Save a weighed fruit sample: how many fruits and their total mass in grams. "
         "Used for mass estimates.",
         obj({"sampled_fruit_count": I, "total_mass_g": N,
              "occurred_at": {"type": "string", "description": ISO_HINT}, "note": S},
             ("sampled_fruit_count", "total_mass_g")),
         _record("sample_weight", ("sampled_fruit_count", "total_mass_g", "note"))),
    Tool("record_observation", "Save a free-text field observation the grower reports.",
         obj({"note": S, "occurred_at": {"type": "string", "description": ISO_HINT}, "rows": {"type": "array", "items": {"type": "integer"}, "description": "Row (karık) numbers this applies to; omit for the whole field"}}, ("note",)),
         _record("observation", ("note", "rows"))),
    Tool("correct_field_event", "Correct or delete an earlier diary event. Identify the event first (e.g. with "
         "list_field_events); ask if the reference is ambiguous. The previous version is kept.",
         obj({"event_id": I, "changes": {"type": "object", "description": "Fields to change, e.g. "
                                         "{\"litres\": 100} or {\"occurred_at\": \"2025-03-01T07:00:00\"}"},
              "delete": {"type": "boolean"}, "reason": S}, ("event_id",)),
         lambda ctx, a: records.correct_event(ctx.conn, a["event_id"],
                                              {**(a.get("changes") or {}), "delete": a.get("delete", False)},
                                              reason=a.get("reason"), source="assistant")),
    Tool("list_field_events", "List diary events newest first, optionally filtered by kind and time range.",
         obj({"kind": {"type": "string", "enum": list(records.EVENT_KINDS)},
              "start": {"type": "string", "description": ISO_HINT}, "end": {"type": "string", "description": ISO_HINT},
              "limit": I}),
         lambda ctx, a: {"events": records.list_events(ctx.conn, a.get("kind"), a.get("start"), a.get("end"),
                                                       int(a.get("limit") or 20))}),
    Tool("get_irrigation_history", "Irrigation diary entries and the total litres between two times "
         "(both optional). Use for 'when did I last water' and 'how much this week'.",
         obj({"start": {"type": "string", "description": ISO_HINT}, "end": {"type": "string", "description": ISO_HINT}}),
         lambda ctx, a: records.irrigation_summary(ctx.conn, a.get("start"), a.get("end"))),
    Tool("get_field_status", "Latest soil moisture, soil/air temperature and pressure at the current "
         "field time, with freshness and a 24 h summary.", obj({}), _status),
    Tool("get_weather_forecast", "ECMWF weather forecast for the field, as available at the current field time.",
         obj({"horizon_hours": {"type": "integer", "description": "1-240, default 48"}}), _weather),
    Tool("list_photos", "List uploaded photos (IDs, whether fruit or leaf, sample labels, quality flags).",
         obj({"limit": I}), lambda ctx, a: {"photos": [compact_media(m) for m in
                                                       media.list_media(ctx.conn, int(a.get("limit") or 10))]}),
    Tool("label_photo", "Record what a photo covers so counts can be scaled: the row (karık) it was taken in, "
         "the unit (truss=salkım, plant=bitki, meter=metre of row) and how many of them are in the frame "
         "(e.g. 2 trusses, 1.5 m), and when it was taken if not just now. Ask the grower if this is unknown; one photo "
         "never shows a whole row. Truss photos are assumed to show the lowest (oldest) trusses.",
         obj({"media_id": I, "row_number": I,
              "sample_unit": {"type": "string", "enum": ["truss", "plant", "meter"]},
              "sample_amount": N, "sample_id": S, "capture_time": {"type": "string", "description": ISO_HINT},
              "kind_hint": {"type": "string", "enum": ["fruit", "leaf", "unknown"]}}, ("media_id",)), _label_photo),
    Tool("analyze_photo", "Run a pinned vision model on an uploaded photo. task='fruit' counts visible tomatoes and "
         "their ripeness; task='leaf' screens a close-up leaf for disease. Use 'leaf' only for leaf close-ups. "
         "Returns the stored result (an earlier result is reused unless force=true).",
         obj({"media_id": I, "task": {"type": "string", "enum": ["fruit", "leaf"]}, "force": {"type": "boolean"}},
             ("media_id", "task")), _analyze_photo),
    Tool("get_analysis_history", "Earlier photo analyses (newest first), including grower corrections and "
         "recent failed jobs.",
         obj({"task": {"type": "string", "enum": ["fruit", "leaf"]}, "media_id": I, "limit": I}), _history),
    Tool("correct_analysis", "Record the grower's correction of an analysis: true fruit count / ripe count for a "
         "fruit run, or the correct label for a leaf run. The model output is kept.",
         obj({"run_id": I, "corrected_count": I, "corrected_ripe_count": I, "corrected_label": S, "note": S},
             ("run_id",)),
         lambda ctx, a: analysis.correct_run(ctx.conn, a["run_id"], corrected_count=a.get("corrected_count"),
                                             corrected_ripe_count=a.get("corrected_ripe_count"),
                                             corrected_label=a.get("corrected_label"), note=a.get("note"),
                                             source="assistant")),
    Tool("estimate_quantity", "Estimate visible fruit count (and kg if a mean fruit mass is known) for the field "
         "by scaling representative fruit-photo samples. Each run must be one distinct sample of the same unit.",
         obj({"run_ids": {"type": "array", "items": {"type": "integer"}},
              "unit": {"type": "string", "enum": ["truss", "plant", "meter", "row"]},
              "units_in_field": I, "mean_fruit_mass_g": N}, ("run_ids", "unit")), _quantity),
    Tool("get_field_map", "The field's digital twin right now: per row (karık) soil moisture and state, last "
         "watering, estimated fruit by stage (green/half-ripe/ripe), kg, first ripe date, photos and notes; plus "
         "field totals, weather days and alerts. Pass row for one row's detail. Values are estimates with sources.",
         obj({"row": I}), _field_map),
    Tool("forecast_soil_moisture", "Forecast soil moisture for the next hours (model trained on this field's sensor) for "
         "the field and every row, assuming nobody waters and no rain. Use for 'when will row N dry out', 'when "
         "should I water', 'will the field be dry tomorrow'. Gives per row when it is likely (median) and at the "
         "earliest (10 % quantile) to drop below the review threshold. Pass row for that row's hourly path.",
         obj({"row": I, "horizon_hours": I}), _forecast_moisture),
    Tool("search_handbook", "Search agricultural reference documents (Turkish: TAGEM pest control instructions; "
         "tomato/pepper disease and pest guide) for pests, diseases, symptoms and control practices. Returns "
         "page excerpts to cite (title + page). Use for 'what is this / how to prevent' questions.",
         obj({"query": S, "k": I}, ("query",)),
         lambda ctx, a: knowledge.search(a["query"], int(a.get("k") or 3))),
    Tool("estimate_first_harvest", "Approximate first ripe harvest date from transplant date and accumulated "
         "temperature (OSU degree-day model, 4 cultivars). Returns remaining degree-days if beyond the forecast.",
         obj({"cultivar": S, "transplant_date": {"type": "string", "description": "YYYY-MM-DD"}}),
         lambda ctx, a: estimates.estimate_first_harvest(ctx.conn, a.get("cultivar"), a.get("transplant_date"))),
    Tool("create_review_task", "Create a follow-up task for the grower, linked to evidence record IDs.",
         obj({"title": S, "reason": S, "evidence_ids": {"type": "array", "items": {"type": "string"}},
              "due_date": {"type": "string", "description": "YYYY-MM-DD"}}, ("title",)),
         lambda ctx, a: records.create_task(ctx.conn, a["title"], reason=a.get("reason"),
                                            evidence=a.get("evidence_ids"), due_date=a.get("due_date"),
                                            idempotency_key=ctx.key("task"))),
    Tool("list_tasks", "List follow-up tasks.", obj({"status": {"type": "string", "enum": ["open", "done"]}}),
         lambda ctx, a: {"tasks": records.list_tasks(ctx.conn, a.get("status") or "open")}),
    Tool("complete_task", "Mark a follow-up task as done.", obj({"task_id": I}, ("task_id",)),
         lambda ctx, a: records.complete_task(ctx.conn, a["task_id"])),
]

BY_NAME = {t.name: t for t in TOOLS}


def specs() -> list[dict]:
    return [t.spec() for t in TOOLS]
