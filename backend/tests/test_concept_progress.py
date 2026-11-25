"""F6 (10-15 revision): per-concept facts behind the progress dots.

The chapter estimate stays null (D5); these tests pin the facts that replace it:
which practice ways touched each concept, why a concept needs another look,
and which concepts were lit inside a local-day window.
"""
from datetime import datetime, timedelta
import unittest

from sqlalchemy import select

from app.models.concept import Concept, ConceptLink
from app.models.learner_model import UserConceptState
from app.models.learning_event import LearningEvent
from app.services.chapter_mastery_service import (
    compact_progress, concepts_lit_between, get_chapter_mastery, get_chapter_masteries,
)
from app.services.learner_model_service import LEARNER_MODEL_VERSION, record_evidence
from app.services.learning_event_service import record_learning_event
from app.utils.utc import utc_now_db
import test_a02_evaluation_attempts as a02


class ConceptProgressTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = a02.EvaluationAttemptTests.asyncSetUp
    asyncTearDown = a02.EvaluationAttemptTests.asyncTearDown

    async def add_concept(self, name, chapter=None, user=None):
        async with self.factory.begin() as db:
            concept = Concept(user_id=user or self.uid, name=name, name_normalized=name.lower())
            db.add(concept); await db.flush()
            db.add(ConceptLink(user_id=user or self.uid, concept_id=concept.id,
                               target_type="chapter", target_id=chapter or self.chapter))
            return concept.id

    async def evidence(self, concept, kind, score, *, at=None, user=None):
        async with self.factory.begin() as db:
            event = await record_learning_event(db, user or self.uid, "practice.answered", source="test",
                                                payload={}, dedupe_key=f"{concept}:{kind}:{score}:{at}")
            await record_evidence(db, user or self.uid, concept, kind, score=score, reliability=.6,
                                  source_event_id=event["id"], source_type="test",
                                  source_id=f"{concept}:{kind}:{score}:{at}",
                                  observed_at=at or utc_now_db())
            return event["id"]

    async def test_concepts_list_ways_in_fixed_order_and_keep_link_order(self):
        second = await self.add_concept("Magnitude")
        await self.add_concept("Direction")
        await self.evidence(self.concept, "answer", 1.0)
        await self.evidence(self.concept, "explanation", 0.9)
        await self.evidence(second, "recall", 0.8)
        async with self.factory() as db:
            projection = await get_chapter_mastery(db, self.uid, self.chapter)
        self.assertIsNone(projection["estimate"])
        self.assertEqual([c["name"] for c in projection["concepts"]], ["Vector", "Magnitude", "Direction"])
        by_name = {c["name"]: c for c in projection["concepts"]}
        self.assertEqual(by_name["Vector"]["ways"], ["explanation", "quiz"])
        self.assertEqual(by_name["Magnitude"]["ways"], ["review"])
        self.assertEqual(by_name["Direction"]["ways"], [])
        self.assertIsNone(by_name["Direction"]["last_evidence_at"])
        self.assertEqual(projection["observed_concepts"], 2)

    async def test_attention_is_missed_for_a_poor_latest_answer_and_due_wins(self):
        await self.evidence(self.concept, "answer", 1.0, at=utc_now_db() - timedelta(hours=2))
        await self.evidence(self.concept, "answer", 0.0, at=utc_now_db() - timedelta(hours=1))
        async with self.factory() as db:
            concept = (await get_chapter_mastery(db, self.uid, self.chapter))["concepts"][0]
        self.assertEqual(concept["attention"], "missed")
        async with self.factory.begin() as db:
            state = await db.scalar(select(UserConceptState).where(
                UserConceptState.user_id == self.uid, UserConceptState.concept_id == self.concept))
            state.next_review_at = utc_now_db() - timedelta(minutes=1)
        async with self.factory() as db:
            concept = (await get_chapter_mastery(db, self.uid, self.chapter))["concepts"][0]
        self.assertEqual(concept["attention"], "due")

    async def test_a_good_latest_answer_clears_missed_and_unpractised_is_never_due(self):
        await self.evidence(self.concept, "answer", 0.0, at=utc_now_db() - timedelta(hours=2))
        await self.evidence(self.concept, "answer", 1.0, at=utc_now_db() - timedelta(hours=1))
        fresh = await self.add_concept("Unseen")
        async with self.factory.begin() as db:
            db.add(UserConceptState(user_id=self.uid, concept_id=fresh, model_version=LEARNER_MODEL_VERSION,
                                    next_review_at=utc_now_db() - timedelta(days=1)))
        async with self.factory() as db:
            concepts = {c["name"]: c for c in (await get_chapter_mastery(db, self.uid, self.chapter))["concepts"]}
        self.assertIsNone(concepts["Vector"]["attention"])
        self.assertIsNone(concepts["Unseen"]["attention"])

    async def test_revoked_evidence_is_not_a_way(self):
        event_id = await self.evidence(self.concept, "answer", 1.0)
        async with self.factory.begin() as db:
            (await db.get(LearningEvent, event_id)).event_data = {"revoked": True}
        async with self.factory() as db:
            concept = (await get_chapter_mastery(db, self.uid, self.chapter))["concepts"][0]
        self.assertEqual(concept["ways"], [])

    async def test_maps_leave_concepts_out_and_compact_keeps_only_dot_facts(self):
        async with self.factory() as db:
            bulk = await get_chapter_masteries(db, self.uid)
            single = await get_chapter_mastery(db, self.uid, self.chapter)
        self.assertNotIn("concepts", bulk[self.chapter])
        compact = compact_progress(single)
        self.assertEqual(set(compact), {"chapter_id", "observed_concepts", "total_concepts",
                                        "source_counts", "reason", "concepts"})
        self.assertIsNone(compact_progress({"estimate": None, "reason": "no_chapter"}))

    async def test_lit_concepts_respect_the_window_newness_revocation_and_owner(self):
        start = utc_now_db() - timedelta(hours=3)
        end = utc_now_db() + timedelta(minutes=1)
        again = await self.add_concept("Magnitude")
        first_time = await self.add_concept("Direction")
        revoked = await self.add_concept("Revoked")
        await self.evidence(again, "answer", 1.0, at=start - timedelta(days=1))
        await self.evidence(again, "recall", 1.0, at=start + timedelta(hours=1))
        await self.evidence(first_time, "answer", 0.5, at=start + timedelta(hours=1))
        event_id = await self.evidence(revoked, "answer", 1.0, at=start + timedelta(hours=1))
        await self.evidence(self.concept, "answer", 1.0, at=end + timedelta(hours=1))
        async with self.factory.begin() as db:
            (await db.get(LearningEvent, event_id)).event_data = {"revoked": True}
        other_concept = await self.add_concept("Foreign", user=self.other)
        await self.evidence(other_concept, "answer", 1.0, at=start + timedelta(hours=1), user=self.other)
        async with self.factory() as db:
            lit = await concepts_lit_between(db, self.uid, start, end)
        self.assertEqual(len(lit), 1)
        self.assertEqual(lit[0]["chapter_id"], self.chapter)
        self.assertEqual({c["name"]: c["new"] for c in lit[0]["concepts"]},
                         {"Magnitude": False, "Direction": True})


if __name__ == "__main__":
    unittest.main()
