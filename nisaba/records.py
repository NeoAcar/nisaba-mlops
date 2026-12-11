"""Field profile, diary events, corrections and follow-up tasks.

Every write validates units and dates, records who/what made it (`source`),
and accepts an idempotency key so a retried request cannot create a duplicate.
Corrections never overwrite silently: the previous value is kept.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from . import clock, db
from .errors import InvalidInput, NotFound
from .harvest import HARVEST_FDD
from .settings import get_settings

FIELD_ID = 1
EVENT_KINDS = ("irrigation", "harvest", "sample_weight", "observation")
PROFILE_FIELDS = {
    "name": str,
    "cultivar": str,
    "transplant_date": "date",
    "area_m2": float,
    "row_count": int,
    "plants_per_row": int,
    "trusses_per_plant": float,
    "row_length_m": float,
}
MAX_FUTURE_SKEW = timedelta(minutes=5)


# --------------------------------------------------------------------------- profile

def ensure_field(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT * FROM field_profile WHERE id = ?", (FIELD_ID,)).fetchone()
    if row is None:
        s = get_settings()
        now = clock.wall_iso()
        conn.execute(
            "INSERT INTO field_profile(id, name, crop, latitude, longitude, timezone, sensor_source,"
            " created_at, updated_at) VALUES (?, ?, 'tomato', ?, ?, ?, ?, ?, ?)",
            (FIELD_ID, "Demo tomato field", s.latitude, s.longitude, s.field_timezone,
             f"EcoIrrigate {s.sensor_farm_id} (historical replay)", now, now),
        )
        row = conn.execute("SELECT * FROM field_profile WHERE id = ?", (FIELD_ID,)).fetchone()
    return dict(row)


def get_profile(conn: sqlite3.Connection) -> dict:
    profile = ensure_field(conn)
    profile["supported_harvest_cultivars"] = sorted(HARVEST_FDD)
    return profile


def _coerce_profile_value(attribute: str, value: Any) -> Any:
    kind = PROFILE_FIELDS[attribute]
    if value is None or value == "":
        return None
    try:
        if kind == "date":
            return clock.parse_date(value).isoformat()
        if kind is str:
            text = str(value).strip()
            if not text or len(text) > 120:
                raise InvalidInput(f"{attribute} must be 1-120 characters")
            return text
        number = kind(value)
    except (TypeError, ValueError) as exc:
        raise InvalidInput(f"{attribute}: invalid value {value!r}") from exc
    if kind is int and float(value) != number:
        raise InvalidInput(f"{attribute} must be a whole number")
    if number <= 0:
        raise InvalidInput(f"{attribute} must be positive")
    return number


def update_profile(conn: sqlite3.Connection, changes: dict, source: str) -> dict:
    if not changes:
        raise InvalidInput("No profile changes given")
    unknown = set(changes) - set(PROFILE_FIELDS)
    if unknown:
        raise InvalidInput(f"Unknown profile attributes: {sorted(unknown)}; allowed: {sorted(PROFILE_FIELDS)}")
    coerced = {k: _coerce_profile_value(k, v) for k, v in changes.items()}
    if coerced.get("transplant_date"):
        if clock.parse_date(coerced["transplant_date"]) > clock.replay_now(conn).date():
            raise InvalidInput("transplant_date cannot be after the current field date")
    current = ensure_field(conn)
    now = clock.wall_iso()
    changed = {}
    with db.transaction(conn):
        for attribute, value in coerced.items():
            if current[attribute] == value:
                continue
            conn.execute(
                "INSERT INTO profile_history(field_id, attribute, old_value, new_value, source, changed_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (FIELD_ID, attribute, None if current[attribute] is None else str(current[attribute]),
                 None if value is None else str(value), source, now),
            )
            conn.execute(f"UPDATE field_profile SET {attribute} = ?, updated_at = ? WHERE id = ?",
                         (value, now, FIELD_ID))
            changed[attribute] = {"old": current[attribute], "new": value}
    profile = get_profile(conn)
    profile["changed"] = changed
    if "cultivar" in changed and profile["cultivar"] not in HARVEST_FDD:
        profile["warning"] = ("No first-harvest degree-day profile for this cultivar; supported: "
                              + ", ".join(sorted(HARVEST_FDD)))
    return profile


def profile_history(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    rows = conn.execute("SELECT * FROM profile_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- events

def _number(payload: dict, key: str, *, kind=float, minimum=None, maximum=None,
            required=False, exclusive_min=False):
    value = payload.get(key)
    if value is None or value == "":
        if required:
            raise InvalidInput(f"{key} is required")
        return None
    try:
        number = kind(value)
    except (TypeError, ValueError) as exc:
        raise InvalidInput(f"{key} must be a number") from exc
    if kind is int and float(value) != number:
        raise InvalidInput(f"{key} must be a whole number")
    if minimum is not None and (number <= minimum if exclusive_min else number < minimum):
        raise InvalidInput(f"{key} must be {'>' if exclusive_min else '>='} {minimum}")
    if maximum is not None and number > maximum:
        raise InvalidInput(f"{key} must be <= {maximum}")
    return number


def _text(payload: dict, key: str, max_len: int, required=False) -> str | None:
    value = payload.get(key)
    if value is None or str(value).strip() == "":
        if required:
            raise InvalidInput(f"{key} is required")
        return None
    text = str(value).strip()
    if len(text) > max_len:
        raise InvalidInput(f"{key} must be at most {max_len} characters")
    return text


def _rows(payload: dict) -> list[int] | None:
    """Optional list of row (karık) numbers an event applies to; None means the whole field."""
    value = payload.get("rows")
    if value is None or value == []:
        return None
    if isinstance(value, (int, str)):
        value = [value]
    try:
        rows = sorted({int(v) for v in value})
    except (TypeError, ValueError) as exc:
        raise InvalidInput(f"rows must be a list of row numbers, got {value!r}") from exc
    if any(r < 1 or r > 1000 for r in rows):
        raise InvalidInput("row numbers must be between 1 and 1000")
    return rows


def validate_payload(kind: str, payload: dict) -> dict:
    """Normalise units and reject implausible values. Returns the stored payload."""
    if kind == "irrigation":
        clean = {
            "litres": _number(payload, "litres", minimum=0, maximum=1_000_000, required=True,
                              exclusive_min=True),
            "duration_minutes": _number(payload, "duration_minutes", minimum=0, maximum=24 * 60,
                                        exclusive_min=True),
            "method": _text(payload, "method", 60),
            "rows": _rows(payload),
            "note": _text(payload, "note", 1000),
        }
    elif kind == "harvest":
        clean = {
            "fruit_count": _number(payload, "fruit_count", kind=int, minimum=0, maximum=10_000_000),
            "mass_kg": _number(payload, "mass_kg", minimum=0, maximum=1_000_000),
            "crates": _number(payload, "crates", kind=int, minimum=0, maximum=100_000, exclusive_min=True),
            "rows": _rows(payload),
            "note": _text(payload, "note", 1000),
        }
        if clean["fruit_count"] is None and clean["mass_kg"] is None and clean["crates"] is None:
            raise InvalidInput("A harvest needs fruit_count, mass_kg and/or crates")
    elif kind == "sample_weight":
        clean = {
            "sampled_fruit_count": _number(payload, "sampled_fruit_count", kind=int, minimum=0,
                                           maximum=100_000, required=True, exclusive_min=True),
            "total_mass_g": _number(payload, "total_mass_g", minimum=0, maximum=10_000_000,
                                    required=True, exclusive_min=True),
            "note": _text(payload, "note", 1000),
        }
        clean["mean_fruit_mass_g"] = round(clean["total_mass_g"] / clean["sampled_fruit_count"], 2)
    elif kind == "observation":
        clean = {"note": _text(payload, "note", 2000, required=True), "rows": _rows(payload)}
    else:
        raise InvalidInput(f"Unknown event kind {kind!r}; expected one of {EVENT_KINDS}")
    unknown = set(payload) - set(clean) - {"mean_fruit_mass_g"}
    if unknown:
        raise InvalidInput(f"Unknown {kind} fields: {sorted(unknown)}")
    return {k: v for k, v in clean.items() if v is not None}


def _check_rows_exist(conn: sqlite3.Connection, clean: dict) -> None:
    count = ensure_field(conn).get("row_count")
    if count and clean.get("rows") and max(clean["rows"]) > count:
        raise InvalidInput(f"The field has {count} rows; row {max(clean['rows'])} does not exist")


def _check_occurred_at(conn: sqlite3.Connection, occurred_at: str | datetime | None) -> datetime:
    now = clock.replay_now(conn)
    if occurred_at is None or occurred_at == "":
        return now
    try:
        when = clock.parse_time(occurred_at)
    except ValueError as exc:
        raise InvalidInput(f"occurred_at is not an ISO date/time: {occurred_at!r}") from exc
    if when > now + MAX_FUTURE_SKEW:
        raise InvalidInput(f"occurred_at {clock.iso(when)} is after the current field time "
                           f"{clock.iso(now)}; future or planned events are not recorded as facts")
    if when.year < 2000:
        raise InvalidInput("occurred_at is implausibly old")
    return when


def _event_out(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["data"] = db.loads(data.pop("payload"))
    data.pop("idempotency_key", None)
    return data


def record_event(conn: sqlite3.Connection, kind: str, payload: dict, *, occurred_at=None,
                 source: str, idempotency_key: str | None = None) -> dict:
    ensure_field(conn)
    if idempotency_key:
        existing = conn.execute("SELECT * FROM field_events WHERE idempotency_key = ?",
                                (idempotency_key,)).fetchone()
        if existing is not None:
            return {**_event_out(existing), "duplicate": True}
    clean = validate_payload(kind, payload)
    _check_rows_exist(conn, clean)
    when = _check_occurred_at(conn, occurred_at)
    with db.transaction(conn):
        cur = conn.execute(
            "INSERT INTO field_events(field_id, kind, occurred_at, entered_at, payload, source, idempotency_key)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (FIELD_ID, kind, clock.iso(when), clock.wall_iso(), db.dumps(clean), source, idempotency_key),
        )
    return {**get_event(conn, cur.lastrowid), "duplicate": False}


def get_event(conn: sqlite3.Connection, event_id: int) -> dict:
    row = conn.execute("SELECT * FROM field_events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        raise NotFound(f"No field event with id {event_id}")
    return _event_out(row)


def correct_event(conn: sqlite3.Connection, event_id: int, changes: dict, *, reason: str | None,
                  source: str) -> dict:
    """Apply a correction and keep the previous version in event_corrections."""
    event = get_event(conn, event_id)
    if event["status"] == "deleted":
        raise InvalidInput(f"Event {event_id} was deleted; record a new event instead")
    changes = dict(changes or {})
    delete = bool(changes.pop("delete", False))
    new_time = changes.pop("occurred_at", None)
    if not changes and new_time is None and not delete:
        raise InvalidInput("No changes given")
    payload = dict(event["data"])
    payload.pop("mean_fruit_mass_g", None)
    payload.update(changes)
    clean = validate_payload(event["kind"], payload)
    _check_rows_exist(conn, clean)
    when = _check_occurred_at(conn, new_time) if new_time is not None else clock.parse_time(event["occurred_at"])
    previous = {"occurred_at": event["occurred_at"], "data": event["data"], "status": event["status"]}
    updated = {"occurred_at": clock.iso(when), "data": clean, "status": "deleted" if delete else "active"}
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO event_corrections(event_id, previous, updated, reason, source, corrected_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (event_id, db.dumps(previous), db.dumps(updated), reason, source, clock.wall_iso()),
        )
        conn.execute(
            "UPDATE field_events SET occurred_at = ?, payload = ?, status = ?, revision = revision + 1"
            " WHERE id = ?",
            (updated["occurred_at"], db.dumps(clean), updated["status"], event_id),
        )
    result = get_event(conn, event_id)
    result["previous"] = previous
    return result


def event_corrections(conn: sqlite3.Connection, event_id: int) -> list[dict]:
    rows = conn.execute("SELECT * FROM event_corrections WHERE event_id = ? ORDER BY id",
                        (event_id,)).fetchall()
    return [db.row_to_dict(r, ("previous", "updated")) for r in rows]


def list_events(conn: sqlite3.Connection, kind: str | None = None, start=None, end=None,
                limit: int = 50, include_deleted: bool = False) -> list[dict]:
    sql = "SELECT * FROM field_events WHERE field_id = ?"
    params: list[Any] = [FIELD_ID]
    if kind:
        if kind not in EVENT_KINDS:
            raise InvalidInput(f"Unknown event kind {kind!r}")
        sql += " AND kind = ?"
        params.append(kind)
    if not include_deleted:
        sql += " AND status = 'active'"
    rows = conn.execute(sql + " ORDER BY occurred_at DESC, id DESC", params).fetchall()
    start_dt = clock.parse_time(start) if start else None
    end_dt = clock.parse_time(end) if end else None
    out = []
    for row in rows:  # compare as datetimes: stored offsets may differ
        when = clock.parse_time(row["occurred_at"])
        if (start_dt and when < start_dt) or (end_dt and when > end_dt):
            continue
        out.append(_event_out(row))
        if len(out) >= max(1, min(int(limit), 500)):
            break
    return out


def irrigation_summary(conn: sqlite3.Connection, start=None, end=None) -> dict:
    events = list_events(conn, "irrigation", start, end, limit=500)
    total = sum(e["data"]["litres"] for e in events)
    return {
        "start": start, "end": end,
        "event_count": len(events),
        "total_litres": round(total, 3),
        "last_irrigation": events[0] if events else None,
        "events": events,
        "note": "Totals come from diary entries only; sensor data is not converted into irrigation events.",
    }


def latest_mean_fruit_mass(conn: sqlite3.Connection) -> dict | None:
    events = list_events(conn, "sample_weight", limit=1)
    return events[0] if events else None


# --------------------------------------------------------------------------- tasks

def create_task(conn: sqlite3.Connection, title: str, *, reason: str | None = None,
                evidence: list | None = None, due_date: str | None = None,
                idempotency_key: str | None = None) -> dict:
    ensure_field(conn)
    if idempotency_key:
        row = conn.execute("SELECT * FROM tasks WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
        if row is not None:
            return {**db.row_to_dict(row, ("evidence",)), "duplicate": True}
    title = _text({"title": title}, "title", 200, required=True)
    due = clock.parse_date(due_date).isoformat() if due_date else None
    cur = conn.execute(
        "INSERT INTO tasks(field_id, title, reason, evidence, due_date, idempotency_key, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (FIELD_ID, title, reason, db.dumps(evidence or []), due, idempotency_key, clock.wall_iso()),
    )
    return {**get_task(conn, cur.lastrowid), "duplicate": False}


def get_task(conn: sqlite3.Connection, task_id: int) -> dict:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise NotFound(f"No task with id {task_id}")
    data = db.row_to_dict(row, ("evidence",))
    data.pop("idempotency_key", None)
    return data


def list_tasks(conn: sqlite3.Connection, status: str | None = "open", limit: int = 50) -> list[dict]:
    if status:
        rows = conn.execute("SELECT id FROM tasks WHERE status = ? ORDER BY id DESC LIMIT ?",
                            (status, limit)).fetchall()
    else:
        rows = conn.execute("SELECT id FROM tasks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [get_task(conn, r["id"]) for r in rows]


def complete_task(conn: sqlite3.Connection, task_id: int) -> dict:
    task = get_task(conn, task_id)
    if task["status"] != "done":
        conn.execute("UPDATE tasks SET status = 'done', completed_at = ? WHERE id = ?",
                     (clock.wall_iso(), task_id))
    return get_task(conn, task_id)
