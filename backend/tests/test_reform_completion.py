"""Completion retries and goal boundaries, using the lesson API temporary database."""
import asyncio
import unittest

from sqlalchemy import select

import test_lessons_api as lessons
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent


class CompletionTests(unittest.IsolatedAsyncioTestCase):
    headers = lessons.LessonsApiTests.headers
    create_material = lessons.LessonsApiTests.create_material
    create_goal = lessons.LessonsApiTests.create_goal
    create_task = lessons.LessonsApiTests.create_task
    asyncTearDown = lessons.LessonsApiTests.asyncTearDown

    async def asyncSetUp(self):
        await lessons.LessonsApiTests.asyncSetUp(self)
        self.material, (self.chapter,) = await self.create_material(
            self.user_id, "Course", [("Only", 0, "Text")],
        )
        self.goal = await self.create_goal(self.material, self.chapter)
        self.task = await self.create_task(self.goal, self.chapter)
        self.url = f"/api/lessons/chapters/{self.chapter}/complete"

    async def finish(self, goal=None):
        params = {} if goal is None else {"goal_id": goal}
        response = await self.client.post(self.url, headers=self.auth, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_practice_link_scope(self):
        async def target(goal=None):
            response = await self.client.get(self.url.replace('/complete', '/bundle'),
                headers=self.auth, params={'goal_id': goal} if goal else {})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['lesson'].get('practice_task_id')

        other = await self.create_goal(self.material, self.chapter)
        await self.create_task(other, self.chapter)
        await self.create_task(self.goal, self.chapter, status='completed')
        self.assertIsNone(await target())
        self.assertEqual(await target(self.goal), self.task)
        await self.create_task(self.goal, self.chapter, status='in_progress')
        self.assertIsNone(await target(self.goal))

    async def test_reload_scoped(self):
        await self.finish(self.goal)
        await self.create_goal(self.material, self.chapter)
        for suffix in ('', '/bundle'):
            resp = await self.client.get(self.url.removesuffix('/complete') + suffix,
                                         params={'goal_id': self.goal}, headers=self.auth)
            self.assertEqual(resp.status_code, 200)
            payload = resp.json()
            self.assertEqual((payload['lesson'] if suffix else payload)['progress']['percent'], 100)

    async def test_folder_finish(self):
        from app.models.material import Material
        async with self.factory.begin() as db:
            goal = await db.get(Goal, self.goal)
            goal.material_id = None
            goal.folder_path = 'SMT'
            (await db.get(Material, self.material)).title = 'SMT/Course'
        self.assertEqual((await self.finish(self.goal))['completed_task_ids'], [self.task])
        async with self.factory() as db:
            self.assertEqual((await db.get(Goal, self.goal)).status, 'active')

    async def test_last_lesson_retry(self):
        first = await self.finish()
        again = await self.finish()
        self.assertEqual(first["progress"]["percent"], 100)
        self.assertEqual(again["progress"], first["progress"])
        self.assertEqual(again["completed_task_ids"], [])

    async def test_concurrent_last_lesson(self):
        results = await asyncio.gather(self.finish(), self.finish())
        self.assertEqual([x["progress"]["percent"] for x in results], [100, 100])
        self.assertEqual([i for x in results for i in x["completed_task_ids"]], [self.task])
        async with self.factory() as db:
            events = await db.scalars(select(LearningEvent.task_id).where(
                LearningEvent.event_type == "task.completed"))
            self.assertEqual(events.all(), [self.task])

    async def test_explicit_goal_and_retry_do_not_switch(self):
        other = await self.create_goal(self.material, self.chapter)
        task = await self.create_task(other, self.chapter)
        self.assertEqual((await self.finish(self.goal))["completed_task_ids"], [self.task])
        self.assertEqual((await self.finish(self.goal))["completed_task_ids"], [])
        async with self.factory() as db:
            self.assertEqual((await db.get(Goal, self.goal)).status, "completed")
            self.assertEqual((await db.get(Goal, other)).status, "active")
            self.assertEqual((await db.get(Task, task)).status, "pending")

    async def test_ambiguous_request_needs_goal(self):
        await self.create_goal(self.material, self.chapter)
        response = await self.client.post(self.url, headers=self.auth)
        self.assertEqual(response.status_code, 409)

    async def test_unrelated_goal_never_falls_back(self):
        material, _ = await self.create_material(self.user_id, "Other", [])
        unrelated = await self.create_goal(material, None)
        foreign = await self.create_goal(self.material, self.chapter)
        async with self.factory.begin() as db:
            (await db.get(Goal, foreign)).user_id = self.other_id
        for goal in (unrelated, foreign):
            response = await self.client.post(self.url, headers=self.auth, params={"goal_id": goal})
            self.assertEqual(response.status_code, 404)

    async def test_no_active_goal_leaves_residual_tasks_alone(self):
        paused = await self.create_goal(self.material, self.chapter)
        task = await self.create_task(paused, self.chapter)
        async with self.factory.begin() as db:
            (await db.get(Goal, self.goal)).status = "completed"
            (await db.get(Goal, paused)).status = "paused"
        self.assertEqual((await self.finish())["completed_task_ids"], [])
        self.assertEqual((await self.finish(paused))["completed_task_ids"], [])
        async with self.factory() as db:
            for tid in (task, self.task):
                self.assertEqual((await db.get(Task, tid)).status, "pending")

    async def test_legacy_ref_and_pilot_gate(self):
        pilot = await self.create_task(self.goal, None)
        bad = await self.create_task(self.goal, None)
        async with self.factory.begin() as db:
            legacy = await db.get(Task, self.task)
            legacy.chapter_id = None
            legacy.source_ref = {"chapter_id": str(self.chapter)}
            gated = await db.get(Task, pilot)
            gated.source_ref = {"chapter_id": self.chapter}
            gated.roadmap_node_key = "solder-test"
            (await db.get(Task, bad)).source_ref = {"chapter_id": "bad"}
        self.assertEqual((await self.finish())["completed_task_ids"], [self.task])
        async with self.factory() as db:
            self.assertEqual((await db.get(Task, pilot)).status, "pending")
            self.assertEqual((await db.get(Task, bad)).status, "pending")
            self.assertEqual(await db.scalar(select(LearningEvent.chapter_id).where(
                LearningEvent.event_type == "task.completed")), self.chapter)
