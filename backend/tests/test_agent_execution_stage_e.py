"""Stage E structured SSE invariants and durable recovery, all offline."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.chat import ChatConversation, ChatToolCall, ChatTurn
from app.models.user import User
from app.routers.execution_runs import router
from app.services.agent_execution_stream import execution_event_stream
import app.main  # noqa: F401 - register model metadata


def decode(frame):
    return json.loads(next(line[6:] for line in frame.splitlines() if line.startswith("data: ")))


def structured(frames):
    return [decode(frame) for frame in frames if frame.startswith('data: {') and '"event_id"' in frame]


class StructuredStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_ordered_lifecycle_and_completion_only_after_durable_done(self):
        async def upstream():
            yield ': ping\n\n'
            yield 'data: {"content":"hello"}\n\n'
            yield 'data: {"type":"tool_call_started","call_id":"c1","tool":"search_notes","preview":"notes","args":{"secret":"never"}}\n\n'
            yield 'data: {"type":"tool_call_finished","call_id":"c1","tool":"search_notes","status":"ok","duration_ms":12,"summary":"found one"}\n\n'
            yield 'data: [DONE]\n\n'
        frames = [part async for part in execution_event_stream(upstream(), "r-1")]
        records = structured(frames)
        self.assertEqual([r["type"] for r in records], [
            "run_started", "text_delta", "phase_started",
            "tool_call_started", "tool_call_finished", "run_completed",
        ])
        self.assertEqual([r["seq"] for r in records], list(range(1, len(records)+1)))
        self.assertTrue(all(r["run_id"] == "r-1" for r in records))
        self.assertTrue(all(r["timestamp"].endswith("Z") for r in records))
        self.assertNotIn("secret", json.dumps(records))
        self.assertEqual(frames[-1], 'data: [DONE]\n\n')
        self.assertIn(": ping\n\n", frames)

    async def test_failure_not_marked_completed_or_tool_restarted(self):
        async def upstream():
            yield 'data: {"type":"tool_call_started","call_id":"c","tool":"t"}\n\n'
            yield 'data: {"error":"provider unavailable"}\n\n'
        frames = [part async for part in execution_event_stream(upstream(), "r-2")]
        records = structured(frames)
        self.assertIn("run_failed", [r["type"] for r in records])
        self.assertNotIn("run_completed", [r["type"] for r in records])
        self.assertIn("provider unavailable", frames[-1])

    async def test_unfinished_stream_without_done_does_not_report_success(self):
        async def upstream():
            yield 'data: {"content":"partial"}\n\n'
        frames = [part async for part in execution_event_stream(upstream(), "r-3")]
        records = structured(frames)
        self.assertEqual([r["type"] for r in records], ["run_started", "text_delta"])

    async def test_confirmation_draft_remains_unexecuted(self):
        async def upstream():
            yield 'data: {"type":"draft_created","draft":{"id":23,"payload":{"note":"example"}}}\n\n'
            yield 'data: [DONE]\n\n'
        frames = [part async for part in execution_event_stream(upstream(), "r-4")]
        records = structured(frames)
        self.assertIn("confirmation_required", [r["type"] for r in records])
        self.assertTrue(all("payload" not in r for r in records))


class RecoveryReadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'recovery.db'}")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/chat")
        async def database():
            async with self.factory() as session:
                yield session
        self.app.dependency_overrides[get_db] = database
        self.uid = 0
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.uid)
        async with self.factory.begin() as db:
            users = [
                User(username="p2a", email="p2a@qa.invalid", hashed_password="x"),
                User(username="p2b", email="p2b@qa.invalid", hashed_password="x"),
            ]
            db.add_all(users)
            await db.flush()
            self.user_ids = [user.id for user in users]
            convs = [ChatConversation(user_id=user.id, title="Test") for user in users]
            db.add_all(convs)
            await db.flush()
            self.convs = [conv.id for conv in convs]
            ids = [str(uuid4()), str(uuid4())]
            db.add_all([
                ChatTurn(id=rid, user_id=user.id, conversation_id=conv.id,
                    request_hash="r"*64, context_diagnostics="{}",
                    status="interrupted", updated_at=datetime(2026, 11, 17))
                for rid, user, conv in zip(ids, users, convs)
            ])
            self.runs = ids
            db.add(ChatToolCall(
                user_id=users[0].id, conversation_id=convs[0].id,
                turn_id=ids[0], call_id="c-1", round=1, call_index=0,
                tool_name="search_notes",
                args='{"private_key":"DO_NOT_EXPOSE"}',
                status="ok", result_text="private raw results",
                result_digest="searched", sources='[]', duration_ms=5,
            ))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_owner_only_and_no_secret_or_raw_results(self):
        self.uid = self.user_ids[0]
        response = await self.client.get(f"/api/chat/executions/{self.runs[0]}", params={"conversation_id": self.convs[0]})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["status"], "interrupted")
        self.assertEqual(data["steps"][0]["tool"], "search_notes")
        self.assertFalse(data["can_auto_reexecute_tools"])
        self.assertFalse(data["can_resume_model"])
        self.assertTrue(data["updated_at"].endswith("Z"))
        self.assertNotIn("DO_NOT_EXPOSE", response.text)
        self.assertNotIn("private raw results", response.text)
        self.uid = self.user_ids[1]
        denied = await self.client.get(f"/api/chat/executions/{self.runs[0]}", params={"conversation_id": self.convs[0]})
        self.assertEqual(denied.status_code, 404)
        cross = await self.client.get(f"/api/chat/executions/{self.runs[0]}", params={"conversation_id": self.convs[1]})
        self.assertEqual(cross.status_code, 404)
