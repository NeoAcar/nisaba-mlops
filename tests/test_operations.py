"""Backup, release number, and that the dashboard only asks for metrics the API really serves."""
import json
import re
import signal
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient

from nisaba import backup, monitoring, records
from nisaba.settings import PROJECT_ROOT, reset_settings


def test_backup_copies_a_database_that_is_in_use(conn, monkeypatch):
    records.record_event(conn, "irrigation", {"litres": 140}, occurred_at="2025-03-01T07:00:00", source="form")
    monkeypatch.setattr(backup, "KEEP", 2)
    copies = [backup.backup(f"before-v1.{i}/x") for i in range(3)]
    assert not copies[0].exists() and copies[1].exists()   # only the newest ones are kept
    with sqlite3.connect(copies[2]) as copy:
        assert copy.execute("SELECT COUNT(*) FROM field_events").fetchone()[0] == 1


def test_health_and_metrics_name_the_release(conn, monkeypatch):
    from nisaba import api
    monkeypatch.setenv("NISABA_VERSION", "v9.9.9")
    reset_settings()
    api._local.__dict__.clear()
    with TestClient(api.app) as client:
        assert client.get("/health").json()["release"] == "v9.9.9"
        text = client.get("/metrics").text
    api._local.__dict__.clear()
    assert 'nisaba_build_info{release="v9.9.9"} 1' in text
    assert 'nisaba_alert{kind="worker_down",level="critical"} 1' in text


def test_dashboard_and_alert_rules_use_existing_metrics():
    served = set(re.findall(r'metric\("(nisaba_\w+)"', (PROJECT_ROOT / "nisaba" / "monitoring.py").read_text()))
    dashboard = json.loads((PROJECT_ROOT / "monitoring/grafana/dashboards/nisaba.json").read_text())
    queries = [t["expr"] for p in dashboard["panels"] for t in p["targets"]]
    queries += [a["expr"] for a in dashboard["annotations"]["list"]]
    queries += re.findall(r"expr: (.*)", (PROJECT_ROOT / "monitoring/alerts.yml").read_text())
    used = {name for q in queries for name in re.findall(r"nisaba_\w+", q)}
    assert used and used <= served, used - served
    assert monitoring.WORKER_ALIVE_SECONDS == 30   # the number in the panel description


def test_worker_stops_under_a_burst_of_signals():
    """run_dev.sh used to send its stop signal many times, and the worker locked itself up in the handler."""
    code = ("from nisaba.worker import stop_on_signal\nstop = stop_on_signal()\nprint('ready', flush=True)\n"
            "while not stop.is_set(): stop.wait(0.001)")
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, cwd=PROJECT_ROOT)
    try:
        assert p.stdout.readline() == "ready\n"
        for _ in range(3000):
            p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=15) == 0
    finally:
        p.kill()
