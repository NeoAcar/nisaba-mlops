"""The grower's site and key must not reach what belongs to the operators."""
import importlib

import pytest
from fastapi.testclient import TestClient

from nisaba.access import operator_only
from nisaba.settings import reset_settings

OPERATOR = [("GET", "/ml/status"), ("POST", "/ml/rollback"), ("GET", "/monitoring"), ("POST", "/admin/faults"),
            ("POST", "/clock"), ("GET", "/models"), ("POST", "/jobs/3/retry")]
GROWER = [("GET", "/clock"), ("GET", "/twin"), ("POST", "/events"), ("GET", "/jobs/3"), ("POST", "/media"), ("GET", "/season")]


def test_which_requests_are_for_operators():
    assert all(operator_only(*r) for r in OPERATOR) and not any(operator_only(*r) for r in GROWER)


def test_api_asks_for_the_operator_key(conn, monkeypatch):
    from nisaba import api
    monkeypatch.setenv("NISABA_API_KEY", "grower")
    monkeypatch.setenv("NISABA_ADMIN_KEY", "operator")
    reset_settings()
    api._local.__dict__.clear()
    with TestClient(api.app) as client:
        for method, path in OPERATOR:
            assert client.request(method, path, headers={"X-API-Key": "grower"}).status_code == 401, path
        assert client.get("/ml/status", headers={"X-API-Key": "operator"}).status_code == 200
        for key in ("grower", "operator"):
            assert client.get("/events", headers={"X-API-Key": key}).status_code == 200
            assert client.get("/metrics", headers={"X-API-Key": key}).status_code == 200
        assert client.get("/events").status_code == 401
    api._local.__dict__.clear()


@pytest.mark.parametrize("site, status, title", [("", 403, "<title>Nisaba</title>"), ("admin", 502, "<title>Nisaba operations</title>")])
def test_growers_site_refuses_operator_requests(monkeypatch, site, status, title):
    import ui.server
    monkeypatch.setenv("NISABA_UI", site)
    monkeypatch.setenv("NISABA_API_URL", "http://127.0.0.1:9")   # nothing listens: 502 means it was forwarded
    server = importlib.reload(ui.server)
    with TestClient(server.app) as client:
        assert title in client.get("/").text
        for path in ("/api/ml/status", "/api/ml/status/", "/api//ml/status", "/api/events/%2e%2e/ml/status"):
            assert client.get(path).status_code == status, path
        assert client.post("/api/ml/rollback").status_code == status
        assert client.get("/api/twin").status_code == 502
