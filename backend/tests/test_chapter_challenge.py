"""Five-question interactive chapter challenge contract tests."""
import asyncio
import copy
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, Header
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.concept import Concept, ConceptLink
from app.models.learner_model import LearnerEvidence
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.user import User
from app.routers.chapter_quiz import router
from app.services import chapter_challenge_service as service
from app.services.chapter_challenge_ai import (
    _build_prompt,
    is_outline_only_content,
    validate_generated_challenge,
)
from app.utils.utc import to_utc_iso, utc_now_db

TYPES = ("single_choice", "fill_blank", "ordering", "matching", "spot_error")
FORBIDDEN_KEYS = {
    "correct_index",
    "accepted_answers",
    "steps",
    "pairs",
    "wrong_index",
    "correct_order",
    "correct_map",
    "explanation",
    "hint",
    "source_quote",
    "reference_answer",
}


def collect_keys(value, keys):
    if isinstance(value, dict):
        keys.update(value.keys())
        for item in value.values():
            collect_keys(item, keys)
    elif isinstance(value, list):
        for item in value:
            collect_keys(item, keys)


class ChapterChallengeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "challenge.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        app = FastAPI()
        app.include_router(router)

        async def db_dep():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        async def user_dep(x_user: int = Header()):
            return SimpleNamespace(id=x_user)

        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = user_dep
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(
                username="challenge-owner",
                email="challenge-owner@example.test",
                hashed_password="hash",
            )
            other = User(
                username="challenge-other",
                email="challenge-other@example.test",
                hashed_password="hash",
            )
            db.add_all([owner, other])
            await db.flush()
            self.uid, self.other = owner.id, other.id
            material = Material(user_id=owner.id, title="Physics")
            db.add(material)
            await db.flush()
            self.material = material.id
            chapter = Chapter(
                material_id=material.id,
                title="Energy",
                content="Energy is conserved. Kinetic energy depends on mass and speed.",
            )
            db.add(chapter)
            await db.flush()
            self.chapter = chapter.id
            concept = Concept(user_id=owner.id, name="Energy", name_normalized="energy")
            db.add(concept)
            await db.flush()
            self.concept = concept.id
            db.add(
                ConceptLink(
                    user_id=owner.id,
                    concept_id=concept.id,
                    target_type="chapter",
                    target_id=chapter.id,
                )
            )

        self.payload = {
            "questions": [
                {
                    "index": 0,
                    "type": "single_choice",
                    "prompt": "Which statement matches the chapter?",
                    "hint": "Recall the first sentence.",
                    "explanation": "The chapter states energy is conserved.",
                    "source_quote": "Energy is conserved.",
                    "concept_id": self.concept,
                    "options": [
                        "Potential energy",
                        "Mass",
                        "Energy is conserved at all times",
                        "Speed",
                    ],
                    "correct_index": 2,
                },
                {
                    "index": 1,
                    "type": "fill_blank",
                    "prompt": "Complete the sentence.",
                    "hint": "It starts with E.",
                    "explanation": "Energy is the conserved quantity.",
                    "source_quote": "Energy is conserved.",
                    "concept_id": self.concept,
                    "sentence": "____ is conserved according to the chapter.",
                    "accepted_answers": ["Energy", "energy"],
                },
                {
                    "index": 2,
                    "type": "ordering",
                    "prompt": "Order the quantities from base to derived.",
                    "hint": "Mass and speed come before kinetic energy.",
                    "explanation": "Kinetic energy depends on mass and speed.",
                    "source_quote": "Kinetic energy depends on mass and speed.",
                    "concept_id": self.concept,
                    "steps": ["Mass", "Speed", "Kinetic energy"],
                },
                {
                    "index": 3,
                    "type": "matching",
                    "prompt": "Match each idea with its description.",
                    "hint": "Both phrases come from the second sentence.",
                    "explanation": "Energy is conserved and kinetic energy depends on mass and speed.",
                    "source_quote": "Kinetic energy depends on mass and speed.",
                    "concept_id": self.concept,
                    "pairs": [
                        {"left": "Kinetic energy", "right": "depends on mass and speed"},
                        {"left": "Energy", "right": "is conserved"},
                        {"left": "Speed", "right": "influences motion"},
                    ],
                },
                {
                    "index": 4,
                    "type": "spot_error",
                    "prompt": "Find the incorrect statement.",
                    "hint": "Look for destruction of energy.",
                    "explanation": "Energy is not destroyed.",
                    "source_quote": "Energy is conserved.",
                    "concept_id": self.concept,
                    "sentences": [
                        "Energy is conserved.",
                        "Kinetic energy depends on mass and speed.",
                        "Energy disappears when used.",
                        "Mass is a scalar.",
                    ],
                    "wrong_index": 2,
                },
            ]
        }
        self.provider = SimpleNamespace(model="test-model", chat=AsyncMock(side_effect=self._chat))
        self.stub = patch.object(
            service, "_provider", AsyncMock(return_value=(self.provider, "English"))
        )
        self.stub.start()
        service.set_background_session_factory(self.factory)
        self.headers = {"x-user": str(self.uid)}

    async def asyncTearDown(self):
        await service.wait_generation_background_tasks(timeout=10)
        service.set_background_session_factory(None)
        self.stub.stop()
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def _chat(self, *args, **kwargs):
        return json.dumps(copy.deepcopy(self.payload))

    async def start(self, key=None, chapter_id=None, wait=True):
        response = await self.client.post(
            f"/api/quiz/chapters/{chapter_id or self.chapter}/challenge",
            headers=self.headers,
            json={"attempt_id": key or str(uuid4())},
        )
        if wait and response.status_code == 202:
            await service.wait_generation_background_tasks()
            response = await self.client.get(
                f"/api/quiz/challenges/{response.json()['id']}", headers=self.headers
            )
        return response

    async def answer(self, challenge_id, index, answer, headers=None):
        return await self.client.post(
            f"/api/quiz/challenges/{challenge_id}/answer",
            headers=headers or self.headers,
            json={"index": index, "answer": answer},
        )

    async def answer_unknown(self, challenge_id, index, headers=None):
        return await self.client.post(
            f"/api/quiz/challenges/{challenge_id}/answer",
            headers=headers or self.headers,
            json={"index": index, "unknown": True},
        )

    async def save_wrong(self, challenge_id, index, headers=None):
        return await self.client.post(
            f"/api/quiz/challenges/{challenge_id}/wrong-question",
            headers=headers or self.headers,
            json={"index": index},
        )

    async def hidden_questions(self, challenge_id):
        async with self.factory() as db:
            row = await db.get(ChapterQuizAttempt, challenge_id)
            return row.questions_json

    def correct_answer(self, question):
        kind = question["type"]
        if kind == "single_choice":
            return str(question["correct_index"])
        if kind == "fill_blank":
            return question["accepted_answers"][0]
        if kind == "ordering":
            return json.dumps(question["correct_order"])
        if kind == "matching":
            return json.dumps(question["correct_map"])
        return str(question["wrong_index"])

    def wrong_answer(self, question, variant=0):
        kind = question["type"]
        if kind == "single_choice":
            return str((question["correct_index"] + 1 + variant) % 4)
        if kind == "fill_blank":
            return "Momentum"
        if kind == "ordering":
            return json.dumps(list(reversed(question["correct_order"])))
        if kind == "matching":
            mapping = dict(question["correct_map"])
            mapping["0"], mapping["1"] = mapping["1"], mapping["0"]
            return json.dumps(mapping)
        count = len(question["payload"]["sentences"])
        return str((question["wrong_index"] + 1 + variant) % count)

    async def test_start_and_resume_are_idempotent_hide_answers_and_shuffle(self):
        key = str(uuid4())
        first = await self.start(key)
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertEqual(body["status"], "ready")
        self.assertEqual([q["type"] for q in body["questions"]], list(TYPES))
        self.assertEqual([q["index"] for q in body["questions"]], list(range(5)))
        self.assertEqual(body["results"], [])
        self.assertEqual(body["progress"], {"answered": 0, "total": 5})
        self.assertIsNone(body["summary"])
        keys = set()
        collect_keys(body["questions"], keys)
        self.assertFalse(keys & FORBIDDEN_KEYS)
        self.assertNotIn("answer", keys)
        for question in body["questions"]:
            self.assertEqual(question["state"], "unanswered")
            self.assertEqual(question["attempts"], 0)

        again = await self.start(key)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["id"], body["id"])
        self.assertEqual(again.json()["questions"], body["questions"])
        self.assertEqual(self.provider.chat.await_count, 1)

        got = await self.client.get(
            f"/api/quiz/challenges/{body['id']}", headers=self.headers
        )
        self.assertEqual(got.json(), body)

        hidden = await self.hidden_questions(body["id"])
        ordering = next(q for q in hidden if q["type"] == "ordering")
        matching = next(q for q in hidden if q["type"] == "matching")
        self.assertNotEqual(ordering["correct_order"], [0, 1, 2])
        self.assertNotEqual(
            matching["correct_map"], {"0": 0, "1": 1, "2": 2}
        )
        displayed = body["questions"][2]["payload"]["items"]
        self.assertEqual(
            [displayed[i] for i in ordering["correct_order"]],
            ["Mass", "Speed", "Kinetic energy"],
        )

        async with self.factory() as db:
            self.assertEqual(await db.scalar(select(func.count(ChapterQuizAttempt.id))), 1)
        latest = await self.client.get(
            f"/api/quiz/chapters/{self.chapter}/latest", headers=self.headers
        )
        self.assertIsNone(latest.json()["attempt"])

    async def test_retry_feedback_idempotency_scores_and_invalid_format(self):
        body = (await self.start()).json()
        challenge_id = body["id"]
        hidden = await self.hidden_questions(challenge_id)
        q0 = hidden[0]
        first_wrong = self.wrong_answer(q0, 0)

        first = await self.answer(challenge_id, 0, first_wrong)
        self.assertEqual(first.status_code, 200, first.text)
        feedback = first.json()["feedback"]
        self.assertFalse(feedback["completed"])
        self.assertIsNone(feedback["correct"])
        self.assertIsNone(feedback["score"])
        self.assertTrue(feedback["hint"])
        self.assertIsNone(feedback["user_answer"])
        self.assertIsNone(feedback["reference_answer"])
        self.assertIsNone(feedback["explanation"])
        self.assertIsNone(feedback["source_quote"])
        self.assertEqual(feedback["attempts"], 1)
        question = first.json()["attempt"]["questions"][0]
        self.assertEqual(question["state"], "retry")
        self.assertEqual(question["attempts"], 1)
        self.assertEqual(first.json()["attempt"]["progress"]["answered"], 0)

        repeated = await self.answer(challenge_id, 0, first_wrong)
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json()["feedback"], feedback)
        self.assertEqual(repeated.json()["attempt"]["questions"][0]["attempts"], 1)
        self.assertEqual(self.provider.chat.await_count, 1)

        second_wrong = self.wrong_answer(q0, 1)
        finalized = await self.answer(challenge_id, 0, second_wrong)
        self.assertEqual(finalized.status_code, 200, finalized.text)
        result = finalized.json()["feedback"]
        self.assertTrue(result["completed"])
        self.assertFalse(result["correct"])
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["user_answer"], second_wrong)
        self.assertTrue(result["explanation"])
        self.assertTrue(result["reference_answer"])
        self.assertTrue(result["source_quote"])
        self.assertEqual(finalized.json()["attempt"]["questions"][0]["state"], "completed")

        q1 = hidden[1]
        correct = await self.answer(challenge_id, 1, self.correct_answer(q1))
        self.assertEqual(correct.status_code, 200)
        self.assertEqual(correct.json()["feedback"]["score"], 100)
        self.assertTrue(correct.json()["feedback"]["correct"])

        q2 = hidden[2]
        retry = await self.answer(challenge_id, 2, self.wrong_answer(q2))
        self.assertFalse(retry.json()["feedback"]["completed"])
        recovered = await self.answer(challenge_id, 2, self.correct_answer(q2))
        self.assertEqual(recovered.json()["feedback"]["score"], 60)
        self.assertTrue(recovered.json()["feedback"]["correct"])
        self.assertEqual(recovered.json()["feedback"]["attempts"], 2)

        q3 = hidden[3]
        invalid = await self.answer(challenge_id, 3, "not-json")
        self.assertEqual(invalid.status_code, 422)
        invalid_choice = await self.answer(challenge_id, 0, "not-an-index")
        self.assertEqual(invalid_choice.status_code, 422)
        state = (
            await self.client.get(f"/api/quiz/challenges/{challenge_id}", headers=self.headers)
        ).json()
        self.assertEqual(state["questions"][3]["state"], "unanswered")
        self.assertEqual(state["progress"]["answered"], 3)

    async def test_full_completion_persists_wrong_items_event_evidence_and_mastery(self):
        due = utc_now_db() + timedelta(days=2)
        async with self.factory.begin() as db:
            db.add(
                ReviewSchedule(
                    user_id=self.uid,
                    item_type="chapter",
                    item_id=self.chapter,
                    scheduled_date=due,
                    status="pending",
                )
            )
        key = str(uuid4())
        body = (await self.start(key)).json()
        challenge_id = body["id"]
        hidden = await self.hidden_questions(challenge_id)
        for index in range(4):
            response = await self.answer(
                challenge_id, index, self.correct_answer(hidden[index])
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["attempt"]["status"], "ready")
        final_wrong_one = self.wrong_answer(hidden[4], 0)
        final_wrong_two = self.wrong_answer(hidden[4], 1)
        first = await self.answer(challenge_id, 4, final_wrong_one)
        self.assertEqual(first.status_code, 200)
        last = await self.answer(challenge_id, 4, final_wrong_two)
        self.assertEqual(last.status_code, 200, last.text)
        final = last.json()["attempt"]
        self.assertEqual(final["status"], "completed")
        summary = final["summary"]
        self.assertIsNotNone(summary)
        self.assertEqual(summary["score"], 80.0)
        self.assertEqual(summary["correct_count"], 4)
        self.assertEqual(summary["total"], 5)
        self.assertEqual(summary["mastery_reason"], "evidence_insufficient")
        self.assertIsInstance(summary["mastery"], dict)
        self.assertIsNone(summary["mastery_before"])
        self.assertIsNone(summary["mastery_after"])
        self.assertEqual(summary["next_review_at"], to_utc_iso(due))
        self.assertEqual(set(summary["wrong_question_ids"]), {"4"})
        question_id = summary["wrong_question_ids"]["4"]
        self.assertEqual(
            final["results"][4]["wrong_question_id"], question_id
        )
        self.assertIsNone(final["results"][0]["wrong_question_id"])
        self.assertEqual(final["progress"], {"answered": 5, "total": 5})
        self.assertEqual(
            [question["state"] for question in final["questions"]],
            ["completed"] * 5,
        )

        async with self.factory() as db:
            questions = (await db.scalars(select(Question))).all()
            self.assertEqual(len(questions), 1)
            self.assertEqual(questions[0].question_type, "spot_error")
            self.assertEqual(questions[0].content, hidden[4]["prompt"])
            self.assertEqual(questions[0].answer, hidden[4]["reference_answer"])
            self.assertTrue(questions[0].explanation)
            wrong_rows = (await db.scalars(select(WrongQuestion))).all()
            self.assertEqual(len(wrong_rows), 1)
            self.assertEqual(wrong_rows[0].question_id, questions[0].id)
            self.assertEqual(wrong_rows[0].concept_id, self.concept)
            schedules = (await db.scalars(select(ReviewSchedule))).all()
            question_schedules = [row for row in schedules if row.item_type == "question"]
            self.assertEqual(len(question_schedules), 1)
            self.assertEqual(
                question_schedules[0].item_id, wrong_rows[0].id
            )
            self.assertEqual(
                question_schedules[0].scheduled_date, wrong_rows[0].next_review_at
            )
            local = wrong_rows[0].next_review_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(
                ZoneInfo("Asia/Shanghai")
            )
            self.assertEqual((local.hour, local.minute), (6, 0))
            events = (await db.scalars(select(LearningEvent))).all()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_type, "practice.answered")
            self.assertEqual(events[0].source, "chapter_quiz")
            self.assertEqual(events[0].dedupe_key, f"chapter-challenge:{key}")
            self.assertEqual(events[0].event_data["mode"], "challenge")
            self.assertEqual(events[0].event_data["score"], 80.0)
            evidence = (await db.scalars(select(LearnerEvidence))).all()
            self.assertEqual(len(evidence), 1)
            self.assertAlmostEqual(evidence[0].score, 0.8)
            self.assertAlmostEqual(evidence[0].reliability, 0.6)
            self.assertEqual(evidence[0].source_type, "chapter_quiz")
            self.assertEqual(evidence[0].payload["mode"], "challenge")
            self.assertEqual(evidence[0].payload["rubric_version"], "chapter-challenge-v1")

        replay = await self.answer(challenge_id, 4, final_wrong_two)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["attempt"]["summary"], summary)
        conflict = await self.answer(challenge_id, 4, self.correct_answer(hidden[4]))
        self.assertEqual(conflict.status_code, 409)
        async with self.factory() as db:
            self.assertEqual(await db.scalar(select(func.count(Question.id))), 1)
            self.assertEqual(await db.scalar(select(func.count(WrongQuestion.id))), 1)
            self.assertEqual(await db.scalar(select(func.count(LearningEvent.id))), 1)
            self.assertEqual(await db.scalar(select(func.count(LearnerEvidence.id))), 1)
        self.assertEqual(self.provider.chat.await_count, 1)

    async def test_confidence_prioritizes_sure_wrong_and_reflection_persists(self):
        body = (await self.start()).json()
        challenge_id = body["id"]
        hidden = await self.hidden_questions(challenge_id)
        for index in range(4):
            response = await self.client.post(
                f"/api/quiz/challenges/{challenge_id}/answer",
                headers=self.headers,
                json={
                    "index": index,
                    "answer": self.correct_answer(hidden[index]),
                    "confidence": "unsure",
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
        wrong_one = self.wrong_answer(hidden[4], 0)
        wrong_two = self.wrong_answer(hidden[4], 1)
        responses = []
        for variant, candidate in enumerate((wrong_one, wrong_two)):
            response = await self.client.post(
                f"/api/quiz/challenges/{challenge_id}/answer",
                headers=self.headers,
                json={"index": 4, "answer": candidate, "confidence": "certain"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            if variant == 0:
                self.assertEqual(response.json()["feedback"]["confidence"], "certain")
            responses.append(response)
        final = responses[-1].json()["attempt"]
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["summary"]["high_confidence_wrong"], 1)
        async with self.factory() as db:
            wrong = await db.scalar(select(WrongQuestion))
            self.assertIsNotNone(wrong)
            self.assertEqual(wrong.answer_confidence, "certain")
            delay = wrong.next_review_at - utc_now_db()
            self.assertGreaterEqual(delay, timedelta(minutes=25))
            self.assertLessEqual(delay, timedelta(minutes=35))
            schedule = await db.scalar(
                select(ReviewSchedule).where(ReviewSchedule.item_type == "question")
            )
            self.assertEqual(schedule.scheduled_date, wrong.next_review_at)

        saved = await self.client.post(
            f"/api/quiz/challenges/{challenge_id}/reflection",
            headers=self.headers,
            json={"index": 0, "text": "  因为  能量守恒  "},
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["self_explanation"], "因为 能量守恒")
        final_attempt = await self.client.get(
            f"/api/quiz/challenges/{challenge_id}", headers=self.headers
        )
        self.assertEqual(
            final_attempt.json()["results"][0]["self_explanation"], "因为 能量守恒"
        )
        invalid = await self.client.post(
            f"/api/quiz/challenges/{challenge_id}/answer",
            headers=self.headers,
            json={"index": 0, "answer": "x", "confidence": "very"},
        )
        self.assertEqual(invalid.status_code, 422)

    async def test_all_correct_creates_no_wrong_question(self):
        body = (await self.start()).json()
        challenge_id = body["id"]
        hidden = await self.hidden_questions(challenge_id)
        for index in range(5):
            response = await self.answer(
                challenge_id, index, self.correct_answer(hidden[index])
            )
            self.assertEqual(response.status_code, 200, response.text)
        final = response.json()["attempt"]
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["summary"]["score"], 100.0)
        self.assertEqual(final["summary"]["correct_count"], 5)
        self.assertEqual(final["summary"]["wrong_question_ids"], {})
        async with self.factory() as db:
            self.assertEqual(await db.scalar(select(func.count(Question.id))), 0)
            self.assertEqual(await db.scalar(select(func.count(WrongQuestion.id))), 0)
            self.assertEqual(
                await db.scalar(
                    select(func.count(ReviewSchedule.id)).where(
                        ReviewSchedule.item_type == "question"
                    )
                ),
                0,
            )
            self.assertEqual(await db.scalar(select(func.count(LearningEvent.id))), 1)
            evidence = (await db.scalars(select(LearnerEvidence))).all()
            self.assertEqual(len(evidence), 1)
            self.assertAlmostEqual(evidence[0].score, 1.0)

    async def test_generation_failure_and_invalid_output_are_persisted_and_retryable(self):
        key = str(uuid4())
        self.provider.chat.side_effect = [RuntimeError("unavailable")]
        started = await self.start(key, wait=False)
        self.assertEqual(started.status_code, 202, started.text)
        self.assertEqual(started.json()["status"], "generating")
        await service.wait_generation_background_tasks()
        failed = await self.client.get(
            f"/api/quiz/challenges/{started.json()['id']}", headers=self.headers
        )
        body = failed.json()
        self.assertEqual(body["status"], "generation_failed")
        self.assertEqual(body["error_code"], "generation_unavailable")
        self.assertEqual(body["questions"], [])
        self.assertEqual(body["results"], [])
        self.assertIsNone(body["summary"])
        async with self.factory() as db:
            row = await db.scalar(
                select(ChapterQuizAttempt).where(ChapterQuizAttempt.attempt_id == key)
            )
            self.assertIsNotNone(row)
            self.assertEqual(row.status, "generation_failed")
            self.assertEqual(row.error_code, "generation_unavailable")

        self.provider.chat.side_effect = [json.dumps(copy.deepcopy(self.payload))]
        retried = await self.start(key)
        self.assertEqual(retried.status_code, 200, retried.text)
        self.assertEqual(retried.json()["id"], body["id"])
        self.assertEqual(retried.json()["status"], "ready")
        self.assertEqual(len(retried.json()["questions"]), 5)
        calls_before = self.provider.chat.await_count

        invalid_key = str(uuid4())
        self.provider.chat.side_effect = ['{"questions": []}', '{"questions": []}']
        invalid = await self.start(invalid_key)
        self.assertEqual(invalid.status_code, 200, invalid.text)
        self.assertEqual(invalid.json()["status"], "generation_failed")
        self.assertEqual(self.provider.chat.await_count, calls_before + 2)

        bad_quote = copy.deepcopy(self.payload)
        bad_quote["questions"][0]["source_quote"] = "This quote is not in the chapter."
        quote_key = str(uuid4())
        self.provider.chat.side_effect = [json.dumps(bad_quote), json.dumps(bad_quote)]
        rejected = await self.start(quote_key)
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "generation_failed")

    async def test_start_returns_generating_before_model_finishes(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def chat(*args, **kwargs):
            entered.set()
            await release.wait()
            return json.dumps(copy.deepcopy(self.payload))

        self.provider.chat.side_effect = chat
        key = str(uuid4())
        started = await self.start(key, wait=False)
        self.assertEqual(started.status_code, 202, started.text)
        body = started.json()
        self.assertEqual(body["status"], "generating")
        self.assertEqual(body["questions"], [])
        self.assertEqual(body["attempt_id"], key)
        await asyncio.wait_for(entered.wait(), 3)
        pending = await self.client.get(
            f"/api/quiz/challenges/{body['id']}", headers=self.headers
        )
        self.assertEqual(pending.json()["status"], "generating")
        release.set()
        await service.wait_generation_background_tasks()
        done = await self.client.get(
            f"/api/quiz/challenges/{body['id']}", headers=self.headers
        )
        self.assertEqual(done.json()["status"], "ready")
        self.assertEqual(len(done.json()["questions"]), 5)
        self.assertEqual(self.provider.chat.await_count, 1)

    async def test_concurrent_start_schedules_one_generation(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def chat(*args, **kwargs):
            entered.set()
            await release.wait()
            return json.dumps(copy.deepcopy(self.payload))

        self.provider.chat.side_effect = chat
        key = str(uuid4())
        first = await self.start(key, wait=False)
        self.assertEqual(first.status_code, 202, first.text)
        second = await self.start(key, wait=False)
        self.assertEqual(second.status_code, 202, second.text)
        self.assertEqual(second.json()["id"], first.json()["id"])
        await asyncio.wait_for(entered.wait(), 3)
        release.set()
        await service.wait_generation_background_tasks()
        self.assertEqual(self.provider.chat.await_count, 1)
        async with self.factory() as db:
            self.assertEqual(
                await db.scalar(select(func.count(ChapterQuizAttempt.id))), 1
            )
        done = await self.client.get(
            f"/api/quiz/challenges/{first.json()['id']}", headers=self.headers
        )
        self.assertEqual(done.json()["status"], "ready")
        self.assertEqual(len(done.json()["questions"]), 5)

    async def test_background_failure_is_persisted_and_retryable(self):
        key = str(uuid4())
        self.provider.chat.side_effect = [RuntimeError("unavailable")]
        started = await self.start(key, wait=False)
        self.assertEqual(started.status_code, 202, started.text)
        await service.wait_generation_background_tasks()
        failed = await self.client.get(
            f"/api/quiz/challenges/{started.json()['id']}", headers=self.headers
        )
        self.assertEqual(failed.json()["status"], "generation_failed")
        self.assertEqual(failed.json()["error_code"], "generation_unavailable")
        self.provider.chat.side_effect = [json.dumps(copy.deepcopy(self.payload))]
        retried = await self.start(key)
        self.assertEqual(retried.status_code, 200, retried.text)
        self.assertEqual(retried.json()["status"], "ready")
        self.assertEqual(len(retried.json()["questions"]), 5)

    async def test_focus_avoid_and_grounding_validation(self):
        source = {
            "chapter_id": self.chapter,
            "content": "Energy is conserved. Kinetic energy depends on mass and speed.",
            "concepts": [{"id": self.concept, "name": "Energy"}],
            "followup": None,
        }
        rows = validate_generated_challenge(copy.deepcopy(self.payload), source)
        self.assertEqual([row["type"] for row in rows], list(TYPES))

        no_concept = copy.deepcopy(self.payload)
        for question in no_concept["questions"]:
            question["concept_id"] = None
        focused_source = {
            **source,
            "followup": {
                "focus_concepts": [{"id": self.concept, "name": "Energy"}],
                "avoid_questions": [],
            },
        }
        with self.assertRaises(ValueError):
            validate_generated_challenge(no_concept, focused_source)
        focused_source_without_focus = {
            **source,
            "followup": {
                "focus_concepts": [{"id": self.concept + 999, "name": "Missing"}],
                "avoid_questions": [],
            },
        }
        with self.assertRaises(ValueError):
            validate_generated_challenge(copy.deepcopy(self.payload), focused_source_without_focus)

        avoid_source = {
            **source,
            "followup": {
                "focus_concepts": [],
                "avoid_questions": [self.payload["questions"][0]["prompt"]],
            },
        }
        with self.assertRaises(ValueError):
            validate_generated_challenge(copy.deepcopy(self.payload), avoid_source)

        ungrounded = copy.deepcopy(self.payload)
        ungrounded["questions"][0]["source_quote"] = "A paraphrase not present."
        with self.assertRaises(ValueError):
            validate_generated_challenge(ungrounded, source)

        bad_schema = copy.deepcopy(self.payload)
        bad_schema["questions"][0]["options"] = ["A", "A", "B", "C"]
        with self.assertRaises(ValueError):
            validate_generated_challenge(bad_schema, source)

    async def test_ownership_conflicts_legacy_latest_and_mode_rejection(self):
        foreign = {"x-user": str(self.other)}
        body = (await self.start()).json()
        challenge_id = body["id"]

        self.assertEqual(
            (
                await self.client.get(
                    f"/api/quiz/challenges/{challenge_id}", headers=foreign
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            (await self.answer(challenge_id, 0, "0", headers=foreign)).status_code, 404
        )
        foreign_start = await self.client.post(
            f"/api/quiz/chapters/{self.chapter}/challenge",
            headers=foreign,
            json={"attempt_id": str(uuid4())},
        )
        self.assertEqual(foreign_start.status_code, 404)

        second_chapter = None
        async with self.factory.begin() as db:
            chapter = Chapter(
                material_id=self.material, title="Other", content="Other content."
            )
            db.add(chapter)
            await db.flush()
            second_chapter = chapter.id
        conflict = await self.start(body["attempt_id"], chapter_id=second_chapter)
        self.assertEqual(conflict.status_code, 409)

        legacy_key = str(uuid4())
        async with self.factory.begin() as db:
            legacy = ChapterQuizAttempt(
                user_id=self.uid,
                chapter_id=self.chapter,
                attempt_id=legacy_key,
                status="ready",
                questions_json=[{"index": 0, "question": "Legacy question"}],
                answers_json={},
                source_json={"chapter_title": "Energy"},
                wrong_question_ids_json={},
            )
            db.add(legacy)
            await db.flush()
            legacy_id = legacy.id
        self.assertEqual(
            (
                await self.client.get(
                    f"/api/quiz/challenges/{legacy_id}", headers=self.headers
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            (await self.answer(legacy_id, 0, "0")).status_code, 404
        )
        same_key_legacy = await self.client.post(
            f"/api/quiz/chapters/{self.chapter}/challenge",
            headers=self.headers,
            json={"attempt_id": legacy_key},
        )
        self.assertEqual(same_key_legacy.status_code, 409)

        latest = await self.client.get(
            f"/api/quiz/chapters/{self.chapter}/latest", headers=self.headers
        )
        self.assertEqual(latest.status_code, 200, latest.text)
        self.assertEqual(latest.json()["attempt"]["id"], legacy_id)
        self.assertEqual(latest.json()["attempt"]["attempt_id"], legacy_key)

    async def test_outline_only_chapter_is_rejected_and_old_attempt_cannot_resume(self):
        toc = (
            "第 3 章　核心工艺 /74\n3.1　钢网设计 /74\n3.2　焊膏印刷 /80\n"
            "3.6　选择性波峰焊接 /120\n3.7　通孔再流焊接 /126\n"
        )
        outline = "知识点:\n- 1.1 电子封装工程\n- 1.2 表面组装技术\n\n题型:\n- 材料特性判断题\n- 参数对比题\n"
        self.assertTrue(is_outline_only_content(toc))
        self.assertTrue(is_outline_only_content(outline))
        self.assertFalse(
            is_outline_only_content(
                "Energy is conserved. Kinetic energy depends on mass and speed."
            )
        )

        async with self.factory.begin() as db:
            chapter = Chapter(material_id=self.material, title="第 3 章 核心工艺", content=toc)
            db.add(chapter)
            await db.flush()
            outline_chapter = chapter.id
            old = ChapterQuizAttempt(
                user_id=self.uid,
                chapter_id=outline_chapter,
                attempt_id=str(uuid4()),
                status="ready",
                questions_json=[{"index": 0, "question": "Old outline question"}],
                answers_json={},
                source_json={"chapter_title": "old", "mode": "challenge"},
                wrong_question_ids_json={},
            )
            db.add(old)
            await db.flush()
            old_id = old.id

        calls_before = self.provider.chat.await_count
        started = await self.start(chapter_id=outline_chapter)
        self.assertEqual(started.status_code, 422, started.text)
        self.assertIn("目录", started.json()["detail"])
        self.assertEqual(self.provider.chat.await_count, calls_before)
        resumed = await self.client.get(
            f"/api/quiz/challenges/{old_id}", headers=self.headers
        )
        self.assertEqual(resumed.status_code, 422, resumed.text)
        self.assertIn("目录", resumed.json()["detail"])
        self.assertEqual(self.provider.chat.await_count, calls_before)

    async def test_outline_stub_falls_back_to_material_body(self):
        body = (
            "Energy is conserved. Kinetic energy depends on mass and speed. " * 80
        )
        toc = "第 1 章 能量 /1\n1.1 能量 /1\n1.2 动能 /2\n"
        self.assertTrue(is_outline_only_content(toc))
        async with self.factory.begin() as db:
            material = await db.get(Material, self.material)
            material.content = "第 1 章 能量\n" + body
            chapter = Chapter(
                material_id=self.material,
                title="第 1 章 能量",
                content=toc,
                order_index=0,
            )
            db.add(chapter)
            await db.flush()
            stub_chapter = chapter.id
            db.add(
                ConceptLink(
                    user_id=self.uid,
                    concept_id=self.concept,
                    target_type="chapter",
                    target_id=stub_chapter,
                )
            )

        calls_before = self.provider.chat.await_count
        started = await self.start(chapter_id=stub_chapter)
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(self.provider.chat.await_count, calls_before + 1)
        async with self.factory() as db:
            row = await db.get(ChapterQuizAttempt, started.json()["id"])
            source = row.source_json or {}
            self.assertTrue(source.get("source_from_material"))
            self.assertIn("Energy is conserved.", source["content"])
            self.assertNotIn("1.2 动能 /2", source["content"])
            self.assertGreater(len(source["content"]), 400)
        resumed = await self.client.get(
            f"/api/quiz/challenges/{started.json()['id']}", headers=self.headers
        )
        self.assertEqual(resumed.status_code, 200, resumed.text)

    async def test_toc_lookup_and_outline_metadata_questions_are_rejected(self):
        source = {
            "chapter_id": self.chapter,
            "content": (
                "Energy is conserved. Kinetic energy depends on mass and speed.\n"
                "第 3 章 核心工艺 /74\n3.6 选择性波峰焊接 /120\n"
            ),
            "concepts": [{"id": self.concept, "name": "Energy"}],
            "followup": None,
        }
        meta = copy.deepcopy(self.payload)
        meta["questions"][1].update(
            prompt="根据第3章目录，3.6节讲的是哪项工艺？",
            sentence="第3章目录中，3.6节标题是“____”。",
            accepted_answers=["选择性波峰焊接"],
            explanation="目录明确标注3.6为选择性波峰焊接。",
        )
        with self.assertRaisesRegex(ValueError, "table-of-contents"):
            validate_generated_challenge(meta, source)

        quoted_toc = copy.deepcopy(self.payload)
        quoted_toc["questions"][1].update(
            prompt="完成下面的填空。",
            sentence="选择性波峰焊接的章节号是____。",
            source_quote="3.6 选择性波峰焊接 /120",
            accepted_answers=["3.6"],
            explanation="3.6节是选择性波峰焊接。",
        )
        with self.assertRaisesRegex(ValueError, "table-of-contents"):
            validate_generated_challenge(quoted_toc, source)

        rephrased = copy.deepcopy(self.payload)
        rephrased["questions"][1].update(
            prompt="3.6节讲的是哪项工艺？",
            sentence="第3章的小节列表显示3.6是____。",
            accepted_answers=["选择性波峰焊接"],
            explanation="小节列表写明3.6是选择性波峰焊接。",
        )
        with self.assertRaisesRegex(ValueError, "table-of-contents"):
            validate_generated_challenge(rephrased, source)

    async def test_unknown_reveals_solution_records_zero_and_saves_real_wrong_id(self):
        started = await self.start()
        self.assertEqual(started.status_code, 200, started.text)
        challenge_id = started.json()["id"]
        hidden = await self.hidden_questions(challenge_id)

        calls_before = self.provider.chat.await_count
        unknown = await self.answer_unknown(challenge_id, 0)
        self.assertEqual(unknown.status_code, 200, unknown.text)
        feedback = unknown.json()["feedback"]
        self.assertTrue(feedback["completed"])
        self.assertFalse(feedback["correct"])
        self.assertEqual(feedback["score"], 0)
        self.assertEqual(feedback["user_answer"], "不会")
        self.assertTrue(feedback["self_reported_unknown"])
        self.assertIsNotNone(feedback["reference_answer"])
        self.assertIsNotNone(feedback["explanation"])
        self.assertEqual(self.provider.chat.await_count, calls_before)

        replay = await self.answer_unknown(challenge_id, 0)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()["feedback"]["self_reported_unknown"])

        last = None
        for index in range(1, 5):
            last = await self.answer(challenge_id, index, self.correct_answer(hidden[index]))
            self.assertEqual(last.status_code, 200, last.text)
        attempt = last.json()["attempt"]
        self.assertEqual(attempt["status"], "completed")
        summary = attempt["summary"]
        self.assertEqual(summary["score"], 80)
        self.assertEqual(set(summary["wrong_question_ids"]), {"0"})
        wrong_id = summary["wrong_question_ids"]["0"]
        self.assertEqual(attempt["results"][0]["wrong_question_id"], wrong_id)
        self.assertTrue(attempt["results"][0]["self_reported_unknown"])

        async with self.factory() as db:
            wrong = await db.get(WrongQuestion, wrong_id)
            self.assertIsNotNone(wrong)
            self.assertEqual(int(wrong.user_id), self.uid)
            question = await db.get(Question, int(wrong.question_id))
            self.assertEqual(question.content, hidden[0]["prompt"])

    async def test_save_wrong_is_immediate_idempotent_and_not_duplicated_by_finalize(self):
        started = await self.start()
        self.assertEqual(started.status_code, 200, started.text)
        challenge_id = started.json()["id"]
        hidden = await self.hidden_questions(challenge_id)

        first = await self.save_wrong(challenge_id, 0)
        self.assertEqual(first.status_code, 200, first.text)
        first_body = first.json()
        self.assertTrue(first_body["saved"])
        self.assertFalse(first_body["already_saved"])
        wrong_id = int(first_body["wrong_question_id"])

        second = await self.save_wrong(challenge_id, 0)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["already_saved"])
        self.assertEqual(second.json()["wrong_question_id"], wrong_id)

        invalid = await self.save_wrong(challenge_id, 9)
        self.assertEqual(invalid.status_code, 422, invalid.text)

        answered = await self.answer(challenge_id, 0, self.correct_answer(hidden[0]))
        self.assertEqual(answered.status_code, 200, answered.text)
        self.assertEqual(answered.json()["feedback"]["wrong_question_id"], wrong_id)

        last = None
        for index in range(1, 5):
            last = await self.answer(challenge_id, index, self.correct_answer(hidden[index]))
            self.assertEqual(last.status_code, 200, last.text)
        summary = last.json()["attempt"]["summary"]
        self.assertEqual(summary["wrong_question_ids"], {"0": wrong_id})

        async with self.factory() as db:
            self.assertEqual(
                await db.scalar(select(func.count()).select_from(WrongQuestion).where(WrongQuestion.user_id == self.uid)),
                1,
            )
            self.assertEqual(
                await db.scalar(select(func.count()).select_from(Question).where(Question.user_id == self.uid)),
                1,
            )

    def test_core_knowledge_prompt_and_low_value_gate(self):
        source = {
            "chapter_id": self.chapter,
            "content": (
                "Energy is conserved. Kinetic energy depends on mass and speed. "
                "Energy disappears when used."
            ),
            "concepts": [{"id": self.concept, "name": "Energy"}],
            "followup": None,
        }
        prompt = _build_prompt(source)
        self.assertIn("CORE KNOWLEDGE RULE", prompt)
        self.assertIn("must-memorize core knowledge point", prompt)
        self.assertIn("must remain meaningful if the table of contents were removed", prompt)
        self.assertIn("strict causal dependence", prompt)
        self.assertIn("按教材原文的步骤顺序排列", prompt)

        trivia = copy.deepcopy(self.payload)
        trivia["questions"][1].update(
            prompt="本书共有多少页？",
            sentence="本书共有____页。",
            accepted_answers=["300"],
            explanation="版权页写明本书共有300页。",
        )
        with self.assertRaisesRegex(ValueError, "core knowledge"):
            validate_generated_challenge(trivia, source)

        metadata = copy.deepcopy(self.payload)
        metadata["questions"][1].update(
            prompt="教材的出版社是哪一家？",
            sentence="教材的出版社是____。",
            accepted_answers=["示例出版社"],
            explanation="版权页标明出版社。",
        )
        with self.assertRaisesRegex(ValueError, "core knowledge"):
            validate_generated_challenge(metadata, source)

        duplicate = copy.deepcopy(self.payload)
        duplicate["questions"][1]["prompt"] = self.payload["questions"][0]["prompt"]
        with self.assertRaisesRegex(ValueError, "distinct core knowledge"):
            validate_generated_challenge(duplicate, source)
