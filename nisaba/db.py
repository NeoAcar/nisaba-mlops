"""SQLite storage: connection handling and schema.

One file holds every durable record. Times are ISO-8601 strings with a UTC
offset. JSON columns hold structured payloads that differ by record kind.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .settings import get_settings

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_info (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS field_profile (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    crop TEXT NOT NULL DEFAULT 'tomato',
    cultivar TEXT,
    transplant_date TEXT,
    area_m2 REAL,
    row_count INTEGER,
    plants_per_row INTEGER,
    trusses_per_plant REAL,
    row_length_m REAL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    timezone TEXT NOT NULL,
    sensor_source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profile_history (
    id INTEGER PRIMARY KEY,
    field_id INTEGER NOT NULL REFERENCES field_profile(id),
    attribute TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    source TEXT NOT NULL,
    changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS field_events (
    id INTEGER PRIMARY KEY,
    field_id INTEGER NOT NULL REFERENCES field_profile(id),
    kind TEXT NOT NULL CHECK (kind IN ('irrigation', 'harvest', 'sample_weight', 'observation')),
    occurred_at TEXT NOT NULL,
    entered_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    source TEXT NOT NULL,
    idempotency_key TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'deleted')),
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_events_kind_time ON field_events(field_id, kind, occurred_at);

CREATE TABLE IF NOT EXISTS event_corrections (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES field_events(id),
    previous TEXT NOT NULL,
    updated TEXT NOT NULL,
    reason TEXT,
    source TEXT NOT NULL,
    corrected_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media (
    id INTEGER PRIMARY KEY,
    field_id INTEGER NOT NULL REFERENCES field_profile(id),
    sha256 TEXT NOT NULL UNIQUE,
    path TEXT NOT NULL,
    original_name TEXT,
    content_type TEXT NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    kind_hint TEXT NOT NULL DEFAULT 'unknown' CHECK (kind_hint IN ('fruit', 'leaf', 'unknown')),
    sample_id TEXT,
    sample_unit TEXT,
    sample_amount REAL,
    row_number INTEGER,
    capture_time TEXT,
    uploaded_at TEXT NOT NULL,
    note TEXT,
    quality TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'upload'
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    media_id INTEGER NOT NULL REFERENCES media(id),
    task TEXT NOT NULL CHECK (task IN ('fruit', 'leaf')),
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    idempotency_key TEXT UNIQUE,
    created_at TEXT NOT NULL,
    available_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    last_error TEXT,
    run_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status, available_at);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    media_id INTEGER NOT NULL REFERENCES media(id),
    task TEXT NOT NULL,
    model_versions TEXT NOT NULL,
    result TEXT NOT NULL,
    annotated_path TEXT,
    latency_ms REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_runs_media ON analysis_runs(media_id, task);

CREATE TABLE IF NOT EXISTS run_corrections (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES analysis_runs(id),
    corrected_count INTEGER,
    corrected_ripe_count INTEGER,
    corrected_label TEXT,
    note TEXT,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS estimates (
    id INTEGER PRIMARY KEY,
    field_id INTEGER NOT NULL REFERENCES field_profile(id),
    kind TEXT NOT NULL CHECK (kind IN ('quantity', 'first_harvest')),
    inputs TEXT NOT NULL,
    result TEXT NOT NULL,
    method_version TEXT NOT NULL,
    as_of TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    field_id INTEGER NOT NULL REFERENCES field_profile(id),
    title TEXT NOT NULL,
    reason TEXT,
    evidence TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    due_date TEXT,
    idempotency_key TEXT UNIQUE,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    title TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    turn INTEGER NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_chat_conv ON chat_messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER REFERENCES conversations(id),
    tool_use_id TEXT,
    tool TEXT NOT NULL,
    input TEXT NOT NULL,
    output TEXT NOT NULL,
    is_error INTEGER NOT NULL,
    latency_ms REAL NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER REFERENCES conversations(id),
    model TEXT NOT NULL,
    stop_reason TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cache_hit_tokens INTEGER,
    reasoning_tokens INTEGER,
    latency_ms REAL NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS request_log (
    id INTEGER PRIMARY KEY,
    method TEXT NOT NULL,
    route TEXT NOT NULL,
    status INTEGER NOT NULL,
    latency_ms REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_request_log_time ON request_log(created_at);

CREATE TABLE IF NOT EXISTS weather_cache (
    key TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    run TEXT NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    payload TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

-- Lifecycle of the trained moisture model. All times are field (replay) time, so moving the replay clock back
-- shows the model that was serving then, never one trained on later data.
CREATE TABLE IF NOT EXISTS model_deployments (
    version INTEGER PRIMARY KEY,
    stage TEXT NOT NULL CHECK (stage IN ('shadow', 'champion', 'retired', 'rejected')),
    trained_through TEXT NOT NULL,
    reason TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    expected_mae REAL NOT NULL,
    mlflow_run_id TEXT,
    shadow_from TEXT,
    serving_from TEXT,
    serving_until TEXT,
    decision TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS forecast_log (
    origin TEXT NOT NULL,
    version INTEGER NOT NULL REFERENCES model_deployments(version),
    horizon INTEGER NOT NULL,
    target_time TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('champion', 'shadow')),
    base REAL NOT NULL,
    p10 REAL NOT NULL,
    p50 REAL NOT NULL,
    p90 REAL NOT NULL,
    actual REAL,
    label_state TEXT NOT NULL DEFAULT 'waiting' CHECK (label_state IN ('waiting', 'ok', 'watered', 'missing')),
    PRIMARY KEY (origin, version, horizon)
);
CREATE INDEX IF NOT EXISTS ix_forecast_waiting ON forecast_log(label_state, target_time);

CREATE TABLE IF NOT EXISTS feature_log (
    origin TEXT PRIMARY KEY,
    features TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ml_events (
    id INTEGER PRIMARY KEY,
    field_time TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS worker_heartbeat (
    worker TEXT PRIMARY KEY,
    pid INTEGER NOT NULL,
    seen_at TEXT NOT NULL,
    state TEXT NOT NULL
);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    db_path = Path(path) if path else get_settings().db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    row = conn.execute("SELECT version FROM schema_info").fetchone()
    if row is None:
        conn.execute("INSERT INTO schema_info(version) VALUES (?)", (SCHEMA_VERSION,))
    elif row["version"] > SCHEMA_VERSION:
        raise RuntimeError(f"Database schema {row['version']} is newer than this code ({SCHEMA_VERSION})")
    elif row["version"] < SCHEMA_VERSION:
        _migrate(conn, row["version"])


# Additive migrations: (version introduced, table, column, SQL type)
ADDED_COLUMNS = [
    (2, "field_profile", "row_length_m", "REAL"),
    (2, "media", "sample_amount", "REAL"),
    (2, "media", "row_number", "INTEGER"),
]


def _migrate(conn: sqlite3.Connection, current: int) -> None:
    for version, table, column, sql_type in ADDED_COLUMNS:
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if version > current and column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")
    conn.execute("UPDATE schema_info SET version = ?", (SCHEMA_VERSION,))


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE ... COMMIT, rolled back on any exception."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def loads(value: str | None) -> Any:
    return None if value is None else json.loads(value)


def row_to_dict(row: sqlite3.Row | None, json_fields: tuple[str, ...] = ()) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    for key in json_fields:
        if key in data and data[key] is not None:
            data[key] = json.loads(data[key])
    return data


def kv_get(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return default if row is None else row["value"]


def kv_set(conn: sqlite3.Connection, key: str, value: str, now_iso: str) -> None:
    conn.execute(
        "INSERT INTO kv(key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, now_iso),
    )
