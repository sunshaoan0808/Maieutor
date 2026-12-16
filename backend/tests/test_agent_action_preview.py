"""Replay ordinary Agent confirmations against disposable SQLite and a changing planner."""
import asyncio
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.agent import AgentActionConfirmation, AgentExecutionLog
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.user import User
from app.routers.agent import router
from app.services.agent_service import execute_agent_write_draft
from app.utils.utc import utc_now_db


def _advice(title):
    return json.dumps({"next_actions": [{
        "id": "llm_action_1", "title": title, "action_type": "practice", "reason": f"说明：{title}",
        "route": "/plans", "estimated_minutes": 23,
    }]})


class ActionPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = create_async_engine(f"sqlite+aiosqlite:///{Path(folder.name) / 'agent.db'}")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with self.sessions.begin() as db:
            db.add_all([User(id=i, username=f"user{i}", email=f"{i}@test.invalid", hashed_password="-") for i in (1, 2)])
            db.add(Goal(id=10, user_id=1, title="线性代数", status="active"))

        async def session():
            async with self.sessions() as db:
                yield db  # Only the real route commits the receipt, task and learning events.

        def user(request: Request):
            return User(id=int(request.headers.get("test-user", "1")))

        app = FastAPI()
        app.include_router(router, prefix="/agent")
        app.dependency_overrides.update({get_db: session, get_current_user: user})
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver/agent/")
        self.addAsyncCleanup(self.client.aclose)
        provider = AsyncMock()
        provider.chat.side_effect = [_advice("预览版本"), _advice("同 ID 新版")]
        self.chat = provider.chat
        factory = patch("app.ai.factory.AIProviderFactory.create_provider", new=AsyncMock(return_value=provider))
        factory.start()
        self.addCleanup(factory.stop)

    async def test_brief_and_confirmation_use_the_same_snapshot_even_after_another_preview(self):
        async def prepare():
            brief = await self.client.get("brief?use_llm=true")
            self.assertEqual(brief.status_code, 200, brief.text)
            action = brief.json()["next_actions"][0]
            token = action["preview_id"]
            premature = await self.client.post("actions/llm_action_1/execute", json={"preview_id": token})
            self.assertEqual(premature.status_code, 409)
            res = await self.client.get("actions/llm_action_1/draft", params={"use_llm": True, "preview_id": token})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["preview_id"], token)
            return res.json()

        first, second = await prepare(), await prepare()
        self.assertNotEqual(first["preview_id"], second["preview_id"])
        url = "actions/llm_action_1/execute?use_llm=true"
        self.assertEqual((await self.client.post(url)).status_code, 409)
        body = {"preview_id": first["preview_id"]}
        self.assertEqual((await self.client.post(url, json={**body, "draft": second["draft"]})).status_code, 422)
        self.assertEqual((await self.client.post(url, json=body, headers={"test-user": "2"})).status_code, 404)
        self.assertEqual((await self.client.post("actions/llm_action_2/execute", json=body)).status_code, 404)
        responses = await asyncio.gather(*(self.client.post(url, json=body) for _ in range(2)))
        for res in responses:
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["draft"], first["draft"])
            self.assertEqual(res.json()["action"], first["action"])
        self.assertEqual(sorted(r.json()["idempotent"] for r in responses), [False, True])
        async with self.sessions.begin() as db:
            task = (await db.scalars(select(Task))).one()
            self.assertEqual((task.goal_id, task.title, task.description, task.estimated_minutes, task.task_type),
                             (10, "预览版本", "说明：预览版本", 23, "practice"))
            self.assertEqual({r.json()["created_task"]["id"] for r in responses}, {task.id})
            self.assertEqual(await db.scalar(select(func.count()).select_from(AgentExecutionLog).where(
                AgentExecutionLog.agent == "feedback")), 1)
            self.assertCountEqual((await db.scalars(select(LearningEvent.event_type))).all(),
                                  ["task.created", "agent.action_feedback"])
            (await db.get(Goal, 10)).status = "paused"
        replay = await self.client.post(url, json=body)
        self.assertTrue(replay.json()["idempotent"])
        self.assertEqual((await self.client.post(url, json={"preview_id": second["preview_id"]})).status_code, 409)
        self.assertEqual(self.chat.await_count, 2)

    async def test_legacy_planner_needs_an_unambiguous_preview_and_recovers_lost_reply(self):
        url = "actions/llm_action_1/execute?use_llm=true"
        self.assertEqual((await self.client.post(url)).status_code, 409)
        preview = await self.client.get("actions/llm_action_1/draft?use_llm=true")
        retry = await self.client.get("actions/llm_action_1/draft?use_llm=true")
        self.assertEqual(retry.json(), preview.json())
        created = await self.client.post(url)
        self.assertEqual(created.json()["draft"], preview.json()["draft"])
        self.assertEqual(created.json()["status"], "created")
        replay = await self.client.post(url)
        self.assertEqual(replay.json(), {**created.json(), "idempotent": True})
        self.assertEqual(self.chat.await_count, 1)

    async def test_expired_or_changed_goal_is_not_replanned_or_written(self):
        action = "actions/make_today_minimum_plan"
        res = await self.client.post(f"goal-context/{action}/draft", json={})
        token = res.json()["preview_id"]
        async with self.sessions.begin() as db:
            (await db.get(AgentActionConfirmation, token)).created_at = utc_now_db() - timedelta(hours=1)
        self.assertEqual((await self.client.post(f"{action}/execute", json={"preview_id": token})).status_code, 409)
        self.assertEqual((await self.client.post(f"{action}/execute")).status_code, 409)
        refreshed = (await self.client.get(f"{action}/draft")).json()["preview_id"]
        async with self.sessions.begin() as db:
            (await db.get(Goal, 10)).title = "手动更名"
        self.assertEqual((await self.client.post(f"{action}/execute", json={"preview_id": refreshed})).status_code, 409)
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(Task)))
            self.assertIsNone(await db.scalar(select(LearningEvent)))
        self.chat.assert_not_awaited()

    async def test_existing_task_does_not_receive_a_second_creation_event(self):
        draft = (await self.client.get("actions/llm_action_1/draft?use_llm=true")).json()
        async with self.sessions.begin() as db:
            db.add(Task(goal_id=10, title="预览版本", status="completed",
                        planned_date=date.fromisoformat(draft["draft"]["planned_date"])))
        result = await self.client.post("actions/llm_action_1/execute", json={"preview_id": draft["preview_id"]})
        self.assertEqual(result.json()["status"], "skipped_duplicate")
        self.assertIsNone(result.json()["created_task"])
        async with self.sessions() as db:
            self.assertEqual((await db.scalars(select(Task))).one().status, "completed")
            self.assertIsNone(await db.scalar(select(LearningEvent).where(LearningEvent.event_type == "task.created")))

    async def test_event_failure_rolls_back_the_receipt_and_task_together(self):
        draft = (await self.client.get("actions/llm_action_1/draft?use_llm=true")).json()
        body = {"preview_id": draft["preview_id"]}
        url = "actions/llm_action_1/execute"
        with patch("app.routers.agent.record_learning_event", side_effect=ValueError("模拟写入失败")):
            self.assertEqual((await self.client.post(url, json=body)).status_code, 400)
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(Task)))
            self.assertEqual((await db.get(AgentActionConfirmation, draft["preview_id"])).status, "prepared")
        retry = await self.client.post(url, json=body)
        self.assertEqual(retry.json()["status"], "created")
        self.assertFalse(retry.json()["idempotent"])
        self.assertEqual(self.chat.await_count, 1)

    async def test_empty_daily_write_is_not_a_successful_duplicate(self):
        async with self.sessions() as db:
            with self.assertRaisesRegex(ValueError, "有效的待办"):
                await execute_agent_write_draft(db, 1, "add_daily_plan_items", {
                    "items": [{"title": {}}, {"title": "<!-- task:10:v1 -->"}, {"title": "..."}],
                })
            self.assertIsNone(await db.scalar(select(Task)))

    async def test_user_day_rollover_expires_even_a_recent_preview(self):
        draft = (await self.client.get("actions/llm_action_1/draft?use_llm=true")).json()
        tomorrow = date.fromisoformat(draft["draft"]["planned_date"]) + timedelta(days=1)
        with patch("app.services.agent_action_preview.user_today", return_value=tomorrow):
            res = await self.client.post("actions/llm_action_1/execute", json={"preview_id": draft["preview_id"]})
            self.assertEqual(res.status_code, 409)
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(Task)))

    async def test_draft_marks_high_confidence_auto_apply_and_already_applied(self):
        min_draft = (await self.client.get("actions/make_today_minimum_plan/draft")).json()
        self.assertTrue(min_draft["requires_confirmation"])
        self.assertTrue(min_draft["auto_apply_recommended"])
        self.assertFalse(min_draft["already_applied"])

        llm_draft = (await self.client.get("actions/llm_action_1/draft?use_llm=true")).json()
        self.assertFalse(llm_draft["auto_apply_recommended"])
        self.assertFalse(llm_draft["already_applied"])

        await self.client.post(
            "actions/make_today_minimum_plan/execute",
            json={"preview_id": min_draft["preview_id"]},
        )
        after_draft = (
            await self.client.get(
                "actions/make_today_minimum_plan/draft",
                params={"preview_id": min_draft["preview_id"]},
            )
        ).json()
        self.assertTrue(after_draft["already_applied"])
        self.assertFalse(after_draft["auto_apply_recommended"])
