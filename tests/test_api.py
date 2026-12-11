import pytest
from fastapi.testclient import TestClient

from nisaba import api, db, worker


@pytest.fixture
def client():
    api._local.__dict__.clear()  # fresh per-thread connections for this test's database
    with TestClient(api.app) as c:
        yield c
    api._local.__dict__.clear()


def test_event_flow_and_idempotency(client):
    body = {"kind": "irrigation", "occurred_at": "2025-03-01T07:00", "data": {"litres": 120}}
    first = client.post("/events", json=body, headers={"Idempotency-Key": "abc"})
    second = client.post("/events", json=body, headers={"Idempotency-Key": "abc"})
    assert first.status_code == 201 and second.json()["duplicate"] is True
    bad = client.post("/events", json={"kind": "irrigation", "data": {"litres": -1}})
    assert bad.status_code == 422 and "litres" in bad.json()["error"]
    fix = client.post(f"/events/{first.json()['id']}/corrections", json={"changes": {"litres": 100}})
    assert fix.json()["data"]["litres"] == 100
    assert client.get("/irrigation/summary").json()["total_litres"] == 100


def test_upload_analyse_and_monitor(client, jpeg_bytes, stub):
    up = client.post("/media", files={"file": ("a.jpg", jpeg_bytes(), "image/jpeg")},
                     data={"kind_hint": "fruit", "sample_id": "row-1", "sample_unit": "row"})
    assert up.status_code == 201
    media_id = up.json()["id"]
    job = client.post("/analyses", json={"media_id": media_id, "task": "fruit"}).json()
    assert job["status"] == "queued"
    conn = db.connect()
    worker.drain(conn, lambda task: stub(count=7))
    run_id = client.get(f"/jobs/{job['id']}").json()["run_id"]
    assert client.get(f"/runs/{run_id}").json()["effective_count"] == 7
    corrected = client.post(f"/runs/{run_id}/corrections", json={"corrected_count": 9}).json()
    assert corrected["effective_count"] == 9
    overview = client.get("/monitoring").json()
    assert overview["jobs"]["by_status"]["succeeded"] == 1
    assert overview["model_quality"]["corrections"]["fruit_count_mae_vs_corrections"] == 2
    assert overview["requests"]["count"] > 0
    metrics = client.get("/metrics").text
    assert 'nisaba_jobs{status="succeeded"} 1' in metrics
    conn.close()


def test_unknown_ids_return_404(client):
    assert client.get("/runs/999").status_code == 404
    assert client.get("/media/999").status_code == 404
    assert client.post("/conversations/999/messages", json={"text": "hi"}).status_code == 422


def test_clock_and_status(client):
    assert client.post("/clock", json={"advance_hours": 2}).json()["replay_now"] == "2025-03-01T10:00:00+05:30"
    status = client.get("/field/status").json()
    assert status["status"] == "ok" and status["latest_reading_time"] <= "2025-03-01T10:00:00+05:30"


def test_assistant_without_key_reports_unavailable(client):
    cid = client.post("/conversations").json()["conversation_id"]
    response = client.post(f"/conversations/{cid}/messages", json={"text": "hello"})
    assert response.status_code == 503 and "DEEPSEEK_API_KEY" in response.json()["error"]
