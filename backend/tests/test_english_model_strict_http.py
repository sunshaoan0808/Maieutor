"""L3 English language prompt reaches a strict fake upstream via the real SDK."""
from __future__ import annotations

import json
import socket
import threading
import time
from unittest.mock import AsyncMock, patch

import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.factory import AIProviderFactory
from app.database import Base
from app.models.user import User
from app.routers.notes import NoteSuggestRequest, suggest_note_metadata

WIRE = []


async def strict_completion(req: Request):
    assert req.url.path == "/v1/chat/completions"
    assert req.headers.get("authorization", "").startswith("Bearer ")
    body = await req.json()
    WIRE.append(body)
    if (not isinstance(body.get("model"), str) or not isinstance(body.get("messages"), list)
            or body.get("stream") not in (None, False)):
        return JSONResponse({"error": {"message": "invalid wire shape"}}, status_code=400)
    messages = body["messages"]
    if not any(m.get("role") == "system" and "Respond in English" in m.get("content", "") for m in messages):
        return JSONResponse({"error": {"message": "missing English system instruction"}}, status_code=400)
    if not any(m.get("role") == "user" and "retrieval practice" in m.get("content", "") for m in messages):
        return JSONResponse({"error": {"message": "missing actual user prompt"}}, status_code=400)
    return JSONResponse({
        "id": "strict-english-response", "object": "chat.completion",
        "model": "strict-english", "choices": [
            {"index": 0, "message": {"role": "assistant", "content": json.dumps({
                "title": "Retrieval practice explained", "tags": ["memory", "learning"]
            })}, "finish_reason": "stop"}
        ],
    })


@pytest.fixture
def upstream():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    app = Starlette(routes=[Route("/v1/chat/completions", strict_completion, methods=["POST"])])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)
    else:
        raise AssertionError("strict fake upstream unavailable")
    try:
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=8)


@pytest.mark.asyncio
async def test_english_note_generation_real_sdk_http(upstream, tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "english-model.sqlite"))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    provider = AIProviderFactory.create_provider_from_settings(
        provider_name="custom", api_key="sk-strict-local-fixture-only",
        model="strict-english", base_url=f"http://127.0.0.1:{upstream}/v1",
        api_protocol="chat_completions",
    )
    provider.client.max_retries = 0
    WIRE.clear()
    try:
        async with sessions() as db:
            user = User(username="english_model", email="english_model@example.com", hashed_password="fixture",
                        locale="en-US", is_active=True)
            db.add(user)
            await db.flush()
            with patch("app.routers.notes.AIProviderFactory.create_provider", new=AsyncMock(return_value=provider)):
                result = await suggest_note_metadata(
                    NoteSuggestRequest(content="Explain retrieval practice and spaced review.", context="study skills"),
                    db=db, current_user=user,
                )
            assert result["title"] == "Retrieval practice explained"
            assert result["tags"] == ["memory", "learning"]
            assert len(WIRE) == 1
            assert WIRE[0]["messages"][0]["role"] == "system"
            assert "Respond in English" in WIRE[0]["messages"][0]["content"]
            assert WIRE[0]["messages"][1]["role"] == "user"
    finally:
        await provider.client.close()
        await engine.dispose()
