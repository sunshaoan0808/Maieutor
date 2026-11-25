"""Execution resume is a new read-only model turn; explicit consent and one claim."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.chat import ChatConversation, ChatExecutionResume, ChatMessage, ChatToolCall, ChatTurn
from app.models.user import User
from app.routers.execution_resume import router
from app.routers.chat import ChatRequest
from app.utils.utc import utc_now_db
import app.main  # noqa: F401


class SafeExecutionResumeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'agent.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/chat")
        async def database():
            async with self.factory() as session:
                yield session
        self.user_id = 0
        self.app.dependency_overrides[get_db] = database
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.user_id)
        self.captured = []

        async with self.factory.begin() as db:
            users = [
                User(username="resumea", email="resumea@example.com", hashed_password="x"),
                User(username="resumeb", email="resumeb@example.com", hashed_password="x"),
            ]
            db.add_all(users)
            await db.flush()
            self.users = [u.id for u in users]
            conversations = [ChatConversation(user_id=u.id, title="Test") for u in users]
            db.add_all(conversations)
            await db.flush()
            self.convs = [c.id for c in conversations]
            self.runs = [str(uuid4()), str(uuid4())]
            for uid, cid, tid in zip(self.users, self.convs, self.runs):
                db.add(ChatTurn(
                    id=tid, user_id=uid, conversation_id=cid, request_hash="f"*64,
                    status="interrupted", context_diagnostics="{}",
                    updated_at=utc_now_db() - timedelta(minutes=3),
                ))
                db.add(ChatMessage(conversation_id=cid, turn_id=tid, role="user",
                                   content="帮我继续复习 Tool Calling 的工作流", status="completed"))
                db.add(ChatMessage(conversation_id=cid, turn_id=tid, role="assistant",
                                   content="已经完成检索", status="interrupted"))
            await db.flush()
            db.add(ChatToolCall(
                user_id=self.users[0], conversation_id=self.convs[0],
                turn_id=self.runs[0], call_id="call-1", round=1, call_index=0,
                tool_name="search_notes", args='{"api_key":"TOP_SECRET_DO_NOT_REPLAY"}',
                status="ok", result_text="raw private notes", result_digest="found relevant notes",
                sources="[]", duration_ms=5,
            ))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def fake_chat_send(self, body, db, current_user, request):
        self.captured.append(body)
        async def stream():
            yield 'data: {"type":"run_started","run_id":"' + str(body.turn_id) + '"}\n\n'
            yield 'data: [DONE]\n\n'
        return StreamingResponse(stream(), media_type="text/event-stream")

    async def test_explicit_resume_reuses_checkpoint_without_secret_or_duplicate_run(self):
        self.user_id = self.users[0]
        url = f"/api/chat/executions/{self.runs[0]}/resume"
        no_consent = await self.client.post(url, json={"conversation_id": self.convs[0],
                                                       "confirm_new_model_call": False})
        self.assertEqual(no_consent.status_code, 400)
        with patch("app.routers.execution_resume.chat_send", side_effect=self.fake_chat_send):
            started = await self.client.post(url, json={"conversation_id": self.convs[0],
                                                        "confirm_new_model_call": True})
            self.assertEqual(started.status_code, 200, started.text)
            self.assertIn("[DONE]", started.text)
        self.assertEqual(len(self.captured), 1)
        req = self.captured[0]
        self.assertIsInstance(req, ChatRequest)
        self.assertEqual(req._resume_source_turn_id, self.runs[0])
        self.assertEqual(req.message, "继续上次中断的回答")
        self.assertIn("found relevant notes", req._resume_context_prompt)
        self.assertIn("只读工具", req._resume_context_prompt)
        self.assertNotIn("TOP_SECRET_DO_NOT_REPLAY", req._resume_context_prompt)
        self.assertNotIn("raw private notes", req._resume_context_prompt)
        self.assertNotEqual(str(req.turn_id), self.runs[0])
        async with self.factory() as db:
            claim = await db.get(ChatExecutionResume, self.runs[0])
            self.assertEqual(claim.resumed_turn_id, str(req.turn_id))
        duplicate = await self.client.post(url, json={"conversation_id": self.convs[0],
                                                      "confirm_new_model_call": True})
        self.assertEqual(duplicate.status_code, 409)

    async def test_provider_preflight_failure_releases_unstarted_claim(self):
        self.user_id = self.users[0]
        url = f"/api/chat/executions/{self.runs[0]}/resume"
        async def missing_provider(*args, **kwargs):
            raise HTTPException(503, "AI provider unavailable")
        with patch("app.routers.execution_resume.chat_send", side_effect=missing_provider):
            failed = await self.client.post(url, json={
                "conversation_id": self.convs[0], "confirm_new_model_call": True})
            self.assertEqual(failed.status_code, 503)
        async with self.factory() as db:
            self.assertIsNone(await db.get(ChatExecutionResume, self.runs[0]))
        with patch("app.routers.execution_resume.chat_send", side_effect=self.fake_chat_send):
            retry = await self.client.post(url, json={
                "conversation_id": self.convs[0], "confirm_new_model_call": True})
            self.assertEqual(retry.status_code, 200)

    async def test_other_user_cannot_restart_or_view_foreign_turn(self):
        self.user_id = self.users[1]
        denied = await self.client.post(f"/api/chat/executions/{self.runs[0]}/resume",
            json={"conversation_id": self.convs[0], "confirm_new_model_call": True})
        self.assertEqual(denied.status_code, 404)
        mismatched = await self.client.post(f"/api/chat/executions/{self.runs[0]}/resume",
            json={"conversation_id": self.convs[1], "confirm_new_model_call": True})
        self.assertEqual(mismatched.status_code, 404)

    async def test_recent_stream_and_completed_turn_are_not_eligible(self):
        self.user_id = self.users[0]
        async with self.factory.begin() as db:
            turn = await db.get(ChatTurn, self.runs[0])
            turn.status = "streaming"
            turn.updated_at = utc_now_db()
        running = await self.client.post(f"/api/chat/executions/{self.runs[0]}/resume",
            json={"conversation_id": self.convs[0], "confirm_new_model_call": True})
        self.assertEqual(running.status_code, 409)
        async with self.factory.begin() as db:
            turn = await db.get(ChatTurn, self.runs[0])
            turn.status = "completed"
        finished = await self.client.post(f"/api/chat/executions/{self.runs[0]}/resume",
            json={"conversation_id": self.convs[0], "confirm_new_model_call": True})
        self.assertEqual(finished.status_code, 409)

    async def test_stale_stream_is_marked_interrupted_before_new_read_only_turn(self):
        self.user_id = self.users[0]
        async with self.factory.begin() as db:
            turn = await db.get(ChatTurn, self.runs[0])
            turn.status = "streaming"
            turn.updated_at = utc_now_db() - timedelta(minutes=15)
        with patch("app.routers.execution_resume.chat_send", side_effect=self.fake_chat_send):
            result = await self.client.post(f"/api/chat/executions/{self.runs[0]}/resume",
                json={"conversation_id": self.convs[0], "confirm_new_model_call": True})
            self.assertEqual(result.status_code, 200, result.text)
        async with self.factory() as db:
            old = await db.get(ChatTurn, self.runs[0])
            self.assertEqual(old.status, "interrupted")
            assistant = await db.scalar(select(ChatMessage).where(
                ChatMessage.conversation_id == self.convs[0],
                ChatMessage.turn_id == self.runs[0], ChatMessage.role == "assistant"))
            self.assertEqual(assistant.status, "interrupted")
