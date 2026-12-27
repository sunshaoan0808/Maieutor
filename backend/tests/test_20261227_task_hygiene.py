"""20261227 task hygiene: chapter fallback, weakness cleaning, draft dedupe, quote source."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.question import Question, WrongQuestion
from app.models.user import User
from app.routers.goals import TaskCreate, create_goal_task, list_goal_tasks
from app.routers.motivation import PRESET_QUOTES
from app.services import agent_action_preview as previews
from app.services.agent_service import (
    _build_actions,
    _collect_weakness_state,
    _task_draft_from_action,
    build_agent_brief,
    execute_agent_action,
    normalize_weakness_knowledge_point,
)
from app.services.user_today import user_today


class TaskHygieneTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'hygiene.sqlite3'}",
            future=True,
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions.begin() as db:
            user = User(
                username="hygiene_user",
                email="hygiene@example.test",
                hashed_password="hash",
                is_active=True,
                locale="zh-CN",
            )
            db.add(user)
            await db.flush()
            self.user_id = int(user.id)
            material = Material(user_id=self.user_id, title="核心工艺")
            db.add(material)
            await db.flush()
            self.material_id = int(material.id)
            chapter = Chapter(material_id=self.material_id, title="第1讲 极限与连续")
            db.add(chapter)
            await db.flush()
            self.chapter_id = int(chapter.id)
            goal = Goal(user_id=self.user_id, title="高数复习", status="active")
            db.add(goal)
            await db.flush()
            self.goal_id = int(goal.id)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def _add_wrong(self, db, knowledge_point: str, index: int) -> None:
        question = Question(
            user_id=self.user_id,
            chapter_id=self.chapter_id,
            content=f"错题 {index}",
            question_type="short_answer",
        )
        db.add(question)
        await db.flush()
        db.add(WrongQuestion(
            user_id=self.user_id,
            question_id=int(question.id),
            knowledge_point=knowledge_point,
        ))
        await db.flush()

    async def test_goal_tasks_fall_back_to_source_ref_chapter_id_and_title(self):
        async with self.sessions.begin() as db:
            with_chapter = Task(
                goal_id=self.goal_id,
                chapter_id=None,
                title="学习第1讲",
                status="pending",
                source_ref={"v": 1, "chapter_id": self.chapter_id},
            )
            direct_chapter = Task(
                goal_id=self.goal_id,
                chapter_id=self.chapter_id,
                title="直接绑定章节",
                status="pending",
            )
            without_chapter = Task(
                goal_id=self.goal_id,
                chapter_id=None,
                title="无章节任务",
                status="pending",
            )
            db.add_all([with_chapter, direct_chapter, without_chapter])
            await db.flush()
            ids = {
                "with": int(with_chapter.id),
                "direct": int(direct_chapter.id),
                "without": int(without_chapter.id),
            }

        async with self.sessions() as db:
            rows = await list_goal_tasks(
                self.goal_id, db=db, current_user=SimpleNamespace(id=self.user_id),
            )
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(by_id[ids["with"]]["chapter_id"], self.chapter_id)
        self.assertEqual(by_id[ids["with"]]["chapter_title"], "第1讲 极限与连续")
        self.assertEqual(by_id[ids["direct"]]["chapter_id"], self.chapter_id)
        self.assertEqual(by_id[ids["direct"]]["chapter_title"], "第1讲 极限与连续")
        self.assertIsNone(by_id[ids["without"]]["chapter_id"])
        self.assertIsNone(by_id[ids["without"]]["chapter_title"])

    async def test_weakness_cleaning_drops_dirty_values_and_merges_duplicates(self):
        for index, point in enumerate([
            "max",
            "第3 章　核心工艺",
            " 极限  运算 ",
            "极限 运算",
            "test",
        ]):
            async with self.sessions.begin() as db:
                await self._add_wrong(db, point, index)

        self.assertIsNone(normalize_weakness_knowledge_point("max"))
        self.assertIsNone(normalize_weakness_knowledge_point("第3 章　核心工艺"))
        self.assertIsNone(normalize_weakness_knowledge_point(" MAX "))
        self.assertEqual(normalize_weakness_knowledge_point(" 极限  运算 "), "极限 运算")

        async with self.sessions() as db:
            weak = await _collect_weakness_state(db, self.user_id)
        ranked = weak["weak_points_ranked"]
        self.assertEqual([item["name"] for item in ranked], ["极限 运算"])
        self.assertEqual(ranked[0]["count"], 2)

        context = {
            "tasks": {
                "overdue_task_count": 0,
                "today_tasks": [],
                "today_task_total_count": 0,
                "today_completed_count": 0,
                "active_goals": [{"id": self.goal_id, "title": "高数复习"}],
            },
            "review": {"due_review_count": 0, "due_review_items": []},
            "learning": {"recent_distracted_rate": 0},
            "profile": {},
            "weaknesses": {
                "weak_points_ranked": ranked + [
                    {"name": "max", "count": 9},
                    {"name": "第3 章　核心工艺", "count": 8},
                ]
            },
        }
        actions = _build_actions(context)
        weakness_actions = [a for a in actions if a.get("id") == "weakness_drill"]
        self.assertEqual(len(weakness_actions), 1)
        self.assertEqual(weakness_actions[0]["target"]["name"], "极限 运算")
        self.assertNotIn("max", weakness_actions[0]["title"])
        self.assertNotIn("第3 章", weakness_actions[0]["title"])

        dirty_context = {
            **context,
            "weaknesses": {"weak_points_ranked": [
                {"name": "max", "count": 9},
                {"name": "第3 章　核心工艺", "count": 8},
            ]},
        }
        dirty_actions = _build_actions(dirty_context)
        self.assertNotIn("weakness_drill", [a.get("id") for a in dirty_actions])

        brief = {
            "date": (await user_today_for(self.sessions, self.user_id)).isoformat(),
            "context": {"tasks": {"active_goals": [{"id": self.goal_id, "title": "高数复习"}]}},
        }
        dirty_draft = _task_draft_from_action(brief, {
            "id": "weakness_drill",
            "title": "针对薄弱点专项练习：max",
            "reason": "dirty",
            "action_type": "practice",
            "route": "/wrong-questions",
            "target": {"name": "max", "count": 3},
        })
        self.assertNotEqual(dirty_draft["operation"], "create_task")
        self.assertNotIn("max", dirty_draft["title"])
        self.assertNotIn("专项练习：", dirty_draft["title"])

    async def test_existing_pending_drill_is_not_proposed_again_and_confirmation_is_idempotent(self):
        async with self.sessions.begin() as db:
            await self._add_wrong(db, "极限运算", 0)
            existing = Task(
                goal_id=self.goal_id,
                title="专项练习： 极限运算",
                description="已有任务",
                task_type="practice",
                status="pending",
            )
            db.add(existing)
            await db.flush()
            existing_id = int(existing.id)

        async with self.sessions() as db:
            brief = await build_agent_brief(db, self.user_id, use_llm=False)
        self.assertNotIn("weakness_drill", [a.get("id") for a in brief["next_actions"]])
        self.assertFalse(any(
            "专项练习：极限运算" in str(a.get("title") or "")
            for a in brief["next_actions"]
        ))

        today = await user_today_for(self.sessions, self.user_id)
        action = {
            "id": "weakness_drill",
            "title": "针对薄弱点专项练习：极限运算",
            "reason": "错题记录显示该知识点出现 1 次。",
            "action_type": "practice",
            "priority": "medium",
            "estimated_minutes": 20,
            "route": "/wrong-questions",
            "target": {"name": "极限运算", "count": 1},
        }
        draft = _task_draft_from_action({
            "date": today.isoformat(),
            "context": {
                "tasks": {
                    "active_goals": [{"id": self.goal_id, "title": "高数复习"}],
                },
            },
        }, action)
        self.assertEqual(draft["operation"], "create_task")
        self.assertEqual(draft["title"], "专项练习：极限运算")

        async with self.sessions() as db:
            row = await previews.store_preview(
                db, self.user_id, action, draft, use_llm=False,
            )
            await db.flush()
            result = await execute_agent_action(
                db, self.user_id, "weakness_drill", use_llm=False, preview_id=row.id,
            )
            await db.commit()

        self.assertEqual(result["status"], "skipped_duplicate")
        self.assertIsNotNone(result["created_task"])
        self.assertEqual(result["created_task"]["id"], existing_id)
        async with self.sessions() as db:
            count = await db.scalar(
                select(func.count(Task.id)).where(Task.goal_id == self.goal_id)
            )
        self.assertEqual(int(count), 1)

    async def test_goals_create_task_confirmation_is_idempotent_for_unfinished_title(self):
        async with self.sessions.begin() as db:
            existing = Task(
                goal_id=self.goal_id,
                title="专项练习：极限运算",
                status="pending",
            )
            db.add(existing)
            await db.flush()
            existing_id = int(existing.id)

        async with self.sessions() as db:
            result = await create_goal_task(
                self.goal_id,
                TaskCreate(title="  专项练习： 极限运算  "),
                db=db,
                current_user=SimpleNamespace(id=self.user_id),
            )
            await db.commit()

        self.assertEqual(result["id"], existing_id)
        async with self.sessions() as db:
            count = await db.scalar(
                select(func.count(Task.id)).where(Task.goal_id == self.goal_id)
            )
        self.assertEqual(int(count), 1)

    def test_quote_author_is_corrected_to_anonymous(self):
        quote = next(
            item for item in PRESET_QUOTES
            if item["content"] == "不要因为走得太慢而停下脚步。"
        )
        self.assertEqual(quote["author"], "佚名")


async def user_today_for(sessions, user_id: int):
    async with sessions() as db:
        return await user_today(db, user_id)


if __name__ == "__main__":
    unittest.main()
