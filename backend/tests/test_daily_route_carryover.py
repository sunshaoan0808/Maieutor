"""Unfinished route work carries into the next day without moving task dates."""
import json
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
import app.models  # noqa: F401
from app.database import Base
from app.models.goal import Goal, Task
from app.models.user import User
from app.routers.goals import list_daily_tasks
from scripts.activate_learning_route_v2 import execute

DATA = json.loads((Path(__file__).resolve().parents[2] /
    "docs/learning/2026-11-15_ai-application-engineering-route-v2-structured.json")
    .read_text(encoding="utf-8"))

@pytest.mark.asyncio
async def test_today_resumes_missed_roadmap_tasks_before_new_work_without_database_changes(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "carryover.db"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            alice = User(id=1, username="carryover_alice", email="carryover_alice@invalid.test", hashed_password="x")
            bob = User(id=2, username="carryover_bob", email="carryover_bob@invalid.test", hashed_password="x")
            db.add_all([alice, bob,
                Goal(id=2, user_id=1, title="AI 应用开发求职路线"),
                Goal(id=3, user_id=2, title="其他人的路线")])
            await db.commit()

        with patch("scripts.activate_learning_route_v2.async_session_maker", sessions):
            activation = await execute(DATA, user_id=1, goal_id=2, apply=True)
        version_id = activation["active_id"]
        today = date(2026, 11, 16)
        yesterday = today - timedelta(days=1)
        two_days_ago = today - timedelta(days=2)
        async with sessions() as db:
            db.add_all([
                Task(id=100, goal_id=2, title="两天前 A01 继续学",
                     status="in_progress", planned_date=two_days_ago,
                     planner_origin="roadmap", roadmap_version_id=version_id, roadmap_node_key="v2_A01"),
                Task(id=101, goal_id=2, title="昨天 A02 Pydantic",
                     status="pending", planned_date=yesterday,
                     planner_origin="roadmap", roadmap_version_id=version_id, roadmap_node_key="v2_A02"),
                Task(id=102, goal_id=2, title="今天 A03 FastAPI",
                     status="pending", planned_date=today,
                     planner_origin="roadmap", roadmap_version_id=version_id, roadmap_node_key="v2_A03"),
                Task(id=103, goal_id=2, title="昨天已完成的其他内容",
                     status="completed", planned_date=yesterday,
                     planner_origin="roadmap", roadmap_version_id=version_id, roadmap_node_key="v2_A04"),
                Task(id=104, goal_id=2, title="上个月旧版手动积压",
                     status="pending", planned_date=two_days_ago, planner_origin=None),
                Task(id=105, goal_id=2, title="昨天锁定的路线练习",
                     status="pending", planned_date=yesterday, date_locked=True,
                     planner_origin="roadmap", roadmap_version_id=version_id, roadmap_node_key="v2_A05"),
                Task(id=106, goal_id=2, title="明天课程", status="pending",
                     planned_date=today + timedelta(days=1),
                     planner_origin="roadmap", roadmap_version_id=version_id, roadmap_node_key="v2_A06"),
                Task(id=107, goal_id=2, title="旧版本孤立路线任务", status="pending",
                     planned_date=yesterday, planner_origin="roadmap", roadmap_version_id=None),
                Task(id=108, goal_id=3, title="其他账号的当日任务", status="pending", planned_date=today),
            ])
            await db.commit()

            today_list = await list_daily_tasks(day=today, db=db, current_user=alice)
            assert [t["id"] for t in today_list] == [100, 101, 105, 102]
            assert [t["is_carryover"] for t in today_list] == [True, True, True, False]
            assert today_list[0]["planned_date"] == two_days_ago.isoformat()
            assert today_list[1]["planned_date"] == yesterday.isoformat()
            # GET cannot change the database or accidentally mark a lesson completed.
            assert (await db.get(Task, 100)).planned_date == two_days_ago
            assert (await db.get(Task, 101)).status == "pending"
            assert (await db.get(Task, 105)).date_locked is True

            yesterday_list = await list_daily_tasks(day=yesterday, db=db, current_user=alice)
            assert [t["id"] for t in yesterday_list] == [100, 101, 103, 105, 107]
            assert yesterday_list[2]["is_carryover"] is False

            first = await db.get(Task, 100)
            first.status = "completed"
            await db.flush()
            after_finish = await list_daily_tasks(day=today, db=db, current_user=alice)
            assert [t["id"] for t in after_finish] == [101, 105, 102]
            other_view = await list_daily_tasks(day=today, db=db, current_user=bob)
            assert [t["id"] for t in other_view] == [108]
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_no_active_route_has_no_automatic_legacy_backlog(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "unconfirmed.db"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            user = User(id=1, username="no_route", email="no_route@invalid.test", hashed_password="x")
            db.add_all([user, Goal(id=1, user_id=1, title="未确认路线"),
                Task(id=1, goal_id=1, title="昨天普通任务", planned_date=date(2026,11,15), status="pending"),
                Task(id=2, goal_id=1, title="今天普通任务", planned_date=date(2026,11,16), status="pending")])
            await db.commit()
            got = await list_daily_tasks(day=date(2026,11,16), db=db, current_user=user)
            assert [x["id"] for x in got] == [2]
            assert got[0]["is_carryover"] is False
    finally:
        await engine.dispose()