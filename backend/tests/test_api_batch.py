"""Tests for the authenticated GET batch transport."""
from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.routers import api_batch


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(api_batch.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=4)

    @app.get("/api/ping")
    async def ping(q: str | None = None):
        return {"pong": q}

    @app.get("/api/fail")
    async def fail():
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="missing item")

    @app.get("/api/empty")
    async def empty():
        from fastapi import Response

        return Response(status_code=204)

    @app.get("/api/events")
    async def events():
        return {"unused": True}

    return TestClient(app)


def test_batch_returns_json_and_errors_in_request_order():
    client = _client()
    response = client.post(
        "/api/_batch",
        json={"requests": ["/api/ping?q=hello", "/api/fail", "/api/empty"]},
    )
    assert response.status_code == 200
    results = response.json()["results"]
    assert [item["status"] for item in results] == [200, 404, 204]
    assert results[0]["json"] == {"pong": "hello"}
    assert results[1]["json"] == {"detail": "missing item"}
    assert "json" not in results[2]


def test_batch_forwards_cookie_and_identity_headers():
    app = FastAPI()
    app.include_router(api_batch.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=4)

    @app.get("/api/whoami")
    async def whoami(request: Request):
        return {
            "cookie": request.headers.get("cookie"),
            "user_id": request.headers.get("x-mnemox-user-id"),
        }

    client = TestClient(app)
    response = client.post(
        "/api/_batch",
        json={"requests": ["/api/whoami"]},
        headers={"X-Mnemox-User-Id": "4", "Cookie": "session=test-cookie"},
    )
    assert response.status_code == 200
    assert response.json()["results"][0]["json"] == {
        "cookie": "session=test-cookie",
        "user_id": "4",
    }


def test_batch_rejects_unsafe_or_streaming_paths():
    client = _client()
    for path in (
        "https://evil.example/api/ping",
        "/api/mcp",
        "/api/_batch",
        "/api/events",
        "/api/notes/1/download",
        "/not-api",
    ):
        response = client.post("/api/_batch", json={"requests": [path]})
        assert response.status_code == 400, path


def test_batch_enforces_request_cap():
    client = _client()
    response = client.post("/api/_batch", json={"requests": ["/api/ping"] * 31})
    assert response.status_code == 422


def test_batch_requires_authentication():
    from fastapi import HTTPException

    app = FastAPI()
    app.include_router(api_batch.router)

    def deny():
        raise HTTPException(status_code=401, detail="需要登录")

    app.dependency_overrides[get_current_user] = deny

    @app.get("/api/ping")
    async def ping():
        return {"pong": True}

    client = TestClient(app)
    response = client.post("/api/_batch", json={"requests": ["/api/ping"]})
    assert response.status_code == 401
