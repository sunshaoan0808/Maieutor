"""20261227: next-action/primary-action consistency, review summary dedup, dashboard cards."""
from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.anki import AnkiCard
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.user import User
from app.utils.utc import utc_now_db, utc_today


class ActionReviewConsistencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "consistency.db")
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
            owner = User(username="consistency-user", email="consistency@test.local", hashed_password="hash")
            db.add(owner)
            await db.flush()
            self.user_id = int(owner.id)
        self.auth = self.headers(self.user_id)

    def headers(self, user_id: int) -> dict:
        return {"Authorization": "Bearer " + create_access_token({"sub": str(user_id), "token_version": 0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def create_material_and_goal(self):
        async with self.factory.begin() as db:
            material = Material(user_id=self.user_id, title="课程资料", content="内容", file_type="md")
            db.add(material)
            await db.flush()
            chapter = Chapter(
                material_id=material.id, title="第 1 章", order_index=0, content="内容" * 10,
            )
            db.add(chapter)
            await db.flush()
            goal = Goal(
                user_id=self.user_id, material_id=material.id, title="课程", status="active",
            )
            db.add(goal)
            await db.flush()
            return int(material.id), int(chapter.id), int(goal.id)

    async def test_next_action_matches_primary_action_for_task_chapter(self):
        _material_id, chapter_id, goal_id = await self.create_material_and_goal()
        async with self.factory.begin() as db:
            db.add(Task(
                goal_id=goal_id,
                title="读第 1 章",
                status="pending",
                task_type="learn",
                chapter_id=chapter_id,
                planned_date=utc_today(),
                estimated_minutes=25,
            ))

        primary_resp = await self.client.get("/api/today/primary-action", headers=self.auth)
        self.assertEqual(primary_resp.status_code, 200, primary_resp.text)
        primary = primary_resp.json()["primary_action"]
        self.assertEqual(primary["route"], f"/lesson/{goal_id}/{chapter_id}")

        next_resp = await self.client.get("/api/next-action", headers=self.auth)
        self.assertEqual(next_resp.status_code, 200, next_resp.text)
        action = next_resp.json()
        self.assertEqual(action["target"], primary["route"])
        self.assertEqual(action["kind"], "lesson")
        self.assertEqual(action["title"], primary["title"])
        self.assertEqual(action["reason"], "今日主行动")

    async def test_primary_action_skips_stale_tasks_behind_goal_frontier(self):
        """A stale in_progress task must not send the lesson CTA back to an old chapter."""
        async with self.factory.begin() as db:
            material = Material(user_id=self.user_id, title="进度课程", content="内容", file_type="md")
            db.add(material)
            await db.flush()
            chapters = []
            for index in range(3):
                chapter = Chapter(
                    material_id=material.id, title=f"第 {index + 1} 章",
                    order_index=index, content="内容" * 10,
                )
                db.add(chapter)
                await db.flush()
                chapters.append(int(chapter.id))
            goal = Goal(
                user_id=self.user_id, material_id=material.id, title="系统学习",
                status="active", plan_current_chapter_id=chapters[2],
            )
            db.add(goal)
            await db.flush()
            stale = Task(
                goal_id=goal.id, title="学第 1 章（旧任务）", status="in_progress",
                task_type="learn", chapter_id=chapters[0],
                planned_date=utc_today() - timedelta(days=10), estimated_minutes=25,
            )
            frontier = Task(
                goal_id=goal.id, title="学第 3 章", status="pending",
                task_type="learn", chapter_id=chapters[2],
                planned_date=utc_today() - timedelta(days=1), estimated_minutes=25,
            )
            chapterless = Task(
                goal_id=goal.id, title="旧的最小行动", status="pending",
                task_type="practice", chapter_id=None,
                planned_date=utc_today() - timedelta(days=12), estimated_minutes=10,
            )
            db.add_all([stale, frontier, chapterless])
            await db.flush()
            stale_id, frontier_id, goal_id = int(stale.id), int(frontier.id), int(goal.id)

        primary_resp = await self.client.get("/api/today/primary-action", headers=self.auth)
        self.assertEqual(primary_resp.status_code, 200, primary_resp.text)
        primary = primary_resp.json()["primary_action"]
        self.assertEqual(primary["route"], f"/lesson/{goal_id}/{chapters[2]}")
        self.assertEqual(primary["title"], "学第 3 章")
        self.assertNotEqual(primary.get("task_id"), stale_id)

        next_resp = await self.client.get("/api/next-action", headers=self.auth)
        self.assertEqual(next_resp.status_code, 200, next_resp.text)
        self.assertEqual(next_resp.json()["target"], primary["route"])

    async def test_primary_action_falls_back_to_goal_frontier_without_a_task(self):
        async with self.factory.begin() as db:
            material = Material(user_id=self.user_id, title="进度课程", content="内容", file_type="md")
            db.add(material)
            await db.flush()
            chapters = []
            for index in range(3):
                chapter = Chapter(
                    material_id=material.id, title=f"第 {index + 1} 章", order_index=index,
                    content="内容" * 10,
                )
                db.add(chapter)
                await db.flush()
                chapters.append(int(chapter.id))
            goal = Goal(
                user_id=self.user_id, material_id=material.id, title="系统学习",
                status="active", plan_current_chapter_id=chapters[1],
            )
            db.add(goal)
            await db.flush()
            done_task = Task(
                goal_id=goal.id, title="学第 1 章", status="completed",
                task_type="learn", chapter_id=chapters[0], estimated_minutes=25,
            )
            ahead_task = Task(
                goal_id=goal.id, title="学第 3 章", status="pending",
                task_type="learn", chapter_id=chapters[2],
                planned_date=utc_today() + timedelta(days=2), estimated_minutes=25,
            )
            chapterless = Task(
                goal_id=goal.id, title="旧的最小行动", status="pending",
                task_type="practice", chapter_id=None,
                planned_date=utc_today() - timedelta(days=3), estimated_minutes=10,
            )
            db.add_all([done_task, ahead_task, chapterless])
            await db.flush()
            goal_id = int(goal.id)

        primary_resp = await self.client.get("/api/today/primary-action", headers=self.auth)
        self.assertEqual(primary_resp.status_code, 200, primary_resp.text)
        primary = primary_resp.json()["primary_action"]
        self.assertEqual(primary["route"], f"/lesson/{goal_id}/{chapters[1]}")
        self.assertIn("第 2 章", primary["title"])

    async def test_next_action_matches_primary_action_for_review(self):
        material_id, _chapter_id, _goal_id = await self.create_material_and_goal()
        now = utc_now_db()
        async with self.factory.begin() as db:
            chapter_ids = []
            for index in range(9):
                chapter = Chapter(
                    material_id=material_id,
                    title=f"复习章节 {index + 1}",
                    order_index=index + 1,
                    content="内容" * 10,
                )
                db.add(chapter)
                await db.flush()
                chapter_ids.append(int(chapter.id))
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
        self.assertTrue(primary["route"].startswith("/review"))

        next_resp = await self.client.get("/api/next-action", headers=self.auth)
        self.assertEqual(next_resp.status_code, 200, next_resp.text)
        action = next_resp.json()
        self.assertEqual(action["target"], primary["route"])
        self.assertEqual(action["kind"], "review")
        self.assertEqual(action["title"], primary["title"])

    async def test_review_summary_does_not_double_count_question_schedule(self):
        _material_id, chapter_id, _goal_id = await self.create_material_and_goal()
        due = utc_now_db() - timedelta(hours=1)
        async with self.factory.begin() as db:
            question = Question(
                user_id=self.user_id,
                chapter_id=chapter_id,
                question_type="short_answer",
                content="测试题",
                answer="答案",
                explanation="解析",
            )
            db.add(question)
            await db.flush()
            wrong = WrongQuestion(
                user_id=self.user_id,
                question_id=question.id,
                first_wrong_at=due - timedelta(days=1),
                last_wrong_at=due - timedelta(days=1),
                wrong_count=1,
                mastery_status="not_mastered",
                next_review_at=due,
            )
            db.add(wrong)
            await db.flush()
            db.add(ReviewSchedule(
                user_id=self.user_id,
                item_type="question",
                item_id=wrong.id,
                scheduled_date=due,
                interval_days=1,
                ease_factor=250,
                repetitions=0,
                status="pending",
                is_archived=False,
            ))

        resp = await self.client.get("/api/review/summary", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["wrong_due"], 1)
        self.assertEqual(data["tasks_due"], 0)
        self.assertEqual(data["cards_due"], 0)
        self.assertEqual(data["total_due"], 1)
        self.assertEqual([item["kind"] for item in data["items"]], ["wrong"])

    async def test_dashboard_exposes_due_card_count(self):
        _material_id, chapter_id, _goal_id = await self.create_material_and_goal()
        now = utc_now_db()
        async with self.factory.begin() as db:
            db.add_all([
                AnkiCard(
                    user_id=self.user_id, front="到期卡 1", back="答案 1",
                    chapter_id=chapter_id, due_at=now - timedelta(hours=2),
                ),
                AnkiCard(
                    user_id=self.user_id, front="到期卡 2", back="答案 2",
                    chapter_id=chapter_id, due_at=now - timedelta(hours=1),
                ),
                AnkiCard(
                    user_id=self.user_id, front="未到期卡", back="答案 3",
                    chapter_id=chapter_id, due_at=now + timedelta(days=1),
                ),
            ])

        resp = await self.client.get("/api/learning/dashboard", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["due_card_count"], 2)
        self.assertIn("due_review_count", data)


if __name__ == "__main__":
    unittest.main()
