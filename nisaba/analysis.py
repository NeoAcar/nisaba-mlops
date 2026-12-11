"""Analysis job queue (SQLite-backed) and persisted analysis runs.

A request creates a job; one worker process claims jobs one at a time, so the
models are loaded once and memory stays bounded. Failed attempts are retried
with backoff up to max_attempts, then the job is marked failed and kept for
review. Re-running the same request (same idempotency key) returns the
existing job, so retries never duplicate records.
"""
from __future__ import annotations

import sqlite3
from datetime import timedelta

from . import clock, db, media
from .errors import Conflict, InvalidInput, NotFound
from .settings import get_settings

TASKS = ("fruit", "leaf")
FAULT_KEY = "fault.{task}"


# --------------------------------------------------------------------------- jobs

def _job_out(row: sqlite3.Row | None) -> dict:
    if row is None:
        raise NotFound("No such job")
    data = dict(row)
    data.pop("idempotency_key", None)
    return data


def get_job(conn: sqlite3.Connection, job_id: int) -> dict:
    return _job_out(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())


def enqueue(conn: sqlite3.Connection, media_id: int, task: str, *, idempotency_key: str | None = None,
            force: bool = False) -> dict:
    if task not in TASKS:
        raise InvalidInput(f"task must be one of {TASKS}")
    media.get_media(conn, media_id)
    if idempotency_key:
        row = conn.execute("SELECT * FROM jobs WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
        if row is not None:
            return {**_job_out(row), "reused": "idempotency_key"}
    active = conn.execute(
        "SELECT * FROM jobs WHERE media_id = ? AND task = ? AND status IN ('queued', 'running') ORDER BY id DESC",
        (media_id, task)).fetchone()
    if active is not None:
        return {**_job_out(active), "reused": "already_in_progress"}
    if not force:
        done = conn.execute(
            "SELECT * FROM jobs WHERE media_id = ? AND task = ? AND status = 'succeeded' ORDER BY id DESC",
            (media_id, task)).fetchone()
        if done is not None:
            return {**_job_out(done), "reused": "already_analysed"}
    now = clock.wall_iso()
    cur = conn.execute(
        "INSERT INTO jobs(media_id, task, status, max_attempts, idempotency_key, created_at, available_at)"
        " VALUES (?, ?, 'queued', ?, ?, ?, ?)",
        (media_id, task, get_settings().job_max_attempts, idempotency_key, now, now),
    )
    return {**get_job(conn, cur.lastrowid), "reused": None}


def claim_next(conn: sqlite3.Connection) -> dict | None:
    now = clock.wall_iso()
    row = conn.execute(
        "UPDATE jobs SET status = 'running', attempts = attempts + 1, started_at = ?, finished_at = NULL"
        " WHERE id = (SELECT id FROM jobs WHERE status = 'queued' AND available_at <= ? ORDER BY id LIMIT 1)"
        " AND status = 'queued' RETURNING *",
        (now, now),
    ).fetchone()
    return None if row is None else _job_out(row)


def complete(conn: sqlite3.Connection, job: dict, *, model_versions: dict, result: dict,
             annotated_path: str | None, latency_ms: float) -> dict:
    now = clock.wall_iso()
    with db.transaction(conn):
        current = conn.execute("SELECT status FROM jobs WHERE id = ?", (job["id"],)).fetchone()
        if current is None or current["status"] != "running":
            raise Conflict(f"Job {job['id']} is no longer running")
        cur = conn.execute(
            "INSERT INTO analysis_runs(job_id, media_id, task, model_versions, result, annotated_path,"
            " latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (job["id"], job["media_id"], job["task"], db.dumps(model_versions), db.dumps(result),
             annotated_path, latency_ms, now),
        )
        conn.execute("UPDATE jobs SET status = 'succeeded', finished_at = ?, run_id = ?, last_error = NULL"
                     " WHERE id = ?", (now, cur.lastrowid, job["id"]))
    return get_run(conn, cur.lastrowid)


def fail(conn: sqlite3.Connection, job: dict, error: str) -> dict:
    now = clock.utc_now()
    row = conn.execute("SELECT attempts, max_attempts FROM jobs WHERE id = ?", (job["id"],)).fetchone()
    if row["attempts"] < row["max_attempts"]:
        retry_at = now + timedelta(seconds=min(60, 2 ** row["attempts"]))
        conn.execute("UPDATE jobs SET status = 'queued', available_at = ?, last_error = ? WHERE id = ?",
                     (clock.iso(retry_at), error[:2000], job["id"]))
    else:
        conn.execute("UPDATE jobs SET status = 'failed', finished_at = ?, last_error = ? WHERE id = ?",
                     (clock.iso(now), error[:2000], job["id"]))
    return get_job(conn, job["id"])


def retry(conn: sqlite3.Connection, job_id: int) -> dict:
    job = get_job(conn, job_id)
    if job["status"] != "failed":
        raise InvalidInput(f"Only failed jobs can be retried (job {job_id} is {job['status']})")
    now = clock.wall_iso()
    conn.execute("UPDATE jobs SET status = 'queued', attempts = 0, available_at = ?, finished_at = NULL"
                 " WHERE id = ?", (now, job_id))
    return get_job(conn, job_id)


def recover_stale(conn: sqlite3.Connection) -> int:
    """Re-queue jobs left 'running' by a worker that died mid-job."""
    cutoff = clock.utc_now() - timedelta(minutes=get_settings().job_stale_minutes)
    rows = conn.execute("SELECT * FROM jobs WHERE status = 'running'").fetchall()
    recovered = 0
    for row in rows:
        if row["started_at"] and clock.parse_time(row["started_at"]) < cutoff:
            fail(conn, dict(row), "worker stopped while the job was running")
            recovered += 1
    return recovered


def list_jobs(conn: sqlite3.Connection, status: str | None = None, limit: int = 50) -> list[dict]:
    if status:
        rows = conn.execute("SELECT * FROM jobs WHERE status = ? ORDER BY id DESC LIMIT ?", (status, limit))
    else:
        rows = conn.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))
    return [_job_out(r) for r in rows.fetchall()]


# --------------------------------------------------------------------------- fault injection (demo)

def set_fault(conn: sqlite3.Connection, task: str, failures: int) -> None:
    if task not in TASKS:
        raise InvalidInput(f"task must be one of {TASKS}")
    db.kv_set(conn, FAULT_KEY.format(task=task), str(max(0, int(failures))), clock.wall_iso())


def take_fault(conn: sqlite3.Connection, task: str) -> bool:
    """Consume one injected failure for this task, if any are armed."""
    key = FAULT_KEY.format(task=task)
    with db.transaction(conn):
        remaining = int(db.kv_get(conn, key, "0") or 0)
        if remaining <= 0:
            return False
        db.kv_set(conn, key, str(remaining - 1), clock.wall_iso())
    return True


def faults(conn: sqlite3.Connection) -> dict:
    return {task: int(db.kv_get(conn, FAULT_KEY.format(task=task), "0") or 0) for task in TASKS}


# --------------------------------------------------------------------------- runs

def _run_out(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    run = db.row_to_dict(row, ("model_versions", "result"))
    correction = conn.execute("SELECT * FROM run_corrections WHERE run_id = ? ORDER BY id DESC LIMIT 1",
                              (run["id"],)).fetchone()
    run["correction"] = dict(correction) if correction else None
    result = run["result"]
    if run["task"] == "fruit":
        run["effective_count"] = (correction["corrected_count"] if correction and
                                  correction["corrected_count"] is not None else result["count"])
        run["effective_ripe_count"] = (correction["corrected_ripe_count"] if correction and
                                       correction["corrected_ripe_count"] is not None else result["ripe_count"])
    else:
        run["effective_label"] = (correction["corrected_label"] if correction and correction["corrected_label"]
                                  else result["top_label"])
    return run


def get_run(conn: sqlite3.Connection, run_id: int) -> dict:
    row = conn.execute("SELECT * FROM analysis_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise NotFound(f"No analysis run with id {run_id}")
    return _run_out(conn, row)


def list_runs(conn: sqlite3.Connection, task: str | None = None, media_id: int | None = None,
              limit: int = 20) -> list[dict]:
    sql, params = "SELECT * FROM analysis_runs WHERE 1 = 1", []
    if task:
        sql += " AND task = ?"
        params.append(task)
    if media_id:
        sql += " AND media_id = ?"
        params.append(media_id)
    rows = conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()
    return [_run_out(conn, r) for r in rows]


def correct_run(conn: sqlite3.Connection, run_id: int, *, corrected_count: int | None = None,
                corrected_ripe_count: int | None = None, corrected_label: str | None = None,
                note: str | None = None, source: str) -> dict:
    run = get_run(conn, run_id)
    if run["task"] == "fruit":
        if corrected_count is None and corrected_ripe_count is None:
            raise InvalidInput("Give corrected_count and/or corrected_ripe_count")
        for name, value in (("corrected_count", corrected_count), ("corrected_ripe_count", corrected_ripe_count)):
            if value is not None and (int(value) != value or value < 0 or value > 10_000):
                raise InvalidInput(f"{name} must be a whole number between 0 and 10000")
        total = corrected_count if corrected_count is not None else run["effective_count"]
        if corrected_ripe_count is not None and corrected_ripe_count > total:
            raise InvalidInput("Ripe count cannot exceed the total count")
        corrected_label = None
    else:
        if not corrected_label:
            raise InvalidInput("Give corrected_label for a leaf analysis")
        corrected_count = corrected_ripe_count = None
    conn.execute(
        "INSERT INTO run_corrections(run_id, corrected_count, corrected_ripe_count, corrected_label, note,"
        " source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (run_id, corrected_count, corrected_ripe_count, corrected_label, note, source, clock.wall_iso()),
    )
    return get_run(conn, run_id)
