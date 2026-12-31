"""M1 course aggregation and next-action API tests."""
from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.question import ReviewSchedule
from app.models.user import User
from app.utils.utc import utc_now_db, utc_today


class CoursesApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "courses.db")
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
            owner = User(username="courses-user", email="courses@test.local", hashed_password="hash")
            other = User(username="courses-other", email="courses-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.user_id = int(owner.id)
            self.other_id = int(other.id)
        self.auth = self.headers(self.user_id)

    def headers(self, user_id: int) -> dict:
        return {"Authorization": "Bearer " + create_access_token({"sub": str(user_id), "token_version": 0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def create_material(
        self,
        user_id: int,
        title: str,
        chapters: list[tuple[str, int, str]] | None = None,
        *,
        content: str = "",
    ) -> tuple[int, list[int]]:
        async with self.factory.begin() as db:
            material = Material(user_id=user_id, title=title, content=content, file_type="md")
            db.add(material)
            await db.flush()
            chapter_ids = []
            for chapter_title, order_index, content in (chapters or []):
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

    async def create_goal(
        self,
        user_id: int,
        title: str,
        material_id: int | None,
        *,
        status: str = "active",
        current_chapter_id: int | None = None,
    ) -> int:
        async with self.factory.begin() as db:
            goal = Goal(
                user_id=user_id,
                material_id=material_id,
                title=title,
                status=status,
                plan_current_chapter_id=current_chapter_id,
            )
            db.add(goal)
            await db.flush()
            return int(goal.id)

    async def create_task(
        self,
        goal_id: int,
        title: str,
        *,
        status: str = "pending",
        chapter_id: int | None = None,
        task_type: str = "learn",
        planned_date=None,
    ) -> int:
        async with self.factory.begin() as db:
            task = Task(
                goal_id=goal_id,
                title=title,
                status=status,
                chapter_id=chapter_id,
                task_type=task_type,
                planned_date=planned_date or utc_today(),
                estimated_minutes=25,
            )
            db.add(task)
            await db.flush()
            return int(task.id)

    async def test_courses_returns_progress_next_chapter_and_primary(self):
        material_id, chapter_ids = await self.create_material(
            self.user_id,
            "SMT 核心工艺解析",
            [
                ("第 1 章 总论", 2, "总论" * 30),
                ("第 2 章 材料", 0, "材料" * 30),
                ("第 3 章 印刷工艺", 1, "字" * 2200),
            ],
        )
        # Order by order_index is [1]=材料, [2]=印刷工艺, [0]=总论; current is 印刷工艺.
        current_chapter_id = chapter_ids[2]
        goal_id = await self.create_goal(
            self.user_id, "SMT 核心工艺解析", material_id, current_chapter_id=current_chapter_id,
        )
        await self.create_task(goal_id, "读印刷工艺", chapter_id=current_chapter_id)
        await self.create_task(goal_id, "练印刷工艺", chapter_id=current_chapter_id, task_type="practice")
        await self.create_task(goal_id, "已完成任务", chapter_id=current_chapter_id, status="completed")
        async with self.factory.begin() as db:
            db.add(LearningEvent(user_id=self.user_id, event_type="study_start", goal_id=goal_id))

        response = await self.client.get("/api/courses", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["primary_goal_id"], goal_id)
        self.assertEqual(len(payload["courses"]), 1)
        course = payload["courses"][0]
        self.assertEqual(course["goal_id"], goal_id)
        self.assertEqual(course["material_title"], "SMT 核心工艺解析")
        self.assertEqual(course["progress"], {"done": 1, "total": 3, "percent": 33})
        self.assertEqual(course["current_chapter"]["id"], current_chapter_id)
        self.assertEqual(course["next_chapter"]["id"], current_chapter_id)
        self.assertEqual(course["next_chapter"]["est_minutes"], 10)
        self.assertEqual(course["today_task_count"], 2)

    async def test_courses_ignores_other_users_goals(self):
        own_material, own_chapters = await self.create_material(
            self.user_id, "自己的资料", [("第 1 章", 0, "内容" * 10)],
        )
        other_material, other_chapters = await self.create_material(
            self.other_id, "别人的资料", [("别人的第 1 章", 0, "内容" * 10)],
        )
        own_goal = await self.create_goal(
            self.user_id, "自己的课程", own_material, current_chapter_id=own_chapters[0],
        )
        await self.create_goal(
            self.other_id, "别人的课程", other_material, current_chapter_id=other_chapters[0],
        )

        response = await self.client.get("/api/courses", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual([course["goal_id"] for course in payload["courses"]], [own_goal])
        self.assertEqual(payload["primary_goal_id"], own_goal)
        self.assertNotIn("别人的资料", response.text)

    async def test_courses_without_chapters_returns_zero_percent(self):
        material_id, _ = await self.create_material(self.user_id, "空资料", [])
        goal_id = await self.create_goal(self.user_id, "空课程", material_id)

        response = await self.client.get("/api/courses", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        course = response.json()["courses"][0]
        self.assertEqual(course["goal_id"], goal_id)
        self.assertEqual(course["progress"], {"done": 0, "total": 0, "percent": 0})
        self.assertIsNone(course["current_chapter"])
        self.assertIsNone(course["next_chapter"])

    async def test_next_action_continues_unfinished_lesson(self):
        material_id, chapter_ids = await self.create_material(
            self.user_id, "课程资料", [("第 1 章", 0, "内容" * 10), ("第 4 章 印刷工艺", 1, "字" * 5500)],
        )
        goal_id = await self.create_goal(
            self.user_id, "课程", material_id, current_chapter_id=chapter_ids[1],
        )

        response = await self.client.get("/api/next-action", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        action = response.json()
        primary_resp = await self.client.get("/api/today/primary-action", headers=self.auth)
        self.assertEqual(primary_resp.status_code, 200, primary_resp.text)
        primary = primary_resp.json()["primary_action"]
        self.assertIn(action["kind"], ("lesson", "task"))
        self.assertEqual(primary["route"], f"/lesson/{goal_id}/{chapter_ids[1]}")
        self.assertEqual(action["target"], primary["route"])
        self.assertEqual(action["title"], primary["title"])
        self.assertEqual(action["reason"], "今日主行动")

    async def test_next_action_prefers_unfinished_today_task(self):
        material_id, chapter_ids = await self.create_material(
            self.user_id, "课程资料", [("第 1 章", 0, "内容" * 10)],
        )
        goal_id = await self.create_goal(self.user_id, "课程", material_id)
        await self.create_task(
            goal_id, "读第 1 章", task_type="learn", chapter_id=chapter_ids[0],
        )

        response = await self.client.get("/api/next-action", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        action = response.json()
        primary_resp = await self.client.get("/api/today/primary-action", headers=self.auth)
        self.assertEqual(primary_resp.status_code, 200, primary_resp.text)
        primary = primary_resp.json()["primary_action"]
        self.assertIn(action["kind"], ("task", "lesson"))
        self.assertEqual(action["target"], f"/lesson/{goal_id}/{chapter_ids[0]}")
        self.assertEqual(action["target"], primary["route"])
        self.assertEqual(action["title"], primary["title"])
        self.assertEqual(action["reason"], "今日主行动")

    async def test_next_action_clears_review_backlog_above_threshold(self):
        chapter_titles = [f"复习章节 {i + 1}" for i in range(9)]
        material_id, chapter_ids = await self.create_material(
            self.user_id, "课程资料", [(t, i, "内容" * 10) for i, t in enumerate(chapter_titles)],
        )
        await self.create_goal(self.user_id, "课程", material_id)
        now = utc_now_db()
        async with self.factory.begin() as db:
            for chapter_id in chapter_ids:
                db.add(ReviewSchedule(
                    user_id=self.user_id,
                    item_type="chapter",
                    item_id=chapter_id,
                    scheduled_date=now - timedelta(minutes=1),
                    status="pending",
                    is_archived=False,
                ))

        primary_resp = await self.client.get("/api/today/primary-action", headers=self.auth)
        self.assertEqual(primary_resp.status_code, 200, primary_resp.text)
        primary = primary_resp.json()["primary_action"]
        self.assertTrue(primary["route"].startswith("/review"), primary)

        response = await self.client.get("/api/next-action", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        action = response.json()
        self.assertEqual(action["kind"], "review")
        self.assertEqual(action["target"], primary["route"])
        self.assertEqual(action["title"], primary["title"])
        self.assertEqual(action["reason"], "今日主行动")

    async def test_next_action_reports_done_when_today_is_clear(self):
        material_id, chapter_ids = await self.create_material(
            self.user_id, "课程资料", [("第 1 章", 0, "内容" * 10)],
        )
        goal_id = await self.create_goal(self.user_id, "课程", material_id)
        await self.create_task(
            goal_id, "读完第 1 章", status="completed", chapter_id=chapter_ids[0],
        )

        primary_resp = await self.client.get("/api/today/primary-action", headers=self.auth)
        primary = (primary_resp.json().get("primary_action") if primary_resp.status_code == 200 else None)
        response = await self.client.get("/api/next-action", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        action = response.json()
        if primary:
            self.assertEqual(action["target"], primary["route"])
            self.assertEqual(action["title"], primary["title"])
            self.assertEqual(action["reason"], "今日主行动")
        else:
            self.assertEqual(action["kind"], "done")
            self.assertEqual(action["target"], "/coach")

    async def test_course_health_and_repair_rebuild_oversized_lesson(self):
        source = "第 1 章 印刷工艺\n" + "甲" * 8000
        material_id, chapter_ids = await self.create_material(
            self.user_id,
            "SMT 核心工艺解析",
            [("第 1 章 印刷工艺", 0, "甲" * 8000)],
            content=source,
        )
        goal_id = await self.create_goal(
            self.user_id, "SMT 核心工艺解析", material_id,
            current_chapter_id=chapter_ids[0],
        )
        async with self.factory.begin() as db:
            goal = await db.get(Goal, goal_id)
            goal.course_outcomes = [{"text": "旧目标", "lesson_ids": [chapter_ids[0]]}]

        health_response = await self.client.get(f"/api/courses/{goal_id}/health", headers=self.auth)
        self.assertEqual(health_response.status_code, 200, health_response.text)
        health = health_response.json()
        self.assertEqual(health["status"], "block")
        self.assertTrue(health["repairable"])
        self.assertTrue(health["has_outcomes"])
        self.assertIn("oversized_lessons", [issue["code"] for issue in health["issues"]])

        blocked = await self.client.post(f"/api/courses/{goal_id}/outcomes/generate", headers=self.auth)
        self.assertEqual(blocked.status_code, 409, blocked.text)

        repair_response = await self.client.post(
            f"/api/courses/{goal_id}/curriculum/repair", headers=self.auth,
        )
        self.assertEqual(repair_response.status_code, 200, repair_response.text)
        repair = repair_response.json()
        self.assertTrue(repair["changed"])
        self.assertNotEqual(repair["after"]["status"], "block")
        self.assertEqual(
            [i for i in repair["after"]["issues"] if i["severity"] == "block"], [],
        )
        self.assertEqual(repair["lessons"]["count"], 2)
        self.assertLessEqual(repair["lessons"]["max_chars"], 6000)
        self.assertTrue(repair["outcomes_cleared"])

        async with self.factory() as db:
            chapters = (await db.execute(
                select(Chapter).where(Chapter.material_id == material_id).order_by(Chapter.order_index)
            )).scalars().all()
            self.assertEqual(len(chapters), 2)
            self.assertEqual(int(chapters[0].id), chapter_ids[0])
            self.assertTrue(all(chapter.parent_id is None for chapter in chapters))

    async def test_course_outcomes_generate_persists_and_is_visible_in_health(self):
        material_id, chapter_ids = await self.create_material(
            self.user_id, "课程资料", [("第 1 章 工艺", 0, "字" * 4000)],
            content="第 1 章 工艺\n" + "字" * 4000,
        )
        goal_id = await self.create_goal(self.user_id, "课程", material_id)
        outcomes = [{"text": "能解释印刷工艺关键参数", "lesson_ids": [chapter_ids[0]]}]

        with patch(
            "app.routers.courses.AIProviderFactory.create_provider",
            new=AsyncMock(return_value=object()),
        ), patch(
            "app.routers.courses.close_provider_safely",
            new=AsyncMock(),
        ), patch(
            "app.services.course_outcomes.generate_course_outcomes",
            new=AsyncMock(return_value=outcomes),
        ):
            response = await self.client.post(
                f"/api/courses/{goal_id}/outcomes/generate", headers=self.auth,
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["outcomes"], outcomes)

        health_response = await self.client.get(f"/api/courses/{goal_id}/health", headers=self.auth)
        self.assertEqual(health_response.status_code, 200, health_response.text)
        health = health_response.json()
        self.assertTrue(health["has_outcomes"])
        self.assertEqual(health["outcomes"], outcomes)

    async def test_course_health_hides_other_users_course(self):
        material_id, _ = await self.create_material(
            self.other_id, "别人的资料", [("第 1 章", 0, "内容" * 10)],
        )
        goal_id = await self.create_goal(self.other_id, "别人的课程", material_id)

        response = await self.client.get(f"/api/courses/{goal_id}/health", headers=self.auth)
        self.assertEqual(response.status_code, 404)

        repair_response = await self.client.post(
            f"/api/courses/{goal_id}/curriculum/repair", headers=self.auth,
        )
        self.assertEqual(repair_response.status_code, 404)

    async def test_next_action_suggests_first_course_when_none_exist(self):
        response = await self.client.get("/api/next-action", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        action = response.json()
        self.assertEqual(action["kind"], "create_course")
        self.assertEqual(action["target"], "/materials")


if __name__ == "__main__":
    unittest.main()
