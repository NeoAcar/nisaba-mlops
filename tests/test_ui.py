"""The web interface server: static files, and the forwarder that keeps the API key out of the browser."""
import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ui import server

SEEN: list[httpx.Request] = []


@pytest.fixture()
def web():
    SEEN.clear()

    def api(request: httpx.Request) -> httpx.Response:
        SEEN.append(request)
        if request.url.path == "/down":
            raise httpx.ConnectError("refused")
        return httpx.Response(201 if request.method == "POST" else 200, json={"path": request.url.path})

    with TestClient(server.app) as client:
        server.app.state.api = httpx.AsyncClient(base_url="http://api", transport=httpx.MockTransport(api),
                                                 headers={"X-API-Key": "secret"})
        yield client


def test_page_and_every_local_file_it_needs_are_served(web):
    page = web.get("/")
    assert page.status_code == 200 and "Nisaba" in page.text
    files = re.findall(r'(?:src|href)="([\w./-]+\.\w+)"', page.text)
    for js in Path(server.WEB).glob("*.js"):
        files += re.findall(r'from "\./([\w./-]+)"', js.read_text(encoding="utf-8"))
    files += re.findall(r"url\(([\w./-]+)\)", (server.WEB / "style.css").read_text())
    assert len(files) > 10
    for name in set(files):
        assert web.get("/" + name).status_code == 200, name
    assert "http" not in re.sub(r"http://www\.w3\.org\S*", "", page.text)  # nothing is loaded from other sites


def test_forwards_with_the_key_and_never_returns_it(web):
    r = web.post("/api/events?x=1", json={"kind": "observation"}, headers={"Idempotency-Key": "k1", "X-API-Key": "forged"})
    assert r.status_code == 201 and r.json() == {"path": "/events"}
    sent = SEEN[-1]
    assert sent.headers["x-api-key"] == "secret" and sent.headers["idempotency-key"] == "k1"
    assert sent.url.query == b"x=1" and b"observation" in sent.content
    assert "secret" not in str(r.headers) + r.text


def test_other_sites_cannot_write(web):
    r = web.post("/api/ml/rollback", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403 and not SEEN


def test_api_down_gives_a_clear_answer(web):
    r = web.get("/api/down")
    assert r.status_code == 502 and r.json()["type"] == "Unreachable"
