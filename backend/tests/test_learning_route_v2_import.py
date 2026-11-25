"""Approved V2 has exactly 30 nodes, no invented mastery and no old-task writes."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.models  # noqa
from app.database import Base
from app.models.goal import Goal, Task
from app.models.user import User
from app.models.learning_roadmap import LearningRoadmapVersion
from scripts.activate_learning_route_v2 import execute

DATA = json.loads(
    (Path(__file__).resolve().parents[2] /
     "docs/learning/2026-11-15_ai-application-engineering-route-v2-structured.json")
    .read_text(encoding="utf-8")
)


@pytest.mark.asyncio
async def test_v2_dry_run_and_confirm_preserve_old_tasks(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "import-v2.db"))
    try:
        async with engine.begin() as con:
            await con.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add(User(id=1, username="learning_owner", email="learner@test.invalid",
                        hashed_password="hash", is_active=True))
            db.add(Goal(id=2, user_id=1, title="AI 应用开发求职学习路线 V1（JH 驱动）"))
            db.add(Task(id=5, goal_id=2, title="V1 Tool Calling 旧任务",
                        status="in_progress", roadmap_node_key=None))
            await db.commit()

        with patch("scripts.activate_learning_route_v2.async_session_maker", sessions):
            preview = await execute(DATA, user_id=1, goal_id=2, expected_active=0, apply=False)
            assert preview["mode"] == "dry-run"
            assert preview["counts"] == [6, 6, 6, 4, 5, 3]
            assert preview["required"] == 25 and preview["mastered"] == 0
            assert preview["next_node"] == "v2_A02"

            async with sessions() as db:
                assert (await db.scalars(select(LearningRoadmapVersion))).all() == []
                task = await db.get(Task, 5)
                assert task.title == "V1 Tool Calling 旧任务"

            completed = await execute(DATA, user_id=1, goal_id=2, expected_active=0, apply=True)
            assert completed["confirmed"]
            assert completed["live_next_node"] == "v2_A02"
            assert completed["task_count_after"] == 1
            async with sessions() as db:
                saved = (await db.scalars(select(LearningRoadmapVersion))).one()
                assert saved.status == "active"
                stages = saved.stages_nodes_snapshot["stages"]
                assert len(stages) == 6
                assert sum(n["required"] for s in stages for n in s["nodes"]) == 25
                assert all(n["status"] == "needs_diagnosis" for s in stages for n in s["nodes"])
                assert all(n["evidence_counts"]["direct"] == 0 for s in stages for n in s["nodes"])
                assert [n["key"] for s in stages for n in s["nodes"] if n["key"] == "v2_I01"] == ["v2_I01"]
                assert next(n for s in stages for n in s["nodes"] if n["key"] == "v2_I01")["confirmed_prerequisites"] == ["v2_D04"]
                assert all(n["required"] is False for n in stages[4]["nodes"])
            with pytest.raises(RuntimeError, match="active version changed"):
                await execute(DATA, user_id=1, goal_id=2, expected_active=0, apply=True)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_v2_import_refuses_wrong_user_or_goal_and_bad_count(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "bad-v2.db"))
    try:
        async with engine.begin() as con:
            await con.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add(User(id=1, username="learning_owner", email="learning_owner@invalid.test",
                        hashed_password="hash"))
            db.add(Goal(id=2, user_id=1, title="AI Agent"))
            await db.commit()
        with patch("scripts.activate_learning_route_v2.async_session_maker", sessions):
            with pytest.raises(RuntimeError, match="wrong owner"):
                await execute(DATA, user_id=9, goal_id=2)
            changed = json.loads(json.dumps(DATA))
            changed["stages"][0]["nodes"].pop()
            with pytest.raises(RuntimeError, match="30-node"):
                await execute(changed, user_id=1, goal_id=2)
    finally:
        await engine.dispose()
