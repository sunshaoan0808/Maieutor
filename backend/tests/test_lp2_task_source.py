"""LP2: confirmed Coach items are real, single-source Tasks and linked plan rows."""
from __future__ import annotations
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.daily_plan import DailyPlan
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.user import User
from app.services.agent_service import execute_agent_write_draft, _collect_task_state, _build_actions
from app.services.plan_integrity_service import links, render_plan
from app.services.user_today import user_today


class PlanTasksAreCanonicalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name)/'lp2.db'}")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory.begin() as db:
            a = User(username='task_day_a',email='day_a@example.test',hashed_password='hash',locale='zh-CN')
            b = User(username='task_day_b',email='day_b@example.test',hashed_password='hash',locale='en-US')
            db.add_all([a,b])
            await db.flush()
            self.aid,self.bid=a.id,b.id
            self.today = await user_today(db, self.aid)
            b_goal = Goal(user_id=b.id, title="B private",status="active")
            db.add(b_goal)
            await db.flush()
            self.foreign_goal = b_goal.id

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def write(self, draft, user_id=None):
        async with self.factory() as db:
            result = await execute_agent_write_draft(
                db, user_id or self.aid, "add_daily_plan_items", draft)
            await db.commit()
            return result

    def draft(self, *items):
        return {
            "date":self.today.isoformat(),
            "items":[
                {"title":title, "planned_date":(self.today+timedelta(days=i)).isoformat(),
                 "task_type":"learn"} for i,title in enumerate(items)
            ],
        }

    async def test_new_goal_auto_created_and_tasks_linked_across_multiple_dates(self):
        result = await self.write(self.draft("Read Chapter One","Review Chapter Two"))
        self.assertEqual(result["status"],"created")
        self.assertEqual(len(result["created"]["items"]),2)
        self.assertEqual(len(result["created"]["plans"]),2)
        async with self.factory() as db:
            goals = (await db.scalars(select(Goal).where(Goal.user_id==self.aid))).all()
            self.assertEqual(len(goals),1)
            self.assertEqual(goals[0].title,"日常安排")
            all_tasks = (await db.scalars(select(Task).where(Task.goal_id==goals[0].id).order_by(Task.id))).all()
            self.assertEqual(len(all_tasks),2)
            self.assertEqual(all_tasks[0].planned_date,self.today)
            self.assertEqual(all_tasks[1].planned_date,self.today+timedelta(days=1))
            for task in all_tasks:
                plan = await db.scalar(select(DailyPlan).where(
                    DailyPlan.user_id==self.aid,DailyPlan.date==task.planned_date.isoformat()))
                self.assertIsNotNone(plan)
                self.assertIn(task.id,links(plan.content))
                self.assertEqual(links(plan.content)[task.id][1],task.sync_version)
            events = (await db.scalars(select(LearningEvent).where(
                LearningEvent.user_id==self.aid,
                LearningEvent.event_type=="task.created"))).all()
            self.assertEqual(len(events),2)
        twice = await self.write(self.draft("Read Chapter One","Review Chapter Two"))
        self.assertEqual(twice["status"],"skipped_duplicate")
        async with self.factory() as db:
            self.assertEqual(int(await db.scalar(select(func.count(Task.id)).join(Goal).where(
                Goal.user_id==self.aid))),2)

    async def test_preexisting_user_checkbox_preserved_and_linked_in_place(self):
        day=self.today.isoformat()
        async with self.factory.begin() as db:
            db.add(DailyPlan(user_id=self.aid,date=day,
                content=f"# {day} 学习计划\n## 我的笔记\n自己写的复盘\n- [ ] A book\n其他备注"))
        result = await self.write({
            "date":day,"items":[{"title":"A book","planned_date":day,"task_type":"learn"}]
        })
        self.assertEqual(result["status"],"created")
        async with self.factory() as db:
            plan = await db.scalar(select(DailyPlan).where(
                DailyPlan.user_id==self.aid, DailyPlan.date==day))
            self.assertIn("自己写的复盘",plan.content)
            self.assertIn("其他备注",plan.content)
            self.assertEqual(plan.content.count("A book"),1)
            self.assertEqual(len(links(plan.content)),1)
            task = await db.scalar(select(Task).join(Goal).where(Goal.user_id==self.aid))
            self.assertIn(task.id, links(plan.content))

    async def test_cross_user_goal_rejected_without_creating_orphan_tasks(self):
        with self.assertRaisesRegex(ValueError,"目标不存在"):
            await self.write({"date":self.today.isoformat(),"items":[{
                "title":"Leak attempt", "goal_id":self.foreign_goal,
                "planned_date":self.today.isoformat(),
            }]})
        async with self.factory() as db:
            self.assertEqual(int(await db.scalar(select(func.count(Task.id)).join(Goal).where(
                Goal.user_id==self.aid))),0)
            self.assertEqual(int(await db.scalar(select(func.count(DailyPlan.id)).where(
                DailyPlan.user_id==self.aid))),0)

    async def test_existing_recent_active_goal_preferred(self):
        async with self.factory.begin() as db:
            own_goal = Goal(user_id=self.aid,title="Existing Active",status="active")
            db.add(own_goal)
            await db.flush()
            goal_id = own_goal.id
        await self.write(self.draft("Keep studying"))
        async with self.factory() as db:
            goals = (await db.scalars(select(Goal).where(Goal.user_id==self.aid))).all()
            self.assertEqual(len(goals),1)
            self.assertEqual((await db.scalar(select(Task).where(Task.title=="Keep studying"))).goal_id,goal_id)

    async def test_coach_all_done_does_not_suggest_planning_again(self):
        await self.write(self.draft("Read Chapter One"))
        async with self.factory.begin() as db:
            owned = await db.scalar(select(Task).join(Goal).where(Goal.user_id==self.aid))
            owned.status = "completed"
        async with self.factory() as db:
            state = await _collect_task_state(db, self.aid, self.today)
            self.assertEqual(state["today_task_count"],0)
            self.assertEqual(state["today_task_total_count"],1)
            self.assertEqual(state["today_completed_count"],1)
            context = {
                "tasks": state,
                "review": {"due_review_count":0,"due_review_items":[]},
                "weaknesses": {"weak_points_ranked":[]},
                "learning": {"recent_distracted_rate":0},
                "profile": {},
            }
            action_ids = [item["id"] for item in _build_actions(context)]
            self.assertIn("today_all_done",action_ids)
            self.assertNotIn("make_today_minimum_plan",action_ids)

    async def test_english_fallback_goal(self):
        async with self.factory.begin() as db:
            foreign = await db.get(Goal, self.foreign_goal)
            foreign.status = "paused"
        result = await self.write({
            "date":self.today.isoformat(),
            "items":[{"title":"Review vocabulary","planned_date":self.today.isoformat()}]
        },user_id=self.bid)
        self.assertEqual(result["status"],"created")
        self.assertIn("Added 1 tasks", result["message"])
        async with self.factory() as db:
            goal = await db.scalar(select(Goal).where(
                Goal.user_id==self.bid, Goal.status=="active"))
            self.assertEqual(goal.title,"Daily plan")


if __name__ == '__main__':
    unittest.main()
