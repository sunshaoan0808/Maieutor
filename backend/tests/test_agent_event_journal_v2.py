"""Offline runtime V2: append-only event journal, replay pagination and ownership."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.chat import ChatConversation, ChatTurn
from app.models.execution_journal import ChatExecutionEvent
from app.models.user import User
from app.routers.execution_runs import router
from app.services.agent_execution_stream import execution_event_stream
from app.services.execution_journal import append_execution_event, sanitize_execution_event
from app.utils.utc import utc_now_db
import app.main  # noqa: F401 - register all models


class DurableJournalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'runtime.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/chat")

        async def get_test_db():
            async with self.sessionmaker() as db:
                yield db

        self.uid = 0
        self.app.dependency_overrides[get_db] = get_test_db
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.uid)
        async with self.sessionmaker.begin() as db:
            users = [User(username="runtimeone", email="runtimeone@example.com", hashed_password="x"),
                     User(username="runtimetwo", email="runtimetwo@example.com", hashed_password="x")]
            db.add_all(users)
            await db.flush()
            self.users = [u.id for u in users]
            conversations = [ChatConversation(user_id=u.id, title="Runtime") for u in users]
            db.add_all(conversations)
            await db.flush()
            self.convs = [c.id for c in conversations]
            self.runs = [str(uuid4()), str(uuid4())]
            for uid, cid, rid in zip(self.users, self.convs, self.runs):
                db.add(ChatTurn(id=rid, user_id=uid, conversation_id=cid,
                                status="streaming", request_hash="9"*64,
                                updated_at=utc_now_db(), context_diagnostics="{}"))
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://qa")

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.tmp.cleanup()

    def metadata(self, seq, kind="tool_call_started", **kw):
        return {
            "type": kind, "run_id": self.runs[0], "seq": seq,
            "event_id": f"{self.runs[0]}:{seq}",
            "timestamp": "2026-11-17T10:00:00Z",
            "call_id": "safe-step-1", "tool": "search_notes",
            "status": "running", **kw,
        }

    async def test_append_allowlist_never_persists_text_secrets_or_raw_args(self):
        original = self.metadata(
            2, args={"secret":"DO_NOT_STORE_KEY"}, content="private generation",
            result_text="DO_NOT_STORE_RAW_RESULT", preview="private note",
            summary="PRIVATE_SUMMARY", error="provider secret",
        )
        self.assertTrue(await append_execution_event(
            self.users[0], self.convs[0], original, sessionmaker=self.sessionmaker))
        async with self.sessionmaker() as db:
            event = await db.scalar(select(ChatExecutionEvent).where(
                ChatExecutionEvent.turn_id == self.runs[0], ChatExecutionEvent.seq == 2))
            self.assertIsNotNone(event)
            self.assertNotIn("DO_NOT_STORE_KEY", json.dumps(event.payload))
            self.assertNotIn("DO_NOT_STORE_RAW_RESULT", json.dumps(event.payload))
            self.assertNotIn("PRIVATE_SUMMARY", json.dumps(event.payload))
            self.assertNotIn("args", event.payload)
            self.assertNotIn("content", event.payload)
        self.assertIsNone(sanitize_execution_event(self.metadata(3, kind="text_delta")))
        self.assertFalse(await append_execution_event(
            self.users[0], self.convs[0],
            {"type": "text_delta", "run_id": self.runs[0], "seq": 3, "content": "secret"},
            sessionmaker=self.sessionmaker))

    async def test_scoped_paginated_replay_does_not_rerun_tools(self):
        for seq, kind in ((1, "run_started"), (4, "tool_call_started"),
                          (7, "tool_call_finished"), (15, "run_completed")):
            self.assertTrue(await append_execution_event(
                self.users[0], self.convs[0], self.metadata(seq, kind=kind),
                sessionmaker=self.sessionmaker))
        self.assertTrue(await append_execution_event(
            self.users[0], self.convs[0], self.metadata(7, kind="tool_call_finished"),
            sessionmaker=self.sessionmaker))
        self.assertFalse(await append_execution_event(
            self.users[0], self.convs[0], self.metadata(7, kind="run_failed"),
            sessionmaker=self.sessionmaker))
        self.uid = self.users[0]
        url = f"/api/chat/executions/{self.runs[0]}/events"
        first = await self.client.get(url, params={"conversation_id": self.convs[0], "limit": 2})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual([r["seq"] for r in first.json()["events"]], [1, 4])
        self.assertEqual(first.json()["next_after_seq"], 4)
        self.assertTrue(first.json()["has_more"])
        self.assertFalse(first.json()["can_auto_reexecute_tools"])
        self.assertFalse(first.json()["can_replay_model_tokens"])
        self.assertEqual(first.json()["replay_mode"], "durable_metadata_only")
        second = await self.client.get(url, params={
            "conversation_id": self.convs[0], "after_seq": 4, "limit": 2})
        self.assertEqual(second.status_code, 200)
        self.assertEqual([r["seq"] for r in second.json()["events"]], [7, 15])
        self.assertFalse(second.json()["has_more"])
        self.assertNotIn("private", second.text.lower())
        for bad in (
            {"conversation_id": self.convs[0], "after_seq": -1},
            {"conversation_id": self.convs[0], "limit": 101},
        ):
            self.assertEqual((await self.client.get(url, params=bad)).status_code, 422)

    async def test_owner_boundaries_and_unknown_turns(self):
        self.assertFalse(await append_execution_event(
            self.users[1], self.convs[0], self.metadata(1), sessionmaker=self.sessionmaker))
        self.assertFalse(await append_execution_event(
            self.users[0], self.convs[1], self.metadata(1), sessionmaker=self.sessionmaker))
        self.uid = self.users[1]
        protected = f"/api/chat/executions/{self.runs[0]}/events"
        self.assertEqual((await self.client.get(protected, params={
            "conversation_id": self.convs[0]})).status_code, 404)
        self.assertEqual((await self.client.get(protected, params={
            "conversation_id": self.convs[1]})).status_code, 404)

    async def test_journal_callback_ordering_and_no_generated_text_storage(self):
        emitted = []
        stored = []

        async def source():
            yield 'data: {"content":"SECRET_TEXT_DO_NOT_STORE"}\n\n'
            yield 'data: {"type":"tool_call_started","call_id":"safe-step-1","tool":"search_notes","args":{"key":"s"}}\n\n'
            yield 'data: {"type":"tool_call_finished","call_id":"safe-step-1","tool":"search_notes","status":"ok","summary":"PRIVATE"}\n\n'
            yield 'data: [DONE]\n\n'

        async def persist(event):
            ok = await append_execution_event(
                self.users[0], self.convs[0], event, sessionmaker=self.sessionmaker)
            if ok:
                stored.append(event["seq"])

        async for frame in execution_event_stream(
            source(), self.runs[0], on_metadata_event=persist,
        ):
            emitted.append(frame)
            if '"event_id"' in frame and '"type":"tool_call_finished"' in frame.replace(" ", ""):
                self.assertGreaterEqual(len(stored), 3)
        decoded = [json.loads(frame[6:]) for frame in emitted
                   if frame.startswith("data: {") and '"event_id"' in frame]
        self.assertEqual([x["seq"] for x in decoded], list(range(1, len(decoded)+1)))
        async with self.sessionmaker() as db:
            rows = (await db.scalars(select(ChatExecutionEvent).order_by(
                ChatExecutionEvent.seq))).all()
            event_types = [row.type for row in rows]
            self.assertEqual(event_types, [
                "run_started", "phase_started", "tool_call_started",
                "tool_call_finished", "run_completed"])
            self.assertNotIn("SECRET_TEXT_DO_NOT_STORE", json.dumps([
                row.payload for row in rows]))
            self.assertNotIn("PRIVATE", json.dumps([row.payload for row in rows]))

    async def test_metadata_journal_failure_cannot_cancel_main_model_stream(self):
        async def source():
            yield 'data: {"content":"still flowing"}\n\n'
            yield 'data: [DONE]\n\n'

        async def fail(_event):
            raise RuntimeError("journal not available")

        frames = [line async for line in execution_event_stream(
            source(), self.runs[0], on_metadata_event=fail)]
        self.assertTrue(any("still flowing" in line for line in frames))
        self.assertTrue(any("[DONE]" in line for line in frames))


if __name__ == "__main__":
    unittest.main()
