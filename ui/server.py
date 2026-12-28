"""Nisaba web interface: serves the static app in ui/web and forwards /api/* to the REST API.

    uvicorn ui.server:app --port 8501

The browser never sees the API key: this process adds it. Only pages served from
here may write (cross-site requests are refused), because the key is added for everyone who can reach the port.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

API = os.environ.get("NISABA_API_URL", "http://localhost:8000")
WEB = Path(__file__).with_name("web")
MAX_BODY = 32 * 1024 * 1024
PASS_REQUEST = ("content-type", "idempotency-key", "accept", "if-none-match", "if-modified-since")
PASS_RESPONSE = ("content-type", "etag", "last-modified", "cache-control")


@asynccontextmanager
async def lifespan(app: FastAPI):
    key = os.environ.get("NISABA_API_KEY")
    async with httpx.AsyncClient(base_url=API, timeout=300, headers={"X-API-Key": key} if key else None) as client:
        app.state.api = client
        yield


app = FastAPI(title="Nisaba web interface", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if not request.url.path.startswith(("/api/", "/vendor/", "/fonts/")):
        response.headers["Cache-Control"] = "no-cache"  # revalidate, so an update shows at once
    return response


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PATCH"])
async def forward(path: str, request: Request):
    if request.method != "GET" and request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return JSONResponse({"error": "Cross-site requests are not allowed"}, status_code=403)
    if int(request.headers.get("content-length") or 0) > MAX_BODY:
        return JSONResponse({"error": "File is too large"}, status_code=413)
    try:
        answer = await request.app.state.api.request(
            request.method, "/" + path, params=request.query_params, content=await request.body(),
            headers={k: v for k, v in request.headers.items() if k in PASS_REQUEST})
    except httpx.HTTPError:
        return JSONResponse({"error": "The API is not reachable", "type": "Unreachable"}, status_code=502)
    return Response(answer.content, answer.status_code,
                    {k: v for k, v in answer.headers.items() if k in PASS_RESPONSE})


app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
