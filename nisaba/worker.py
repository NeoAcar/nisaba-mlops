"""Sequential inference worker.

Run with:  python -m nisaba.worker
It claims one queued job at a time, runs the pinned model, persists the run,
and keeps a heartbeat row so the monitoring page can tell if it is alive.
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
from typing import Callable

from . import analysis, clock, db, media, vision
from .ml import continual
from .settings import get_settings

log = logging.getLogger("nisaba.worker")
WORKER_NAME = f"{socket.gethostname()}:{os.getpid()}"


def heartbeat(conn, state: str, name: str = WORKER_NAME) -> None:
    conn.execute(
        "INSERT INTO worker_heartbeat(worker, pid, seen_at, state) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(worker) DO UPDATE SET seen_at = excluded.seen_at, state = excluded.state",
        (name, os.getpid(), clock.wall_iso(), state),
    )


def process(conn, job: dict, analyzer_for: Callable[[str], object] = vision.get_analyzer) -> dict | None:
    started = time.perf_counter()
    try:
        if analysis.take_fault(conn, job["task"]):
            raise RuntimeError("Injected failure (fault-injection demo)")
        item = media.get_media(conn, job["media_id"])
        image = vision.open_image(media.media_file(item))
        analyzer = analyzer_for(job["task"])
        result, annotated = analyzer.analyze(image)
        result["photo_quality_flags"] = item["quality"]["flags"]
        annotated_rel = None
        if annotated is not None:
            folder = get_settings().media_dir / "annotated"
            folder.mkdir(parents=True, exist_ok=True)
            name = f"job{job['id']}-attempt{job['attempts']}.jpg"
            annotated.save(folder / name, quality=90)
            annotated_rel = f"annotated/{name}"
        run = analysis.complete(conn, job, model_versions=analyzer.versions, result=result,
                                annotated_path=annotated_rel,
                                latency_ms=round((time.perf_counter() - started) * 1000, 1))
        log.info("job %s (%s, media %s) succeeded: run %s", job["id"], job["task"], job["media_id"], run["id"])
        return run
    except Exception as exc:  # noqa: BLE001 - every failure is recorded on the job
        updated = analysis.fail(conn, job, f"{type(exc).__name__}: {exc}")
        log.warning("job %s attempt %s failed (%s): %s", job["id"], job["attempts"], updated["status"], exc)
        return None


def run_once(conn, analyzer_for: Callable[[str], object] = vision.get_analyzer) -> bool:
    """Process at most one job. Returns True if a job was claimed."""
    job = analysis.claim_next(conn)
    if job is None:
        return False
    heartbeat(conn, f"running job {job['id']}")
    process(conn, job, analyzer_for)
    return True


def drain(conn, analyzer_for: Callable[[str], object] = vision.get_analyzer, max_jobs: int = 100) -> int:
    """Run until the queue has nothing ready (used by tests and scripts)."""
    done = 0
    while done < max_jobs and run_once(conn, analyzer_for):
        done += 1
    return done


ML_TICKS_PER_TURN = 4      # after a clock jump, catch up in small steps so photo jobs are not kept waiting
ML_RETRY_SECONDS = 60


def run_model_loop(conn) -> int:
    """Log, label, monitor and, if needed, retrain the moisture model for the field time that has passed."""
    ticks = continual.catch_up(conn, clock.replay_now(conn), max_ticks=ML_TICKS_PER_TURN)
    if ticks:
        log.info("model loop: %s tick(s), now at %s", ticks, db.kv_get(conn, continual.LAST_TICK))
    return ticks


def serve(stop: threading.Event, preload: bool = True) -> None:
    s = get_settings()
    conn = db.connect()
    db.init_db(conn)
    if preload:
        heartbeat(conn, "loading models")
        try:
            vision.get_analyzer("leaf")  # loads the fruit models too
        except Exception as exc:  # noqa: BLE001 - jobs will fail and report it
            log.error("Model preload failed: %s", exc)
    last_recovery, ml_not_before = 0.0, 0.0
    while not stop.is_set():
        if time.monotonic() - last_recovery > 60:
            recovered = analysis.recover_stale(conn)
            if recovered:
                log.warning("Re-queued %s stale job(s)", recovered)
            last_recovery = time.monotonic()
        heartbeat(conn, "idle")
        worked = run_once(conn)
        if time.monotonic() >= ml_not_before:
            try:
                worked = bool(run_model_loop(conn)) or worked
            except Exception:  # noqa: BLE001 - the photo queue must keep running if the model loop fails
                log.exception("model loop failed, next try in %s s", ML_RETRY_SECONDS)
                ml_not_before = time.monotonic() + ML_RETRY_SECONDS
        if not worked:
            stop.wait(s.worker_poll_seconds)
    heartbeat(conn, "stopped")
    conn.close()


def start_background(preload: bool = False) -> threading.Event:
    """In-process worker thread (single-process dev mode)."""
    stop = threading.Event()
    threading.Thread(target=serve, args=(stop, preload), name="nisaba-worker", daemon=True).start()
    return stop


def stop_on_signal() -> threading.Event:
    """An event that is set by the first SIGTERM or SIGINT."""
    stop = threading.Event()

    def request(*_):
        # One signal is enough: a second one would interrupt this handler. The event is set from a thread, because the
        # interrupted main thread may hold the event's lock and could then never release it.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        threading.Thread(target=stop.set).start()

    signal.signal(signal.SIGTERM, request)
    signal.signal(signal.SIGINT, request)
    return stop


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stop = stop_on_signal()
    log.info("Worker %s starting", WORKER_NAME)
    serve(stop)


if __name__ == "__main__":
    main()
