"""Which model version served the field, and when (field time)."""
from __future__ import annotations

import sqlite3
from functools import lru_cache
from pathlib import Path

import pandas as pd

from .. import clock, db
from ..settings import get_settings
from . import model as M


def event(conn: sqlite3.Connection, at: pd.Timestamp, kind: str, message: str, **details) -> None:
    conn.execute("INSERT INTO ml_events(field_time, kind, message, details, created_at) VALUES (?, ?, ?, ?, ?)",
                 (str(at), kind, message, db.dumps(details), clock.wall_iso()))


def next_version(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COALESCE(MAX(version), 0) + 1 v FROM model_deployments").fetchone()["v"]


def register(conn, model: M.MoistureModel, *, stage: str, at: pd.Timestamp, reason: str,
             run_id: str | None = None) -> int:
    version = next_version(conn)
    folder = get_settings().db_path.parent / "models" / f"moisture-v{version}"
    model.info["version"] = version
    digest = M.save(model, folder)
    conn.execute(
        "INSERT INTO model_deployments(version, stage, trained_through, reason, path, sha256, expected_mae, "
        "mlflow_run_id, shadow_from, serving_from, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (version, stage, model.trained_through, reason, str(folder), digest, model.expected_mae, run_id,
         str(at) if stage == "shadow" else None, str(at) if stage == "champion" else None, clock.wall_iso()))
    return version


def ensure_first(conn) -> None:
    """Deploy the model built by `dvc repro` (models/moisture) as version 1 if nothing is deployed yet."""
    from .train import BUNDLE
    if conn.execute("SELECT 1 FROM model_deployments LIMIT 1").fetchone() or not (BUNDLE / "model.joblib").is_file():
        return
    model = M.load(BUNDLE)
    at = pd.Timestamp(model.trained_through)
    register(conn, model, stage="champion", at=at, reason="first model, trained offline (dvc repro)")
    event(conn, at, "deployed", "v1 deployed as champion", version=1, expected_mae=model.expected_mae)


def champion(conn, at: pd.Timestamp) -> dict | None:
    """The version that was serving at field time `at`."""
    row = conn.execute("SELECT * FROM model_deployments WHERE serving_from IS NOT NULL AND serving_from <= ? "
                       "AND (serving_until IS NULL OR serving_until > ?) ORDER BY version DESC LIMIT 1",
                       (str(at), str(at))).fetchone()
    return None if row is None else dict(row)


def shadow(conn) -> dict | None:
    row = conn.execute("SELECT * FROM model_deployments WHERE stage = 'shadow' ORDER BY version DESC LIMIT 1").fetchone()
    return None if row is None else dict(row)


def promote(conn, version: int, at: pd.Timestamp, decision: str) -> None:
    with db.transaction(conn):
        conn.execute("UPDATE model_deployments SET stage = 'retired', serving_until = ? WHERE stage = 'champion'",
                     (str(at),))
        conn.execute("UPDATE model_deployments SET stage = 'champion', serving_from = ?, serving_until = NULL, "
                     "decision = ? WHERE version = ?", (str(at), decision, version))


def reject(conn, version: int, decision: str) -> None:
    conn.execute("UPDATE model_deployments SET stage = 'rejected', decision = ? WHERE version = ?", (decision, version))


def rollback(conn, at: pd.Timestamp) -> dict | None:
    """Return to the version that served before the current one. Returns it, or None if there is none."""
    current = champion(conn, at)
    previous = conn.execute("SELECT * FROM model_deployments WHERE stage = 'retired' AND serving_until = ? "
                            "ORDER BY version DESC LIMIT 1", (current["serving_from"],)).fetchone() if current else None
    if previous is None:
        return None
    promote(conn, previous["version"], at, f"rollback from v{current['version']}")
    event(conn, at, "rollback", f"rolled back from v{current['version']} to v{previous['version']}",
          version=previous["version"])
    return dict(previous)


@lru_cache(maxsize=8)
def _load(path: str, sha256: str) -> M.MoistureModel:
    return M.load(Path(path), sha256)


def load(deployment: dict) -> M.MoistureModel:
    return _load(deployment["path"], deployment["sha256"])


def history(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM model_deployments ORDER BY version")]


def events(conn, limit: int = 100) -> list[dict]:
    return [db.row_to_dict(r, ("details",)) for r in
            conn.execute("SELECT * FROM ml_events ORDER BY id DESC LIMIT ?", (limit,))]
