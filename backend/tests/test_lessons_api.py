"""M2 lesson page API tests: ownership, lesson pack caching and completion."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from datetime import timedelta

from app.ai.factory import AIProviderFactory
from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.anki import AnkiCard
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.user import User
from app.utils.utc import utc_now_db, utc_today

LESSON_JSON = {
    "objective": "能识别印刷工艺的关键参数。",
    "key_points": ["刮刀角度", "锡膏黏度", "回流曲线"],
    "terms": [
        {"term": "刮刀", "definition": "用于印刷锡膏的金属刀片。", "page": 2},
        {"term": "锡膏", "definition": "焊接用的膏状焊料。", "page": None},
        {"term": "回流", "definition": "加热熔化焊料的工序。", "page": 3},
    ],
    "summary": "本章讲清了印刷与回流的关键控制点。",
    "mental_model": "刮刀角度和压力控制锡膏转移量，黏度与脱模速度决定成型，回流曲线决定焊点可靠性。",
    "quick_checks": [
        {"question": "刮刀角度变小会怎样影响锡膏量？", "answer": "角度越小，开口内停留越久，转移量越多。"},
        {"question": "锡膏黏度偏高会导致什么问题？", "answer": "脱模不良、拉丝，缺陷率上升。"},
        {"question": "回流峰值温度过高有什么风险？", "answer": "热应力过大，可能虚焊或损伤元件。"},
    ],
}


class StubProvider:
    def __init__(self):
        self.model = "stub-model"
        self.calls = 0

    # 与 BaseAIProvider.chat(messages, ...) 及 FailoverAIProvider.chat(**kwargs) 对齐：
    # 参数名必须叫 messages，否则线上 failover 包一层就 TypeError。
    async def chat(self, messages=None, system_prompt=None, **_kwargs):
        self.calls += 1
        return json.dumps(LESSON_JSON, ensure_ascii=False)


class LessonsApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "lessons.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.factory

        async def get_db_override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        async with self.factory.begin() as db:
            owner = User(username="lesson-user", email="lesson@test.local", hashed_password="hash")
            other = User(username="lesson-other", email="lesson-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.user_id = int(owner.id)
            self.other_id = int(other.id)
        self.auth = self.headers(self.user_id)
        self.provider = StubProvider()

    def headers(self, user_id: int) -> dict:
        return {"Authorization": "Bearer " + create_access_token({"sub": str(user_id), "token_version": 0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def create_material(
        self, user_id: int, title: str, chapters: list[tuple[str, int, str]],
    ) -> tuple[int, list[int]]:
        async with self.factory.begin() as db:
            material = Material(user_id=user_id, title=title, content="", file_type="md")
            db.add(material)
            await db.flush()
            chapter_ids = []
            for chapter_title, order_index, content in chapters:
                chapter = Chapter(
                    material_id=material.id,
                    title=chapter_title,
                    order_index=order_index,
                    content=content,
                )
                db.add(chapter)
                await db.flush()
                chapter_ids.append(int(chapter.id))
            return int(material.id), chapter_ids

    async def create_goal(self, material_id: int, current_chapter_id: int | None) -> int:
        async with self.factory.begin() as db:
            goal = Goal(
                user_id=self.user_id,
                material_id=material_id,
                title="SMT 工艺课",
                status="active",
                plan_current_chapter_id=current_chapter_id,
            )
            db.add(goal)
            await db.flush()
            return int(goal.id)

    async def create_task(
        self, goal_id: int, chapter_id: int, *, status: str = "pending",
    ) -> int:
        async with self.factory.begin() as db:
            task = Task(
                goal_id=goal_id,
                title="学习本章",
                status=status,
                chapter_id=chapter_id,
                task_type="learn",
                planned_date=utc_today(),
                estimated_minutes=25,
            )
            db.add(task)
            await db.flush()
            return int(task.id)

    def stub_provider(self):
        async def create_provider(**_kwargs):
            return self.provider

        return patch.object(AIProviderFactory, "create_provider", new=create_provider)

    async def test_get_lesson_returns_progress_and_neighbors(self):
        material_id, chapters = await self.create_material(
            self.user_id,
            "SMT 核心工艺解析",
            [
                ("第 1 章 总论", 0, "总论内容"),
                ("第 2 章 印刷", 1, "[第 1 页]\n印刷内容\n[第 2 页]\n更多内容"),
                ("第 3 章 回流", 2, "回流内容"),
            ],
        )
        await self.create_goal(material_id, chapters[1])

        response = await self.client.get(f"/api/lessons/chapters/{chapters[1]}", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["chapter"]["id"], chapters[1])
        self.assertEqual(payload["chapter"]["page_count"], 2)
        self.assertIsNone(payload["lesson"])
        self.assertEqual(payload["neighbors"]["prev"]["id"], chapters[0])
        self.assertEqual(payload["neighbors"]["next"]["id"], chapters[2])
        self.assertEqual(payload["progress"], {
            "done": 1, "total": 3, "percent": 33, "goal_title": "SMT 工艺课",
            "position": 2,
        })
        self.assertIsNone(payload["latest_attempt_id"])

    async def test_get_lesson_reports_existing_chapter_cards(self):
        material_id, chapters = await self.create_material(
            self.user_id,
            "SMT 核心工艺解析",
            [("第 1 章 总论", 0, "内容"), ("第 2 章 印刷", 1, "内容")],
        )
        async with self.factory.begin() as db:
            db.add_all([
                AnkiCard(
                    user_id=self.user_id, front="a", back="b",
                    tags=f"chapter:{chapters[0]}", due_at=utc_now_db(),
                ),
                AnkiCard(
                    user_id=self.user_id, front="c", back="d",
                    tags=f"复习,chapter:{chapters[0]}", due_at=utc_now_db(),
                ),
                AnkiCard(
                    user_id=self.user_id, front="e", back="f",
                    tags=f"chapter:{chapters[1]}", due_at=utc_now_db(),
                ),
                AnkiCard(
                    user_id=self.other_id, front="g", back="h",
                    tags=f"chapter:{chapters[0]}", due_at=utc_now_db(),
                ),
            ])

        first = await self.client.get(
            f"/api/lessons/chapters/{chapters[0]}", headers=self.auth,
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["existing_cards"], 2)

        second = await self.client.get(
            f"/api/lessons/chapters/{chapters[1]}", headers=self.auth,
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["existing_cards"], 1)

    async def test_cross_user_lesson_is_hidden(self):
        _material_id, chapters = await self.create_material(
            self.other_id, "别人的资料", [("第 1 章", 0, "内容")],
        )
        response = await self.client.get(f"/api/lessons/chapters/{chapters[0]}", headers=self.auth)
        self.assertEqual(response.status_code, 404, response.text)

    async def test_generate_persists_and_caches_lesson_pack(self):
        _material_id, chapters = await self.create_material(
            self.user_id, "SMT 核心工艺解析", [("第 2 章 印刷", 0, "[第 2 页]\n印刷内容")],
        )
        with self.stub_provider():
            first = await self.client.post(
                f"/api/lessons/chapters/{chapters[0]}/generate", headers=self.auth,
            )
            self.assertEqual(first.status_code, 200, first.text)
            self.assertFalse(first.json()["cached"])
            self.assertEqual(first.json()["lesson"]["provider_model"], "stub-model")
            self.assertEqual(self.provider.calls, 1)

            second = await self.client.post(
                f"/api/lessons/chapters/{chapters[0]}/generate", headers=self.auth,
            )
            self.assertEqual(second.status_code, 200, second.text)
            self.assertTrue(second.json()["cached"])
            self.assertEqual(self.provider.calls, 1)

            forced = await self.client.post(
                f"/api/lessons/chapters/{chapters[0]}/generate?force=true", headers=self.auth,
            )
            self.assertEqual(forced.status_code, 200, forced.text)
            self.assertFalse(forced.json()["cached"])
            self.assertEqual(self.provider.calls, 2)

        detail = await self.client.get(f"/api/lessons/chapters/{chapters[0]}", headers=self.auth)
        self.assertEqual(detail.status_code, 200, detail.text)
        lesson = detail.json()["lesson"]
        self.assertEqual(lesson["objective"], LESSON_JSON["objective"])
        self.assertEqual(len(lesson["key_points"]), 3)
        self.assertEqual(len(lesson["terms"]), 3)
        self.assertEqual(lesson["mental_model"], LESSON_JSON["mental_model"])
        self.assertEqual(len(lesson["quick_checks"]), 3)
        self.assertEqual(lesson["quick_checks"][0]["question"], LESSON_JSON["quick_checks"][0]["question"])

    async def test_old_lesson_json_without_new_fields_still_loads(self):
        _material_id, chapters = await self.create_material(
            self.user_id, "SMT 核心工艺解析", [("第 2 章 印刷", 0, "[第 2 页]\n印刷内容")],
        )
        old_lesson = {k: v for k, v in LESSON_JSON.items() if k not in {"mental_model", "quick_checks"}}
        old_lesson.update(generated_at=utc_now_db().isoformat(), provider_model="old-model")
        async with self.factory.begin() as db:
            chapter = await db.get(Chapter, chapters[0])
            chapter.lesson_json = old_lesson
        response = await self.client.get(f"/api/lessons/chapters/{chapters[0]}", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        lesson = response.json()["lesson"]
        self.assertIsNone(lesson["mental_model"])
        self.assertEqual(lesson["quick_checks"], [])

    async def test_complete_advances_progress_and_completes_today_tasks(self):
        material_id, chapters = await self.create_material(
            self.user_id,
            "SMT 核心工艺解析",
            [("第 1 章 总论", 0, "内容"), ("第 2 章 印刷", 1, "内容"), ("第 3 章 回流", 2, "内容")],
        )
        goal_id = await self.create_goal(material_id, chapters[0])
        task_a = await self.create_task(goal_id, chapters[0])
        task_b = await self.create_task(goal_id, chapters[0])
        done_task = await self.create_task(goal_id, chapters[0], status="completed")

        response = await self.client.post(
            f"/api/lessons/chapters/{chapters[0]}/complete", headers=self.auth,
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["next_chapter"]["id"], chapters[1])
        self.assertEqual(sorted(payload["completed_task_ids"]), [task_a, task_b])
        self.assertEqual(payload["progress"], {
            "done": 1, "total": 3, "percent": 33, "goal_title": "SMT 工艺课",
            "position": 1,
        })

        async with self.factory.begin() as db:
            goal = await db.get(Goal, goal_id)
            self.assertEqual(goal.plan_current_chapter_id, chapters[1])
            statuses = [
                (await db.get(Task, task_id)).status for task_id in (task_a, task_b, done_task)
            ]
            self.assertEqual(statuses, ["completed", "completed", "completed"])

        repeat = await self.client.post(
            f"/api/lessons/chapters/{chapters[0]}/complete", headers=self.auth,
        )
        self.assertEqual(repeat.status_code, 200, repeat.text)
        self.assertEqual(repeat.json()["completed_task_ids"], [])
        self.assertEqual(repeat.json()["next_chapter"]["id"], chapters[1])
        self.assertEqual(repeat.json()["progress"]["done"], 1)

    async def test_complete_settles_overdue_and_in_progress_tasks_for_chapter(self):
        material_id, chapters = await self.create_material(
            self.user_id,
            "SMT 核心工艺解析",
            [("第 1 章 总论", 0, "内容"), ("第 2 章 印刷", 1, "内容"), ("第 3 章 回流", 2, "内容")],
        )
        goal_id = await self.create_goal(material_id, chapters[0])
        today_task = await self.create_task(goal_id, chapters[0])
        async with self.factory.begin() as db:
            overdue_task = Task(
                goal_id=goal_id,
                title="逾期未完成的学习任务",
                status="in_progress",
                chapter_id=chapters[0],
                task_type="learn",
                planned_date=utc_today() - timedelta(days=3),
                estimated_minutes=25,
            )
            db.add(overdue_task)
            await db.flush()
            overdue_id = int(overdue_task.id)

        response = await self.client.post(
            f"/api/lessons/chapters/{chapters[0]}/complete", headers=self.auth,
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(sorted(payload["completed_task_ids"]), sorted([today_task, overdue_id]))
        self.assertEqual(payload["next_chapter"]["id"], chapters[1])
        self.assertEqual(payload["progress"]["done"], 1)

        async with self.factory.begin() as db:
            goal = await db.get(Goal, goal_id)
            self.assertEqual(goal.plan_current_chapter_id, chapters[1])
            for task_id in (today_task, overdue_id):
                task = await db.get(Task, task_id)
                self.assertEqual(task.status, "completed")
                self.assertIsNotNone(task.completed_at)

    async def test_complete_old_chapter_settles_its_tasks_without_rewinding_goal(self):
        material_id, chapters = await self.create_material(
            self.user_id,
            "SMT 核心工艺解析",
            [("第 1 章 总论", 0, "内容"), ("第 2 章 印刷", 1, "内容"), ("第 3 章 回流", 2, "内容")],
        )
        goal_id = await self.create_goal(material_id, chapters[1])
        old_task = await self.create_task(goal_id, chapters[0], status="in_progress")

        response = await self.client.post(
            f"/api/lessons/chapters/{chapters[0]}/complete", headers=self.auth,
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["completed_task_ids"], [old_task])
        self.assertEqual(payload["next_chapter"]["id"], chapters[1])
        self.assertEqual(payload["progress"]["done"], 1)

        async with self.factory.begin() as db:
            goal = await db.get(Goal, goal_id)
            self.assertEqual(goal.plan_current_chapter_id, chapters[1])
            self.assertEqual((await db.get(Task, old_task)).status, "completed")

    async def test_complete_last_chapter_marks_goal_completed(self):
        material_id, chapters = await self.create_material(
            self.user_id, "SMT 核心工艺解析", [("第 1 章", 0, "内容")],
        )
        goal_id = await self.create_goal(material_id, chapters[0])

        response = await self.client.post(
            f"/api/lessons/chapters/{chapters[0]}/complete", headers=self.auth,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["next_chapter"])
        self.assertEqual(response.json()["progress"], {
            "done": 1, "total": 1, "percent": 100, "goal_title": "SMT 工艺课",
            "position": 1,
        })
        async with self.factory.begin() as db:
            goal = await db.get(Goal, goal_id)
            self.assertEqual(goal.plan_current_chapter_id, chapters[0])
            self.assertEqual(goal.status, "completed")


if __name__ == "__main__":
    unittest.main()
