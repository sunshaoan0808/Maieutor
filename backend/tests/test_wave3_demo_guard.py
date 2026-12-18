"""Regression tests for W3-3 locked demo account write guards."""
from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from fastapi import FastAPI

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.main import app
from app.routers.oauth import router as oauth_router


@pytest.mark.asyncio
async def test_w3_3_locked_demo_account_blocked_across_sensitive_routes(monkeypatch):
    monkeypatch.setattr(settings, "LOCKED_DEMO_USERNAMES", "demo_locked")
    demo_user = SimpleNamespace(id=99, username="demo_locked", email="demo@example.test", is_active=True)

    async def _fake_user():
        return demo_user

    async def _fake_db():
        yield None

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_db] = _fake_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            checks = [
                ("POST", "/api/auth/logout-all", None),
                ("POST", "/api/auth/email/verify/send", None),
                ("DELETE", "/api/auth/email/pending", None),
                ("POST", "/api/rag/projections/1/retry", None),
                ("POST", "/api/rag/reindex/1", None),
                ("POST", "/api/rag/reindex-all", None),
                ("POST", "/api/obsidian/sync-vault", {"vault_path": "notes"}),
                (
                    "POST",
                    "/api/obsidian/sync-vault/schedules/conn-1/actions",
                    {"action": "pause"},
                ),
                (
                    "POST",
                    "/api/connectors/connections",
                    {"provider": "obsidian_server", "label": "Demo"},
                ),
            ]
            for method, url, payload in checks:
                resp = await client.request(method, url, json=payload)
                assert resp.status_code == 403, f"{method} {url} returned {resp.status_code}: {resp.text}"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    # Also verify OAuth grant lifecycle endpoints (mounted conditionally when MCP_ENABLED=true).
    oauth_app = FastAPI()
    oauth_app.include_router(oauth_router, prefix="/api/oauth")
    oauth_app.dependency_overrides[get_current_user] = _fake_user
    oauth_app.dependency_overrides[get_db] = _fake_db
    transport_oauth = httpx.ASGITransport(app=oauth_app)
    async with httpx.AsyncClient(transport=transport_oauth, base_url="http://test") as client:
        for method, url, payload in [
            ("PATCH", "/api/oauth/grants/1", {"lifetime_days": 30}),
            ("DELETE", "/api/oauth/grants/1", None),
        ]:
            resp = await client.request(method, url, json=payload)
            assert resp.status_code == 403, f"{method} {url} returned {resp.status_code}: {resp.text}"
