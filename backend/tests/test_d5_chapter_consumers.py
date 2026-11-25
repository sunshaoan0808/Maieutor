"""D5 formal consumers share the same pure projection; legacy is never 0%."""
import unittest
from sqlalchemy import select, event
from app.models.material import Chapter
from app.models.concept import ConceptLink
from app.models.learner_model import LearnerEvidence
from app.models.learning_event import LearningEvent
from app.services.chapter_mastery_service import get_chapter_masteries
from app.services.learner_model_service import record_evidence, recompute_concept_state
from app.services.learning_event_service import record_learning_event
from app.routers.materials import router as materials_router
import test_a02_evaluation_attempts as a02


class ChapterConsumerTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = a02.EvaluationAttemptTests.asyncSetUp
    asyncTearDown = a02.EvaluationAttemptTests.asyncTearDown

    async def test_all_formal_chapter_consumers_withhold_unverified_legacy_score(self):
        self.app.include_router(materials_router, prefix="/api/materials")
        detail = (await self.client.get(f"/api/learning/chapters/{self.chapter}/mastery")).json()
        map_response = await self.client.get("/api/learning/mastery-map")
        self.assertEqual(map_response.status_code, 200, map_response.text)
        material = map_response.json()["materials"][0]
        self.assertIsNone(material["average_mastery"])
        self.assertIsNone(material["chapters"][0]["mastery_level"])
        self.assertEqual(material["chapters"][0]["band"], "unknown")
        self.assertEqual(map_response.json()["weak_points"], [])
        progress = await self.client.get("/api/learning/progress-engine?include_non_textbook=true")
        self.assertEqual(progress.status_code, 200, progress.text)
        data = progress.json()
        self.assertIsNone(data["total_progress"])
        item = data["materials"][0]
        for key in ("chapter_progress", "chapter_completion", "overall_progress"):
            self.assertIsNone(item[key], key)
        self.assertEqual(item["chapter_items"][0]["mastery_projection"]["model_version"], detail["model_version"])
        chapters = await self.client.get(f"/api/materials/{self.material}/chapters")
        self.assertEqual(chapters.status_code, 200, chapters.text)
        self.assertIsNone(chapters.json()[0]["mastery_level"])
        self.assertEqual(chapters.json()[0]["mastery_projection"]["reason"], detail["reason"])
        plan = await self.client.get(f"/api/learning/progress-engine/materials/{self.material}/plan")
        self.assertEqual(plan.status_code, 200, plan.text)
        self.assertIsNone(plan.json()["chapter_path"][0]["mastery_level"])
        self.assertEqual(plan.json()["chapter_path"][0]["priority"], "unverified")
        async with self.factory() as db:
            self.assertEqual((await db.get(Chapter, self.chapter)).mastery_level, 37)
        # A generated proposal remains valid with unknown mastery.
        proposal = await self.client.post(f"/api/learning/progress-engine/materials/{self.material}/generate-7day-plan")
        self.assertEqual(proposal.status_code, 200, proposal.text)

    async def test_map_projection_query_count_is_bounded_as_chapters_grow(self):
        async with self.factory.begin() as db:
            for index in range(40):
                chapter = Chapter(material_id=self.material, title=f"Part {index}", mastery_level=99)
                db.add(chapter); await db.flush()
                db.add(ConceptLink(user_id=self.uid, concept_id=self.concept,
                                   target_type="chapter", target_id=chapter.id))
        queries = []
        def capture(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                queries.append(statement)
        event.listen(self.engine.sync_engine, "before_cursor_execute", capture)
        try:
            async with self.factory() as db:
                data = await get_chapter_masteries(db, self.uid)
                self.assertEqual(len(data), 41)
                self.assertTrue(all(value["estimate"] is None for value in data.values()))
            self.assertEqual(len(queries), 4)
        finally:
            event.remove(self.engine.sync_engine, "before_cursor_execute", capture)

    async def test_revoked_evidence_disappears_after_concept_recompute(self):
        async with self.factory.begin() as db:
            recorded = await record_learning_event(db, self.uid, "practice.answered", source="test", payload={})
            await record_evidence(db, self.uid, self.concept, "answer", score=1, reliability=.6,
                                  source_event_id=recorded["id"], source_type="test")
            before = (await get_chapter_masteries(db, self.uid))[self.chapter]
            self.assertEqual(before["observed_concepts"], 1)
            original = await db.get(LearningEvent, recorded["id"])
            original.event_data = {"revoked": True}
            evidence = await db.scalar(select(LearnerEvidence).where(
                LearnerEvidence.source_event_id == recorded["id"]))
            await db.delete(evidence); await db.flush()
            await recompute_concept_state(db, self.uid, self.concept)
            after = (await get_chapter_masteries(db, self.uid))[self.chapter]
            self.assertEqual(after["observed_concepts"], 0)
            self.assertEqual(after["source_counts"]["quiz"], 0)
            self.assertIsNone(after["estimate"])
