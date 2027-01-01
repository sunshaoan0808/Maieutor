"""Readiness probe: /health/ready must report DB reachability."""
import json

import pytest

from app import main as main_module


class _BrokenEngine:
    def connect(self):
        raise RuntimeError("db down")


@pytest.mark.asyncio
async def test_database_ready_false_when_engine_fails(monkeypatch):
    import app.database as database

    monkeypatch.setattr(database, "engine", _BrokenEngine())
    assert await main_module._database_ready(timeout=0.5) is False


@pytest.mark.asyncio
async def test_health_ready_reports_database_unreachable(monkeypatch):
    import app.database as database

    monkeypatch.setattr(database, "engine", _BrokenEngine())
    response = await main_module.health_ready()
    assert response.status_code == 503
    body = json.loads(response.body)
    assert body["database"] == "unreachable"


@pytest.mark.asyncio
async def test_health_ready_ok_with_live_test_database(monkeypatch):
    async def _all_workers_ok():
        return {"status": "ok"}

    monkeypatch.setattr(main_module, "health", _all_workers_ok)
    response = await main_module.health_ready()
    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["status"] == "ok"
    assert body["database"] == "ok"
