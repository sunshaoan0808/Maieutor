"""Coach search scans the eligible corpus before limiting returned matches."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.main import app
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.memory import MemoryDeclaration, UserMemory
from app.models.material import Material, Chapter
from app.models.question import Question, WrongQuestion
from app.models.user import User
from app.services.coach_tools import execute_coach_read_tool
from app.services.context_policy import ContextRequest
from app.services.memory_context_service import select_memory_context


class CoachMemorySearchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'a04.sqlite'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.now = datetime(2026, 10, 15, 12)
        async with self.sessions() as db:
            db.add_all([User(id=i, username=f"a04-{i}", email=f"a04-{i}@example.com",
                             hashed_password="hash", is_active=True) for i in (1, 2)])
            await db.commit()

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def tool(self, name, **args):
        with patch("app.database.async_session_maker", self.sessions), patch(
            "app.services.context_policy.utc_now_db", return_value=self.now
        ):
            return await execute_coach_read_tool(1, name, args)

    async def memory(self, db, key, **fields):
        row = UserMemory(user_id=fields.pop("user_id", 1), memory_key=key,
                         memory_value="needle preferences", **fields)
        db.add(row)
        await db.flush()
        return row

    async def declaration(self, db, row, *, status="confirmed", start=None, end=None):
        db.add(MemoryDeclaration(user_id=row.user_id, memory_id=row.id, subject="user",
            predicate="preference", value=row.memory_value, review_status=status,
            observed_at=self.now, valid_from=start or self.now-timedelta(days=1), valid_to=end))

    async def test_old_memory_and_wrong_question_survive_recent_row_volume(self):
        async with self.sessions() as db:
            old = await self.memory(db, "oldtarget")
            old_id = old.id
            db.add_all([UserMemory(user_id=1, memory_key=f"recent{i}", memory_value="unrelated")
                        for i in range(510)])
            material = Material(user_id=1, title="Search", content="")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="Chapter", order_index=1)
            db.add(chapter)
            await db.flush()
            first = None
            for i in range(312):
                question = Question(user_id=1, chapter_id=chapter.id,
                                    content="old literal 50%_target" if i == 0 else "recent unrelated")
                db.add(question)
                await db.flush()
                wrong = WrongQuestion(user_id=1, question_id=question.id,
                                      mastery_status="partial", knowledge_point="algebra")
                db.add(wrong)
                await db.flush()
                if first is None:
                    first = wrong.id
            # An owned wrong-question link to another user's question must not leak.
            foreign = Question(user_id=2, chapter_id=chapter.id, content="50%_target")
            db.add(foreign)
            await db.flush()
            db.add(WrongQuestion(user_id=1, question_id=foreign.id))
            await db.commit()
        memory = await self.tool("search_memories", query="oldtarget", limit=5)
        wrong = await self.tool("search_wrong_questions", query="50%_target", limit=5)
        self.assertEqual([r["id"] for r in memory["results"]], [old_id])
        self.assertEqual([r["id"] for r in wrong["results"]], [first])

    async def test_lifecycle_owner_scope_and_explicit_candidate_branch(self):
        async with self.sessions() as db:
            current = await self.memory(db, "current", material_id=10)
            candidate = await self.memory(db, "candidate", status="staged", review_status="staged")
            await self.declaration(db, candidate, status="staged")
            await self.memory(db, "expired", expires_at=self.now)
            await self.memory(db, "ignored", status="ignored", review_status="ignored")
            await self.memory(db, "agent_core_profile")
            await self.memory(db, "foreign", user_id=2)
            await self.memory(db, "other_material", material_id=20)
            future = await self.memory(db, "future")
            await self.declaration(db, future, start=self.now+timedelta(seconds=1))
            ended = await self.memory(db, "ended")
            await self.declaration(db, ended, end=self.now)
            staged_future = await self.memory(db, "staged_future", status="staged", review_status="staged")
            await self.declaration(db, staged_future, status="staged", start=self.now+timedelta(days=1))
            await db.commit()
            before = await db.scalar(select(func.count(UserMemory.id)))
            facts = await select_memory_context(db, 1, ContextRequest(
                query="needle", now=self.now, material_ids=(10,)), limit=30)
            self.assertEqual([row["id"] for row in facts], [current.id])
            self.assertEqual(before, await db.scalar(select(func.count(UserMemory.id))))
        result = await self.tool("search_memories", query="needle", material_ids=[10], limit=30)
        by_key = {row["key"]: row for row in result["results"]}
        self.assertEqual(set(by_key), {"current", "candidate"})
        self.assertFalse(by_key["current"]["unconfirmed"])
        self.assertTrue(by_key["candidate"]["unconfirmed"])
        self.assertEqual(by_key["candidate"]["status"], "staged")

    async def test_challenge_wrong_question_exposes_options_and_selected_answer(self):
        async with self.sessions() as db:
            material = Material(user_id=1, title="SMT", content="")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="再流焊", order_index=1)
            db.add(chapter)
            await db.flush()
            question = Question(
                user_id=1, chapter_id=chapter.id,
                content="将再流焊炉温设置的操作步骤按正确顺序排列。",
                explanation="先固定测温点并调整炉子，待温度稳定后再随板测温。",
            )
            db.add(question)
            await db.flush()
            wrong = WrongQuestion(
                user_id=1, question_id=question.id, knowledge_point="第3章 核心工艺",
                mastery_status="not_mastered",
            )
            db.add(wrong)
            await db.flush()
            items = [
                "调整炉内温度和带速，进行第一次调整",
                "等候一定时间，使炉内温度稳定",
                "分析获得的温度曲线",
                "将热电偶测头焊接或胶粘到测试板或实际的板上，并注意测点位置",
                "将测试板与测温仪放到传送带上进行温度测试",
            ]
            db.add(ChapterQuizAttempt(
                user_id=1, chapter_id=chapter.id, attempt_id="att-detail-1",
                status="completed",
                questions_json=[{
                    "index": 2, "type": "ordering",
                    "prompt": question.content,
                    "payload": {"items": items},
                    "correct_order": [3, 0, 1, 4, 2],
                    "reference_answer": " → ".join(items[i] for i in [3, 0, 1, 4, 2]),
                    "explanation": "炉温设置遵循设定—测温—调整的循环。",
                }],
                answers_json={"2": {
                    "index": 2, "score": 0, "correct": False, "attempts": 2,
                    "completed": True, "confidence": "certain",
                    "user_answer": "不会", "final_answer": "__unknown__",
                    "first_answer": "[0,1,3,4,2]", "wrong_question_id": wrong.id,
                    "self_reported_unknown": True,
                }},
                wrong_question_ids_json={"2": wrong.id},
            ))
            await db.commit()
            wrong_id = wrong.id
        result = await self.tool(
            "search_wrong_questions", query="炉温 再流焊 预热 设置 步骤", limit=5
        )
        row = next(r for r in result["results"] if r["id"] == wrong_id)
        self.assertEqual(row["question_type"], "ordering")
        self.assertEqual(row["items"], items)
        self.assertEqual(row["correct_order"], [3, 0, 1, 4, 2])
        self.assertEqual(row["first_answer"], "[0,1,3,4,2]")
        self.assertEqual(
            row["first_answer_text"],
            " → ".join(items[i] for i in [0, 1, 3, 4, 2]),
        )
        self.assertEqual(row["user_answer"], "不会")
        self.assertEqual(
            row["reference_answer"], " → ".join(items[i] for i in [3, 0, 1, 4, 2])
        )
        self.assertEqual(row["source_attempt_id"], "att-detail-1")
