from datetime import timedelta

import pytest

from nisaba import analysis, clock, db, estimates, media, records, worker
from nisaba.errors import InvalidInput


def _upload(conn, jpeg_bytes, color=(200, 40, 40), **kw):
    return media.save_media(conn, jpeg_bytes(color), kind_hint="fruit", **kw)


def _ready_now(conn):
    """Make backed-off jobs claimable immediately."""
    conn.execute("UPDATE jobs SET available_at = ?", (clock.iso(clock.utc_now() - timedelta(seconds=1)),))


def test_media_dedupe_and_validation(conn, jpeg_bytes):
    a = _upload(conn, jpeg_bytes)
    b = _upload(conn, jpeg_bytes)
    assert b["duplicate"] and a["id"] == b["id"]
    with pytest.raises(InvalidInput):
        media.save_media(conn, b"not an image")
    with pytest.raises(InvalidInput):
        media.save_media(conn, jpeg_bytes(size=(20, 20)))


def test_job_success_and_reuse(conn, jpeg_bytes, stub):
    item = _upload(conn, jpeg_bytes)
    job = analysis.enqueue(conn, item["id"], "fruit", idempotency_key="req-1")
    assert analysis.enqueue(conn, item["id"], "fruit", idempotency_key="req-1")["id"] == job["id"]
    assert analysis.enqueue(conn, item["id"], "fruit")["reused"] == "already_in_progress"
    assert worker.drain(conn, lambda task: stub(count=5)) == 1
    done = analysis.get_job(conn, job["id"])
    assert done["status"] == "succeeded"
    run = analysis.get_run(conn, done["run_id"])
    assert run["effective_count"] == 5 and run["model_versions"] == {"stub": "test@0"}
    assert analysis.enqueue(conn, item["id"], "fruit")["reused"] == "already_analysed"
    assert analysis.enqueue(conn, item["id"], "fruit", force=True)["reused"] is None


def test_retry_then_fail_then_manual_retry(conn, jpeg_bytes, stub):
    item = _upload(conn, jpeg_bytes)
    job = analysis.enqueue(conn, item["id"], "fruit")
    analyzer = stub(fail_times=10)
    for _ in range(3):
        _ready_now(conn)
        worker.run_once(conn, lambda task: analyzer)
    failed = analysis.get_job(conn, job["id"])
    assert failed["status"] == "failed" and failed["attempts"] == 3 and "model crashed" in failed["last_error"]
    assert conn.execute("SELECT COUNT(*) n FROM analysis_runs").fetchone()["n"] == 0
    analysis.retry(conn, job["id"])
    worker.drain(conn, lambda task: stub())
    assert analysis.get_job(conn, job["id"])["status"] == "succeeded"
    assert conn.execute("SELECT COUNT(*) n FROM analysis_runs").fetchone()["n"] == 1


def test_injected_fault_recovers_on_retry(conn, jpeg_bytes, stub):
    item = _upload(conn, jpeg_bytes)
    analysis.set_fault(conn, "fruit", 1)
    job = analysis.enqueue(conn, item["id"], "fruit")
    worker.run_once(conn, lambda task: stub())
    assert analysis.get_job(conn, job["id"])["status"] == "queued"
    _ready_now(conn)
    worker.run_once(conn, lambda task: stub())
    assert analysis.get_job(conn, job["id"])["status"] == "succeeded"
    assert analysis.faults(conn)["fruit"] == 0


def test_stale_running_job_is_requeued(conn, jpeg_bytes):
    item = _upload(conn, jpeg_bytes)
    job = analysis.enqueue(conn, item["id"], "fruit")
    analysis.claim_next(conn)
    old = clock.iso(clock.utc_now() - timedelta(hours=1))
    conn.execute("UPDATE jobs SET started_at = ? WHERE id = ?", (old, job["id"]))
    assert analysis.recover_stale(conn) == 1
    assert analysis.get_job(conn, job["id"])["status"] == "queued"


def test_corrections_and_quantity_estimate(conn, jpeg_bytes, stub):
    records.update_profile(conn, {"row_count": 10}, source="t")
    records.record_event(conn, "sample_weight", {"sampled_fruit_count": 4, "total_mass_g": 500}, source="t")
    a = _upload(conn, jpeg_bytes, (200, 40, 40), sample_id="row-1", sample_unit="row")
    b = _upload(conn, jpeg_bytes, (40, 200, 40), sample_id="row-2", sample_unit="row")
    for item in (a, b):
        analysis.enqueue(conn, item["id"], "fruit")
    worker.drain(conn, lambda task: stub(count=4))
    runs = analysis.list_runs(conn, "fruit")
    analysis.correct_run(conn, runs[0]["id"], corrected_count=6, source="t")
    est = estimates.estimate_quantity(conn, [r["id"] for r in runs], unit="row")
    result = est["result"]
    assert result["estimated_visible_fruit"] == 50  # mean(4, 6) * 10 rows
    assert result["estimated_visible_mass_kg"] == 6.25  # 50 * 125 g
    assert result["corrected_samples"] == 1 and result["units_source"] == "field_profile"
    assert est["inputs"]["sample_weight_event_id"] is not None
    with pytest.raises(InvalidInput):
        estimates.estimate_quantity(conn, [runs[0]["id"]], unit="plant")
    with pytest.raises(InvalidInput):
        analysis.correct_run(conn, runs[0]["id"], corrected_count=2, corrected_ripe_count=3, source="t")


def test_records_survive_reconnect(conn, jpeg_bytes, stub):
    records.record_event(conn, "irrigation", {"litres": 75}, source="t")
    item = _upload(conn, jpeg_bytes)
    analysis.enqueue(conn, item["id"], "fruit")
    worker.drain(conn, lambda task: stub())
    conn.close()
    fresh = db.connect()
    assert records.list_events(fresh, "irrigation")[0]["data"]["litres"] == 75
    assert analysis.list_runs(fresh)[0]["effective_count"] == 3
    fresh.close()
