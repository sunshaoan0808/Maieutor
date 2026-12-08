"""Tests for temporary side-thread clarifications, fast distillation, main-context toggle, and Anki conversion."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.anki import AnkiCard
from app.models.chat import ChatConversation, ChatMessage
from app.models.user import User
from app.routers.side_threads import router as side_threads_router
from app.services.side_thread_service import build_side_thread_context_block
import app.main  # noqa: F401


class FakeProvider:
    def __init__(self, responses: list[str], model: str = "fast-mini"):
        self.responses = list(responses)
        self.model = model
        self.calls: list[dict] = []

    async def chat(self, messages, system_prompt="", temperature=0.4):
        self.calls.append({"messages": messages, "system_prompt": system_prompt, "temperature": temperature})
        if not self.responses:
            raise RuntimeError("upstream unavailable")
        return self.responses.pop(0)


class SideThreadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name) / 'side.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        self.app = FastAPI()
        self.app.include_router(side_threads_router, prefix="/api/side-threads")

        async def db_dep():
            async with self.factory() as session:
                yield session

        self.uid = 1
        self.app.dependency_overrides[get_db] = db_dep
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.uid)

        async with self.factory.begin() as db:
            u1 = User(username="learner1", email="l1@example.com", hashed_password="x")
            u2 = User(username="learner2", email="l2@example.com", hashed_password="x")
            db.add_all([u1, u2])
            await db.flush()
            c1 = ChatConversation(user_id=u1.id, title="Transformer 主线")
            c2 = ChatConversation(user_id=u1.id, title="另一段复习对话")
            db.add_all([c1, c2])
            await db.flush()
            self.u1_id, self.u2_id = u1.id, u2.id
            self.c1_id, self.c2_id = c1.id, c2.id

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_full_side_thread_lifecycle_context_toggle_and_idempotent_anki(self):
        self.uid = self.u1_id
        # 1. Create side thread anchored to conversation c1
        created = await self.client.post("/api/side-threads", json={
            "term": "KV Cache",
            "source_excerpt": "解码阶段引入 KV Cache 可以避免重复计算历史 token 的键和值矩阵。",
            "conversation_id": self.c1_id,
            "inject_main_context": True,
        })
        self.assertEqual(created.status_code, 201, created.text)
        tid = created.json()["id"]

        # 2. Ask a quick question inside side thread
        reply_provider = FakeProvider(["KV Cache 就是把前面已经算过的 Key 和 Value 矩阵缓存下来，每生成一个新词时只算新词的 QKV，再和缓存拼接。"])
        with patch("app.services.side_thread_service.AIProviderFactory.create_provider", new=AsyncMock(return_value=reply_provider)):
            asked = await self.client.post(f"/api/side-threads/{tid}/messages", json={
                "question": "KV Cache 到底缓存了什么，为什么能加速？",
            })
        self.assertEqual(asked.status_code, 200, asked.text)
        self.assertEqual(len(asked.json()["messages"]), 2)

        # Verify main chat_messages table remained completely untouched (0 messages)
        async with self.factory() as db:
            main_msg_count = await db.scalar(select(func.count(ChatMessage.id)))
            self.assertEqual(main_msg_count, 0)

        # 3. Settle with fast model JSON distillation -> marks needs_review
        distill_json = json.dumps({
            "confusion_point": "不清楚 KV Cache 缓存的具体张量及加速原因",
            "resolution_summary": "已理清 KV Cache 缓存历史 token 的 K/V 矩阵，解码时免去重复前向计算",
            "review_prompt": "推理阶段 KV Cache 缓存了哪两个矩阵？为什么不缓存 Q？",
            "review_answer": "缓存历史 token 的 Key 和 Value 矩阵；Query 只用于当前步计算注意力，无需给后续步复用。",
            "still_unclear": False,
        }, ensure_ascii=False)
        fast_provider = FakeProvider([distill_json], model="qwen-fast")
        with patch("app.services.side_thread_service.resolve_fast_provider", new=AsyncMock(return_value=(fast_provider, "fast:qwen-fast"))):
            settled = await self.client.post(f"/api/side-threads/{tid}/settle", json={
                "status": "needs_review",
                "inject_main_context": True,
            })
        self.assertEqual(settled.status_code, 200, settled.text)
        body = settled.json()
        self.assertEqual(body["status"], "needs_review")
        self.assertEqual(body["distill_model"], "fast:qwen-fast")
        self.assertIn("KV Cache", body["resolution_summary"])

        # 4. Context block includes concise 1-line note for c1 AND cross-conv blindspot for c2
        async with self.factory() as db:
            c1_ctx = await build_side_thread_context_block(db, self.u1_id, self.c1_id)
            c2_ctx = await build_side_thread_context_block(db, self.u1_id, self.c2_id)
        self.assertIn("本次对话的临时概念澄清", c1_ctx)
        self.assertIn("KV Cache", c1_ctx)
        self.assertIn("近期待巩固的概念盲点", c2_ctx)
        self.assertIn("为什么不缓存 Q", c2_ctx)

        # 5. Turning off inject_main_context removes it from c1 current-thread injection
        patched = await self.client.patch(f"/api/side-threads/{tid}", json={"inject_main_context": False})
        self.assertEqual(patched.status_code, 200)
        async with self.factory() as db:
            c1_ctx_after = await build_side_thread_context_block(db, self.u1_id, self.c1_id)
        self.assertNotIn("本次对话的临时概念澄清", c1_ctx_after)

        # 6. Pending Anki inbox returns this thread before conversion
        pending = await self.client.get("/api/side-threads?pending_anki=true")
        self.assertEqual(pending.status_code, 200)
        self.assertEqual([x["id"] for x in pending.json()["items"]], [tid])

        # 7. Convert to Anki card (idempotent on second call)
        conv1 = await self.client.post(f"/api/side-threads/{tid}/to-anki", json={})
        self.assertEqual(conv1.status_code, 200, conv1.text)
        self.assertTrue(conv1.json()["created"])
        card_id = conv1.json()["card"]["id"]

        conv2 = await self.client.post(f"/api/side-threads/{tid}/to-anki", json={})
        self.assertEqual(conv2.status_code, 200)
        self.assertFalse(conv2.json()["created"])
        self.assertEqual(conv2.json()["card"]["id"], card_id)

        async with self.factory() as db:
            anki_count = await db.scalar(select(func.count(AnkiCard.id)).where(AnkiCard.user_id == self.u1_id))
            self.assertEqual(anki_count, 1)

        # After conversion, pending_anki inbox no longer lists it
        pending_after = await self.client.get("/api/side-threads?pending_anki=true")
        self.assertEqual(pending_after.json()["items"], [])

        # 8. Owner isolation: user 2 cannot touch user 1's side thread
        self.uid = self.u2_id
        for method, url, payload in [
            ("post", f"/api/side-threads/{tid}/messages", {"question": "steal"}),
            ("post", f"/api/side-threads/{tid}/settle", {"status": "resolved"}),
            ("patch", f"/api/side-threads/{tid}", {"status": "dismissed"}),
            ("post", f"/api/side-threads/{tid}/to-anki", {}),
            ("delete", f"/api/side-threads/{tid}", None),
        ]:
            resp = await getattr(self.client, method)(url, json=payload) if payload is not None else await getattr(self.client, method)(url)
            self.assertEqual(resp.status_code, 404)

    async def test_settle_falls_back_to_rules_when_fast_model_unavailable(self):
        self.uid = self.u1_id
        created = await self.client.post("/api/side-threads", json={"term": "FlashAttention"})
        tid = created.json()["id"]
        with patch("app.services.side_thread_service.resolve_fast_provider", new=AsyncMock(return_value=(None, None))):
            settled = await self.client.post(f"/api/side-threads/{tid}/settle", json={"status": "resolved"})
        self.assertEqual(settled.status_code, 200)
        self.assertEqual(settled.json()["distill_model"], "rules_fallback")
        self.assertIn("FlashAttention", settled.json()["review_prompt"])

    async def test_followup_question_reopens_settled_side_thread(self):
        self.uid = self.u1_id
        created = await self.client.post("/api/side-threads", json={"term": "RoPE"})
        tid = created.json()["id"]
        with patch("app.services.side_thread_service.resolve_fast_provider", new=AsyncMock(return_value=(None, None))):
            settled = await self.client.post(f"/api/side-threads/{tid}/settle", json={"status": "resolved"})
        self.assertEqual(settled.status_code, 200)
        self.assertEqual(settled.json()["status"], "resolved")

        reply_provider = FakeProvider(["RoPE 通过旋转矩阵把绝对位置编码转为相对位置依赖。"])
        with patch("app.services.side_thread_service.AIProviderFactory.create_provider", new=AsyncMock(return_value=reply_provider)):
            asked = await self.client.post(f"/api/side-threads/{tid}/messages", json={"question": "为什么能表达相对位置？"})
        self.assertEqual(asked.status_code, 200, asked.text)
        self.assertEqual(asked.json()["status"], "open")
        self.assertEqual(len(asked.json()["messages"]), 2)


if __name__ == "__main__":
    unittest.main()
