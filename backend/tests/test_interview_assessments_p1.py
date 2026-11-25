"""Isolated P1 interview history / remediation ownership and idempotency regressions."""
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.goal import Goal, Task
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.routers.interview_assessments import router, _parse_answers
import app.main  # noqa: F401, all model tables


class InterviewRemediationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'p1.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/learning")

        async def override_db():
            async with self.factory() as db:
                yield db

        self.app.dependency_overrides[get_db] = override_db
        self.user_id = 0
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.user_id)
        async with self.factory.begin() as db:
            users = [
                User(username="p1a", email="p1a@test.invalid", hashed_password="x"),
                User(username="p1b", email="p1b@test.invalid", hashed_password="x"),
            ]
            db.add_all(users)
            await db.flush()
            self.owners = [u.id for u in users]
            goals = [Goal(user_id=u.id, title="Test") for u in users]
            db.add_all(goals)
            await db.flush()
            tasks = [Task(goal_id=g.id, title="Interview", status="in_progress") for g in goals]
            db.add_all(tasks)
            await db.flush()
            self.tasks = [t.id for t in tasks]
            rows = [
                OutputEvaluation(user_id=u.id, task_id=t.id, rubric="[面试式知识检测 v1] rubric",
                    output_text=("【面试式学习检测】题号：A01\n【主问题】为何？\n"
                                 "【本人回答（主问题）】原理\n【情景追问】失败怎么办？\n"
                                 "【本人回答（追问）】重试\n【提示使用情况】本人声明未使用提示"),
                    score=68, verdict="需改进", passed=False, completed_task=False,
                    strengths=json.dumps(["说出原理"]), gaps=json.dumps(["缺少异常处理"]),
                    next_actions=json.dumps(["分析失败路径", "增加最小复现实验"]))
                for u, t in zip(users, tasks)
            ]
            db.add_all(rows)
            await db.flush()
            self.evals = [r.id for r in rows]
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_list_requires_owner_and_parses_answers(self):
        self.user_id = self.owners[0]
        result = await self.client.get("/api/learning/interview-attempts", params={"task_id": self.tasks[0]})
        self.assertEqual(result.status_code, 200, result.text)
        attempt = result.json()["attempts"][0]
        self.assertEqual(attempt["question_id"], "A01")
        self.assertEqual(attempt["primary_answer"], "原理")
        self.assertFalse(attempt["engineering_mastery_verified"])
        self.assertFalse(attempt["hint_used"])
        blocked = await self.client.get("/api/learning/interview-attempts", params={"task_id": self.tasks[1]})
        self.assertEqual(blocked.status_code, 404)

    async def test_remediation_requires_confirm_and_is_idempotent(self):
        self.user_id = self.owners[0]
        url = f"/api/learning/interview-attempts/{self.evals[0]}/remediation"
        body = {"actions": ["分析失败路径"], "due_date": (date.today()+timedelta(days=2)).isoformat(), "confirm": True}
        no = await self.client.post(url, json={**body, "confirm": False})
        self.assertEqual(no.status_code, 400)
        forged = await self.client.post(url, json={**body, "actions": ["凭空生成计划"]})
        self.assertEqual(forged.status_code, 422)
        wrong_user = await self.client.post(f"/api/learning/interview-attempts/{self.evals[1]}/remediation", json=body)
        self.assertEqual(wrong_user.status_code, 404)
        yes = await self.client.post(url, json=body)
        self.assertEqual(yes.status_code, 200, yes.text)
        repeat = await self.client.post(url, json=body)
        self.assertEqual(repeat.status_code, 200, repeat.text)
        conflicting = await self.client.post(url, json={**body, "actions": ["增加最小复现实验"]})
        self.assertEqual(conflicting.status_code, 409)
        async with self.factory() as db:
            evaluation = await db.get(OutputEvaluation, self.evals[0])
            task = await db.get(Task, self.tasks[0])
            self.assertEqual(task.status, "in_progress")
            self.assertFalse(evaluation.completed_task)
            self.assertEqual(evaluation.assessment_meta["interview_remediation"]["status"], "confirmed")

    async def test_dates_and_non_interview_guard(self):
        self.user_id = self.owners[0]
        url = f"/api/learning/interview-attempts/{self.evals[0]}/remediation"
        invalid = await self.client.post(url, json={
            "actions": ["分析失败路径"], "due_date": date.today().isoformat(), "confirm": True})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(_parse_answers("not structured")["primary_answer"], "")
