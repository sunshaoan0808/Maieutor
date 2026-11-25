"""Stage B: reliable time, availability, and deterministic adaptive schedule."""
from __future__ import annotations

import tempfile
import unittest
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.adaptive_schedule import (
    LearningAvailability,
    LearningDayOverride,
    ManualStudyTimeEntry,
)
from app.models.goal import Goal, Task
from app.models.learner_model import UserConceptState
from app.models.material import Chapter, Material
from app.models.pomodoro import Pomodoro
from app.models.question import ReviewSchedule
from app.models.user import User
from app.routers.goals import TaskUpdate, generate_next_week_tasks, update_task
from app.services.adaptive_schedule_service import (
    AdaptivePlanConflict,
    auto_shift_existing_tasks,
    build_adaptive_plan,
    confirm_adaptive_plan,
)
from app.services.learning_availability_service import (
    capacity_for_date,
    get_availability,
    set_day_override,
    update_availability,
)
from app.services.learning_time_aggregation_service import (
    StudyTimeConflict,
    aggregate_goal_time,
    create_manual_time,
    void_manual_time,
)
from app.services.roadmap_version_service import confirm_draft, create_draft


NOW = datetime(2026, 11, 14, 4, 0, 0)  # 12:00 Asia/Shanghai
TODAY = date(2026, 11, 14)


class StageBTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'stage-b.sqlite3'}"
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions() as db:
            db.add_all([
                User(
                    username="stage-b-alice",
                    email="stage-b-alice@example.test",
                    hashed_password="hash",
                    is_active=True,
                ),
                User(
                    username="stage-b-bob",
                    email="stage-b-bob@example.test",
                    hashed_password="hash",
                    is_active=True,
                ),
            ])
            await db.flush()
            users = (await db.scalars(select(User).order_by(User.id))).all()
            self.alice = int(users[0].id)
            self.bob = int(users[1].id)
            db.add_all([
                Goal(user_id=self.alice, title="AI Agent 应用开发", status="active"),
                Goal(user_id=self.bob, title="AI Agent 应用开发", status="active"),
            ])
            await db.commit()
            goals = (await db.scalars(select(Goal).order_by(Goal.id))).all()
            self.alice_goal = int(goals[0].id)
            self.bob_goal = int(goals[1].id)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def _confirm_route(self, db, user_id=None, goal_id=None):
        user_id = user_id or self.alice
        goal_id = goal_id or self.alice_goal
        draft = await create_draft(
            db,
            user_id,
            goal_id=goal_id,
            diagnostic_run_id=None,
            direction_key="ai_application",
            use_ai_summary=False,
        )
        return await confirm_draft(
            db,
            user_id,
            draft["id"],
            expected_revision=draft["revision"],
            preview_hash=draft["preview_hash"],
            auto_shift_unlocked=False,
        )

    async def _set_budget(self, db, minutes=120):
        return await update_availability(
            db,
            self.alice,
            self.alice_goal,
            time_zone="Asia/Shanghai",
            default_minutes=minutes,
            weekday_minutes={},
            auto_shift_unlocked=False,
            expected_revision=None,
        )

    async def _confirm_plan(self, db, *, auto_shift=False):
        await self._confirm_route(db)
        await self._set_budget(db, 120)
        with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
            preview = await build_adaptive_plan(
                db,
                self.alice,
                self.alice_goal,
                from_date=TODAY,
                days=7,
            )
            result = await confirm_adaptive_plan(
                db,
                self.alice,
                self.alice_goal,
                from_date=TODAY,
                days=7,
                preview_hash=preview["preview_hash"],
                auto_shift_unlocked=auto_shift,
            )
        await db.flush()
        return preview, result

    async def test_default_budget_and_day_overrides_never_rewrite_baseline(self):
        async with self.sessions() as db:
            initial = await get_availability(db, self.alice, self.alice_goal)
            self.assertEqual(initial["default_minutes"], 120)
            self.assertFalse(initial["persisted"])

            saved = await self._set_budget(db, 120)
            self.assertEqual(saved["default_minutes"], 120)
            await set_day_override(
                db,
                self.alice,
                self.alice_goal,
                TODAY,
                available_minutes=60,
                expected_revision=None,
            )
            await set_day_override(
                db,
                self.alice,
                self.alice_goal,
                TODAY + timedelta(days=2),
                available_minutes=240,
                expected_revision=None,
            )
            after = await get_availability(db, self.alice, self.alice_goal)
            self.assertEqual(after["default_minutes"], 120)
            rows = (await db.scalars(select(LearningDayOverride).where(
                LearningDayOverride.goal_id == self.alice_goal
            ))).all()
            overrides = {row.local_date: row.available_minutes for row in rows}
            self.assertEqual(capacity_for_date(after, TODAY, overrides), 60)
            self.assertEqual(capacity_for_date(after, TODAY + timedelta(days=1), overrides), 120)
            self.assertEqual(capacity_for_date(after, TODAY + timedelta(days=2), overrides), 240)

    async def test_adaptive_plan_requires_confirmed_stage_a_route(self):
        async with self.sessions() as db:
            await self._set_budget(db)
            with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
                with self.assertRaises(AdaptivePlanConflict) as cm:
                    await build_adaptive_plan(
                        db,
                        self.alice,
                        self.alice_goal,
                        from_date=TODAY,
                        days=7,
                    )
            self.assertEqual(cm.exception.code, "CONFIRMED_ROADMAP_REQUIRED")
            self.assertEqual(await db.scalar(select(func.count()).select_from(Task)), 0)

    async def test_confirm_creates_only_planner_owned_pending_tasks_and_blocks_legacy_planner(self):
        async with self.sessions() as db:
            preview, confirmed = await self._confirm_plan(db)
            self.assertGreater(len(preview["changes"]["create_tasks"]), 0)
            self.assertGreater(len(confirmed["created_tasks"]), 0)
            self.assertEqual(confirmed["planning_mode"], "adaptive")
            tasks = (await db.scalars(select(Task).where(
                Task.goal_id == self.alice_goal
            ))).all()
            self.assertTrue(tasks)
            self.assertTrue(all(task.planner_origin == "roadmap" for task in tasks))
            self.assertTrue(all(task.status == "pending" for task in tasks))
            self.assertTrue(all(task.estimated_minutes == 60 for task in tasks))
            self.assertEqual(
                await db.scalar(select(func.count()).select_from(UserConceptState)),
                0,
            )

            user = await db.get(User, self.alice)
            with self.assertRaises(HTTPException) as cm:
                await generate_next_week_tasks(
                    self.alice_goal,
                    db=db,
                    current_user=user,
                )
            self.assertEqual(cm.exception.status_code, 409)

    async def test_missing_a_day_resumes_the_same_unfinished_route_tasks_before_new_lessons(self):
        async with self.sessions() as db:
            await self._confirm_plan(db)
            yesterday_tasks = (await db.scalars(select(Task).where(
                Task.goal_id == self.alice_goal, Task.planned_date == TODAY,
                Task.planner_origin == 'roadmap',
            ).order_by(Task.id))).all()
            self.assertGreaterEqual(len(yesterday_tasks), 1)
            first = yesterday_tasks[0]
            first_id = first.id
            first_title = first.title
            tomorrow = TODAY + timedelta(days=1)
            with patch('app.services.adaptive_schedule_service.utc_now_db', return_value=NOW + timedelta(days=1)):
                preview = await build_adaptive_plan(
                    db, self.alice, self.alice_goal, from_date=tomorrow, days=7,
                )
                moved = {m['task_id']: m for m in preview['changes']['move_tasks']}
                self.assertIn(first_id, moved)
                self.assertEqual(moved[first_id]['from_date'], TODAY.isoformat())
                self.assertEqual(moved[first_id]['to_date'], tomorrow.isoformat())
                self.assertEqual(preview['next_action']['task_id'], first_id)
                self.assertEqual(preview['next_action']['title'], first_title)
                # The preview does not secretly move dates or mark courses done.
                self.assertEqual((await db.get(Task, first_id)).planned_date, TODAY)
                self.assertEqual((await db.get(Task, first_id)).status, 'pending')
                result = await confirm_adaptive_plan(
                    db, self.alice, self.alice_goal, from_date=tomorrow,
                    days=7, preview_hash=preview['preview_hash'], auto_shift_unlocked=False,
                )
                self.assertTrue(any(item['id'] == first_id for item in result['moved_tasks']))
                self.assertEqual((await db.get(Task, first_id)).planned_date, tomorrow)
                self.assertEqual((await db.get(Task, first_id)).status, 'pending')

    async def test_actual_60_or_240_minutes_never_changes_default_120_or_completes_task(self):
        async with self.sessions() as db:
            await self._confirm_plan(db)
            task = await db.scalar(select(Task).where(
                Task.goal_id == self.alice_goal,
                Task.planner_origin == "roadmap",
            ).order_by(Task.id))
            self.assertIsNotNone(task)

            db.add(Pomodoro(
                user_id=self.alice,
                task_id=task.id,
                started_at=datetime(2026, 11, 14, 1, 0, 0),
                ended_at=datetime(2026, 11, 14, 2, 0, 0),
                planned_duration=60,
                actual_duration=60,
                duration=60,
                record_origin="recorded",
                time_basis="utc",
                completed=False,
                stop_reason="interrupted",
                client_record_id="stage-b-60",
            ))
            await db.flush()
            with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
                plan_60 = await build_adaptive_plan(
                    db, self.alice, self.alice_goal, from_date=TODAY, days=7
                )
            self.assertEqual(plan_60["availability"]["default_minutes"], 120)
            self.assertEqual(plan_60["today"]["budget_minutes"], 120)
            self.assertEqual(plan_60["today"]["actual_minutes"], 60)
            self.assertEqual(plan_60["today"]["remaining_capacity_minutes"], 60)
            self.assertNotEqual(task.status, "completed")

            db.add(Pomodoro(
                user_id=self.alice,
                task_id=task.id,
                started_at=datetime(2026, 11, 14, 2, 0, 0),
                ended_at=datetime(2026, 11, 14, 5, 0, 0),
                planned_duration=60,
                actual_duration=180,
                duration=180,
                record_origin="recorded",
                time_basis="utc",
                completed=False,
                stop_reason="interrupted",
                client_record_id="stage-b-extra-180",
            ))
            await db.flush()
            with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
                plan_240 = await build_adaptive_plan(
                    db, self.alice, self.alice_goal, from_date=TODAY, days=7
                )
            self.assertEqual(plan_240["availability"]["default_minutes"], 120)
            self.assertEqual(plan_240["today"]["actual_minutes"], 240)
            self.assertEqual(plan_240["today"]["remaining_capacity_minutes"], 0)
            self.assertEqual(plan_240["changes"]["route_blocked_by"]["task_id"], int(task.id))
            self.assertEqual(plan_240["changes"]["move_tasks"], [])
            await db.refresh(task)
            self.assertNotEqual(task.status, "completed")

    async def test_planned_only_legacy_time_is_unknown_not_zero_or_actual(self):
        async with self.sessions() as db:
            task = Task(goal_id=self.alice_goal, title="legacy task", status="pending")
            db.add(task)
            await db.flush()
            db.add(Pomodoro(
                user_id=self.alice,
                task_id=task.id,
                started_at=datetime(2026, 11, 14, 1, 0, 0),
                ended_at=datetime(2026, 11, 14, 2, 0, 0),
                planned_duration=60,
                actual_duration=None,
                duration=60,
                record_origin="legacy",
                time_basis="utc",
                completed=True,
                client_record_id="legacy-planned-only",
            ))
            await db.flush()
            summary = await aggregate_goal_time(
                db,
                self.alice,
                self.alice_goal,
                start=TODAY,
                end=TODAY,
                time_zone="Asia/Shanghai",
            )
            self.assertEqual(summary["daily"][0]["actual_minutes"], 0)
            self.assertEqual(summary["unknown_actual_records"], 1)
            self.assertNotIn(str(task.id), summary["task_minutes"])

    async def test_cross_midnight_recorded_time_is_split_by_local_day_without_duplication(self):
        async with self.sessions() as db:
            task = Task(goal_id=self.alice_goal, title="night task", status="pending")
            db.add(task)
            await db.flush()
            db.add(Pomodoro(
                user_id=self.alice,
                task_id=task.id,
                started_at=datetime(2026, 11, 14, 15, 30, 0),
                ended_at=datetime(2026, 11, 14, 17, 30, 0),
                planned_duration=120,
                actual_duration=120,
                duration=120,
                record_origin="recorded",
                time_basis="utc",
                completed=True,
                client_record_id="cross-midnight",
            ))
            await db.flush()
            summary = await aggregate_goal_time(
                db,
                self.alice,
                self.alice_goal,
                start=TODAY,
                end=TODAY + timedelta(days=1),
                time_zone="Asia/Shanghai",
            )
            by_day = {item["local_date"]: item["actual_minutes"] for item in summary["daily"]}
            self.assertEqual(by_day["2026-11-14"], 30)
            self.assertEqual(by_day["2026-11-15"], 90)
            self.assertEqual(sum(by_day.values()), 120)

    async def test_manual_time_is_idempotent_revocable_and_conservative_about_overlap(self):
        async with self.sessions() as db:
            await self._confirm_route(db)
            await self._set_budget(db)
            first = await create_manual_time(
                db,
                self.alice,
                goal_id=self.alice_goal,
                task_id=None,
                roadmap_node_key=None,
                local_date=TODAY + timedelta(days=2),
                started_at=None,
                ended_at=None,
                minutes=45,
                note="补记阅读",
                client_record_id=str(uuid.uuid4()),
            )
            replay = await create_manual_time(
                db,
                self.alice,
                goal_id=self.alice_goal,
                task_id=None,
                roadmap_node_key=None,
                local_date=TODAY + timedelta(days=2),
                started_at=None,
                ended_at=None,
                minutes=45,
                note="补记阅读",
                client_record_id=first["entry"]["client_record_id"],
            )
            self.assertTrue(first["created"])
            self.assertFalse(replay["created"])
            with self.assertRaises(StudyTimeConflict) as cm:
                await create_manual_time(
                    db,
                    self.alice,
                    goal_id=self.alice_goal,
                    task_id=None,
                    roadmap_node_key=None,
                    local_date=TODAY + timedelta(days=2),
                    started_at=None,
                    ended_at=None,
                    minutes=30,
                    note=None,
                    client_record_id=str(uuid.uuid4()),
                )
            self.assertEqual(cm.exception.code, "MANUAL_TIME_DATE_TOTAL_NEEDS_INTERVAL")

            voided = await void_manual_time(db, self.alice, first["entry"]["id"])
            self.assertIsNotNone(voided["voided_at"])
            second = await create_manual_time(
                db,
                self.alice,
                goal_id=self.alice_goal,
                task_id=None,
                roadmap_node_key=None,
                local_date=TODAY + timedelta(days=2),
                started_at=None,
                ended_at=None,
                minutes=30,
                note=None,
                client_record_id=str(uuid.uuid4()),
            )
            self.assertTrue(second["created"])

    async def test_manual_interval_cannot_double_count_recorded_pomodoro(self):
        async with self.sessions() as db:
            task = Task(goal_id=self.alice_goal, title="timed", status="pending")
            db.add(task)
            await db.flush()
            db.add(Pomodoro(
                user_id=self.alice,
                task_id=task.id,
                started_at=datetime(2026, 11, 14, 1, 0, 0),
                ended_at=datetime(2026, 11, 14, 2, 0, 0),
                planned_duration=60,
                actual_duration=60,
                duration=60,
                record_origin="recorded",
                time_basis="utc",
                completed=True,
                client_record_id="overlap-source",
            ))
            await db.flush()
            with self.assertRaises(StudyTimeConflict) as cm:
                await create_manual_time(
                    db,
                    self.alice,
                    goal_id=self.alice_goal,
                    task_id=task.id,
                    roadmap_node_key=None,
                    local_date=None,
                    started_at=datetime(2026, 11, 14, 1, 30, 0),
                    ended_at=datetime(2026, 11, 14, 2, 30, 0),
                    minutes=None,
                    note=None,
                    client_record_id=str(uuid.uuid4()),
                )
            self.assertEqual(cm.exception.code, "MANUAL_TIME_OVERLAPS_POMODORO")

    async def test_user_edit_of_planner_date_locks_it_against_auto_shift(self):
        async with self.sessions() as db:
            await self._confirm_plan(db, auto_shift=True)
            task = await db.scalar(select(Task).where(
                Task.goal_id == self.alice_goal,
                Task.planner_origin == "roadmap",
            ).order_by(Task.id))
            user = await db.get(User, self.alice)
            new_date = (task.planned_date or TODAY) + timedelta(days=3)
            result = await update_task(
                int(task.id),
                TaskUpdate(planned_date=new_date),
                if_match=None,
                idempotency_key=None,
                db=db,
                current_user=user,
            )
            self.assertTrue(result["date_locked"])
            await db.refresh(task)
            self.assertTrue(task.date_locked)
            locked_date = task.planned_date

            db.add(Pomodoro(
                user_id=self.alice,
                task_id=task.id,
                started_at=datetime(2026, 11, 14, 1, 0, 0),
                ended_at=datetime(2026, 11, 14, 2, 0, 0),
                planned_duration=60,
                actual_duration=60,
                duration=60,
                record_origin="recorded",
                time_basis="utc",
                completed=False,
                stop_reason="interrupted",
                client_record_id="lock-shift-evidence",
            ))
            await db.flush()
            with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
                await auto_shift_existing_tasks(db, self.alice, self.alice_goal)
            await db.refresh(task)
            self.assertEqual(task.planned_date, locked_date)



    async def test_estimate_calibration_requires_three_completed_recorded_samples(self):
        async with self.sessions() as db:
            await self._confirm_route(db)
            await self._set_budget(db)

            async def add_sample(index: int, minutes: int):
                task = Task(
                    goal_id=self.alice_goal,
                    title=f"completed sample {index}",
                    task_type="learn",
                    planner_origin="roadmap",
                    status="completed",
                )
                db.add(task)
                await db.flush()
                db.add(Pomodoro(
                    user_id=self.alice,
                    task_id=task.id,
                    started_at=datetime(2026, 11, 10, index, 0, 0),
                    ended_at=datetime(2026, 11, 10, index, minutes, 0)
                    if minutes < 60 else datetime(2026, 11, 10, index + 1, 0, 0),
                    planned_duration=minutes,
                    actual_duration=minutes,
                    duration=minutes,
                    record_origin="recorded",
                    time_basis="utc",
                    completed=True,
                    client_record_id=f"estimate-sample-{index}",
                ))
                await db.flush()

            await add_sample(1, 30)
            await add_sample(2, 50)
            with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
                two_sample_plan = await build_adaptive_plan(
                    db, self.alice, self.alice_goal, from_date=TODAY, days=7
                )
            learn_creates = [
                item for item in two_sample_plan["changes"]["create_tasks"]
                if item["task_type"] == "learn"
            ]
            self.assertTrue(learn_creates)
            self.assertEqual(learn_creates[0]["estimated_minutes"], 60)
            self.assertEqual(learn_creates[0]["estimate_source"], "roadmap_default_v1")
            self.assertEqual(two_sample_plan["estimate_model"]["learn"]["sample_count"], 2)

            await add_sample(3, 70)
            with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
                three_sample_plan = await build_adaptive_plan(
                    db, self.alice, self.alice_goal, from_date=TODAY, days=7
                )
            learn_creates = [
                item for item in three_sample_plan["changes"]["create_tasks"]
                if item["task_type"] == "learn"
            ]
            self.assertTrue(learn_creates)
            self.assertEqual(learn_creates[0]["estimated_minutes"], 50)
            self.assertIn("completed_task_median_v1:learn:n3", learn_creates[0]["estimate_source"])
            self.assertEqual(three_sample_plan["estimate_model"]["learn"]["median_minutes"], 50)

    async def test_goal_due_review_is_first_action_and_fsrs_due_date_is_unchanged(self):
        async with self.sessions() as db:
            material = Material(user_id=self.alice, title="Agent material")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="Tool Calling")
            db.add(chapter)
            await db.flush()
            goal = await db.get(Goal, self.alice_goal)
            goal.material_id = material.id
            await db.flush()

            await self._confirm_route(db)
            await self._set_budget(db)
            due_at = datetime(2026, 11, 13, 4, 0, 0)
            review = ReviewSchedule(
                user_id=self.alice,
                item_type="chapter",
                item_id=chapter.id,
                scheduled_date=due_at,
                status="pending",
                is_archived=False,
            )
            db.add(review)
            await db.flush()
            review_id = int(review.id)

            with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
                preview = await build_adaptive_plan(
                    db, self.alice, self.alice_goal, from_date=TODAY, days=7
                )
            self.assertEqual(preview["goal_review_due_count"], 1)
            self.assertEqual(preview["next_action"]["kind"], "due_review")
            self.assertEqual(preview["next_action"]["review_schedule_id"], review_id)
            first_review_block = next(
                block
                for day in preview["daily"]
                for block in day["blocks"]
                if block["kind"] == "due_review"
            )
            self.assertIsNone(first_review_block["block_minutes"])
            self.assertEqual(first_review_block["estimate_status"], "review_time_unknown")
            self.assertIsNone(preview["eta"]["estimated_finish_date"])
            self.assertIn("复习耗时", preview["eta"]["reason"])
            review_day = next(
                day for day in preview["daily"]
                if any(block["kind"] == "due_review" for block in day["blocks"])
            )
            self.assertFalse(any(
                block["kind"] == "roadmap_task" for block in review_day["blocks"]
            ))

            # Keep confirmation in the same deterministic clock as the preview.
            # Otherwise this fixture starts failing as real calendar time advances.
            with patch("app.services.adaptive_schedule_service.utc_now_db", return_value=NOW):
                await confirm_adaptive_plan(
                    db,
                    self.alice,
                    self.alice_goal,
                    from_date=TODAY,
                    days=7,
                    preview_hash=preview["preview_hash"],
                    auto_shift_unlocked=False,
                )
            await db.refresh(review)
            self.assertEqual(review.scheduled_date, due_at)
            self.assertEqual(review.status, "pending")

    async def test_date_total_manual_entry_ignores_adjacent_local_day_pomodoro(self):
        async with self.sessions() as db:
            task = Task(goal_id=self.alice_goal, title="next-day timer", status="pending")
            db.add(task)
            await db.flush()
            # 16:00 UTC on Nov 14 is 00:00 Nov 15 in Asia/Shanghai.
            db.add(Pomodoro(
                user_id=self.alice,
                task_id=task.id,
                started_at=datetime(2026, 11, 14, 16, 0, 0),
                ended_at=datetime(2026, 11, 14, 17, 0, 0),
                planned_duration=60,
                actual_duration=60,
                duration=60,
                record_origin="recorded",
                time_basis="utc",
                completed=True,
                client_record_id="adjacent-local-day",
            ))
            await db.flush()
            await self._set_budget(db)
            created = await create_manual_time(
                db,
                self.alice,
                goal_id=self.alice_goal,
                task_id=None,
                roadmap_node_key=None,
                local_date=TODAY,
                started_at=None,
                ended_at=None,
                minutes=20,
                note="same UTC date but previous local day",
                client_record_id=str(uuid.uuid4()),
            )
            self.assertTrue(created["created"])
            self.assertEqual(created["entry"]["local_date"], "2026-11-14")

    async def test_other_user_cannot_read_or_write_availability_or_time(self):
        async with self.sessions() as db:
            with self.assertRaises(HTTPException) as cm:
                await get_availability(db, self.bob, self.alice_goal)
            self.assertEqual(cm.exception.status_code, 404)
            with self.assertRaises(HTTPException) as cm2:
                await create_manual_time(
                    db,
                    self.bob,
                    goal_id=self.alice_goal,
                    task_id=None,
                    roadmap_node_key=None,
                    local_date=TODAY,
                    started_at=None,
                    ended_at=None,
                    minutes=20,
                    note=None,
                    client_record_id=str(uuid.uuid4()),
                )
            self.assertEqual(cm2.exception.status_code, 404)
