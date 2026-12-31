"""M3 复习闭环测试：制卡去重、交卷自动落错题且幂等、/api/review/summary 三类计数。"""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.factory import AIProviderFactory
from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.anki import AnkiCard
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.user import User
from app.schemas.lesson import LessonPack
from app.services import chapter_quiz_service as quiz_service
from app.utils.utc import utc_now_db, utc_today
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import json

LESSON_JSON = {
    "objective": "能识别印刷工艺的关键参数。",
    "key_points": ["刮刀角度", "锡膏黏度", "回流曲线"],
    "terms": [
        {"term": "刮刀", "definition": "用于印刷锡膏的金属刀片。", "page": 2},
        {"term": "锡膏", "definition": "焊接用的膏状焊料。", "page": None},
        {"term": "回流", "definition": "加热熔化焊料的工序。", "page": 3},
    ],
    "summary": "本章讲清了印刷与回流的关键控制点。",
    "generated_at": "2025-01-01T00:00:00Z",
    "provider_model": "stub-model",
}

class StubProvider:
    def __init__(self):
        self.model = "test-model"
        self.calls = 0
        self.questions = [
            {"index": 0, "question": "Question 0", "reference_answer": "Answer 0", "concept_id": None},
            {"index": 1, "question": "Question 1", "reference_answer": "Answer 1", "concept_id": None},
            {"index": 2, "question": "Question 2", "reference_answer": "Answer 2", "concept_id": None},
        ]
        self.grade = {"feedback": "Review needed.", "items": [
            {"index": 0, "verdict": "wrong", "score": 0, "explanation": "Wrong"},
            {"index": 1, "verdict": "partial", "score": 50, "explanation": "Partial"},
            {"index": 2, "verdict": "wrong", "score": 0, "explanation": "Wrong"},
        ]}
        self.call_idx = 0

    async def chat(self, messages=None, system_prompt=None, **_kwargs):
        self.calls += 1
        if self.call_idx == 0:
            self.call_idx += 1
            return json.dumps({"questions": self.questions}, ensure_ascii=False)
        else:
            return json.dumps(self.grade, ensure_ascii=False)


class StubQuizProvider:
    def __init__(self):
        self.questions = [
            {"index": 0, "question": "Question 0", "reference_answer": "Answer 0", "concept_id": None},
            {"index": 1, "question": "Question 1", "reference_answer": "Answer 1", "concept_id": None},
            {"index": 2, "question": "Question 2", "reference_answer": "Answer 2", "concept_id": None},
        ]
        self.grade = {"feedback": "Review needed.", "items": [
            {"index": 0, "verdict": "wrong", "score": 0, "explanation": "Wrong"},
            {"index": 1, "verdict": "partial", "score": 50, "explanation": "Partial"},
            {"index": 2, "verdict": "wrong", "score": 0, "explanation": "Wrong"},
        ]}
        self.call_idx = 0

    async def chat(self, messages=None, system_prompt=None, **_kwargs):
        if self.call_idx == 0:
            self.call_idx += 1
            return json.dumps({"questions": self.questions}, ensure_ascii=False)
        else:
            return json.dumps(self.grade, ensure_ascii=False)


class M3ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "m3.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        quiz_service.set_background_session_factory(self.factory)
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
            owner = User(username="m3-user", email="m3@test.local", hashed_password="hash")
            other = User(username="m3-other", email="m3-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.user_id = int(owner.id)
            self.other_id = int(other.id)
        self.auth = self.headers(self.user_id)
        self.provider = StubProvider()
        self.quiz_provider = StubQuizProvider()

    def headers(self, user_id: int) -> dict:
        return {"Authorization": "Bearer " + create_access_token({"sub": str(user_id), "token_version": 0})}

    async def asyncTearDown(self):
        await quiz_service.wait_generation_background_tasks(timeout=10)
        quiz_service.set_background_session_factory(None)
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

    def stub_provider(self):
        async def create_provider(**_kwargs):
            return self.provider

        return patch.object(AIProviderFactory, "create_provider", new=create_provider)

    def stub_quiz_provider(self):
        """给 chapter_quiz_service._provider 打桩，返回带题库/判分预设的 provider。"""
        return patch.object(quiz_service, "_provider",
                            AsyncMock(return_value=(self.quiz_provider, "English")))

    # ---- Helper: 生成 lesson_json ----
    async def _ensure_lesson_json(self, chapter_id: int):
        """生成并持久化 lesson_json 到 chapter。"""
        async with self.factory.begin() as db:
            chapter = await db.get(Chapter, chapter_id)
            chapter.lesson_json = LESSON_JSON
            await db.flush()

    # ---- Test 1b: count 参数控制张数 ----
    async def test_create_cards_respects_count(self):
        material_id, chapters = await self.create_material(
            self.user_id, "SMT", [("第 1 章", 0, "内容")],
        )
        chapter_id = chapters[0]
        await self._ensure_lesson_json(chapter_id)

        with self.stub_provider():
            resp = await self.client.post(
                f"/api/lessons/chapters/{chapter_id}/cards?count=1", headers=self.auth
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["created"], 1)
        self.assertEqual(len(body["cards"]), 1)
        # 3 个 term + 可能的错题/key_points 都算「能出」，但这次只落 1 张
        self.assertGreaterEqual(body["available"], 3)

    # ---- Test 1: 制卡去重 ----
    async def test_create_cards_deduplicates(self):
        material_id, chapters = await self.create_material(
            self.user_id, "SMT", [("第 1 章", 0, "内容")],
        )
        chapter_id = chapters[0]
        await self._ensure_lesson_json(chapter_id)

        # 第一次制卡
        with self.stub_provider():
            resp = await self.client.post(
                f"/api/lessons/chapters/{chapter_id}/cards", headers=self.auth
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        first = resp.json()
        self.assertEqual(first["created"], 3)  # 3 terms
        self.assertEqual(len(first["cards"]), 3)
        card_ids_first = {c["id"] for c in first["cards"]}

        # 第二次制卡：应该去重，created=0
        with self.stub_provider():
            resp = await self.client.post(
                f"/api/lessons/chapters/{chapter_id}/cards", headers=self.auth
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        second = resp.json()
        self.assertEqual(second["created"], 0)
        self.assertEqual(len(second["cards"]), 0)
        # 三个候选全被去重跳过，且再没有可出的
        self.assertEqual(second["skipped"], 3)
        self.assertEqual(second["available"], 0)

        # 验证数据库里只有 3 张卡
        async with self.factory.begin() as db:
            count = await db.scalar(select(AnkiCard).where(AnkiCard.user_id == self.user_id))
            cards = list((await db.execute(select(AnkiCard).where(AnkiCard.user_id == self.user_id))).scalars().all())
            self.assertEqual(len(cards), 3)
            for c in cards:
                self.assertEqual(c.source, "lesson")
                self.assertEqual(c.tags, f"chapter:{chapter_id}")

    # ---- Test 2: 交卷自动落错题且幂等 ----
    async def test_submit_quiz_auto_creates_wrong_questions_idempotent(self):
        material_id, chapters = await self.create_material(
            self.user_id, "SMT", [("第 1 章", 0, "印刷工艺内容")],
        )
        chapter_id = chapters[0]
        await self._ensure_lesson_json(chapter_id)

        # 启动自测
        with self.stub_quiz_provider():
            resp = await self.client.post(
                f"/api/quiz/chapters/{chapter_id}/start",
                json={"attempt_id": "550e8400-e29b-41d4-a716-446655440000"},
                headers=self.auth,
            )
            self.assertEqual(resp.status_code, 202, resp.text)
            attempt_id = resp.json()["id"]
            await quiz_service.wait_generation_background_tasks()
        got = await self.client.get(f"/api/quiz/attempts/{attempt_id}", headers=self.auth)
        self.assertEqual(got.json()["status"], "ready", got.text)

        # 提交答案：故意答错
        with self.stub_quiz_provider():
            resp = await self.client.post(
                f"/api/quiz/attempts/{attempt_id}/submit",
                json={"answers": {"0": "错答", "1": "错答", "2": "错答"}},
                headers=self.auth,
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        result = resp.json()
        self.assertEqual(result["status"], "completed")
        # 验证 grade_json 里有 verdict != correct
        items = result["result"]["items"]
        self.assertTrue(any(i["verdict"] != "correct" for i in items))

        # 验证自动落错题：WrongQuestion + ReviewSchedule
        async with self.factory.begin() as db:
            wq_count = await db.scalar(
                select(func.count(WrongQuestion.id)).where(WrongQuestion.user_id == self.user_id)
            )
            self.assertGreater(wq_count, 0)
            rs_count = await db.scalar(
                select(func.count(ReviewSchedule.id)).where(
                    ReviewSchedule.user_id == self.user_id,
                    ReviewSchedule.item_type == "question",
                )
            )
            self.assertEqual(wq_count, rs_count)

        # 再次调用 add_wrong_answers（手动补加端点）不应产生重复
        from app.services.chapter_quiz_service import add_wrong_answers
        async with self.factory.begin() as db:
            # 找到 attempt row_id
            attempt_row = await db.scalar(
                select(ChapterQuizAttempt).where(
                    ChapterQuizAttempt.attempt_id == "550e8400-e29b-41d4-a716-446655440000"
                )
            )
            # 再次添加同一组 indexes
            await add_wrong_answers(db, self.user_id, attempt_row.id, [0, 1, 2])
            wq_count2 = await db.scalar(
                select(func.count(WrongQuestion.id)).where(WrongQuestion.user_id == self.user_id)
            )
            # 幂等：数量不变
            self.assertEqual(wq_count2, wq_count)

    # ---- Test 3: /api/review/summary 三类计数 ----
    async def test_review_summary_counts(self):
        material_id, chapters = await self.create_material(
            self.user_id, "SMT", [("第 1 章", 0, "内容")],
        )
        chapter_id = chapters[0]
        await self._ensure_lesson_json(chapter_id)

        # 1) 先制 3 张卡（到期）
        with self.stub_provider():
            await self.client.post(f"/api/lessons/chapters/{chapter_id}/cards", headers=self.auth)
        # 手动把 due_at 设为过去
        async with self.factory.begin() as db:
            cards = list((await db.execute(select(AnkiCard).where(AnkiCard.user_id == self.user_id))).scalars().all())
            for c in cards:
                c.due_at = utc_now_db() - timedelta(hours=1)
            await db.flush()

        # 2) 创建 1 个到期 WrongQuestion
        async with self.factory.begin() as db:
            q = Question(user_id=self.user_id, chapter_id=chapter_id, question_type="short_answer",
                         content="测试题", answer="答案", explanation="解析")
            db.add(q)
            await db.flush()
            wq = WrongQuestion(
                user_id=self.user_id,
                question_id=q.id,
                first_wrong_at=utc_now_db() - timedelta(days=1),
                last_wrong_at=utc_now_db() - timedelta(days=1),
                wrong_count=1,
                mastery_status="not_mastered",
                next_review_at=utc_now_db() - timedelta(hours=1),
                concept_id=None,
            )
            db.add(wq)
            await db.flush()
            await db.refresh(wq)
            # 关联 ReviewSchedule
            from app.services.review_schedule_identity import ensure_review_schedule
            await ensure_review_schedule(db, user_id=self.user_id, item_type="question",
                                        item_id=wq.id, scheduled_date=wq.next_review_at,
                                        interval_days=1, ease_factor=250, repetitions=0, status="pending")

        # 3) 创建 1 个到期 ReviewSchedule (chapter 类型)
        async with self.factory.begin() as db:
            rs = ReviewSchedule(
                user_id=self.user_id,
                item_type="chapter",
                item_id=chapter_id,
                scheduled_date=utc_now_db() - timedelta(hours=1),
                interval_days=1,
                ease_factor=250,
                repetitions=0,
                status="pending",
            )
            db.add(rs)
            await db.flush()

        # 4) 调用 summary
        resp = await self.client.get("/api/review/summary", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["cards_due"], 3)
        self.assertEqual(data["wrong_due"], 1)
        # question 类型 review schedule 已计入 wrong_due，tasks_due 只统计 chapter 任务，避免重复
        self.assertEqual(data["tasks_due"], 1)
        self.assertEqual(data["total_due"], 5)
        # items 合并去重、按 due 排序、前 8 条
        self.assertLessEqual(len(data["items"]), 8)
        # 验证每项结构
        for item in data["items"]:
            self.assertIn(item["kind"], ("card", "wrong", "task"))
            self.assertIsInstance(item["id"], int)
            self.assertIsInstance(item["title"], str)
            self.assertTrue(len(item["title"]) <= 60)
            # due_at 可能为 ISO 字符串或 null

if __name__ == "__main__":
    unittest.main()
