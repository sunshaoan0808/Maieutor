"""Five-item draw mode contract tests: cards, questions and mixed hands."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.concept import Concept, ConceptLink
from app.models.material import Chapter, Material
from app.models.question import WrongQuestion
from app.models.user import User
from app.routers.chapter_quiz import router
from app.services import chapter_draw_service as service

TYPES = ("single_choice", "fill_blank", "ordering", "matching", "spot_error")


class ChapterDrawTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "draw.db")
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
                username="draw-owner",
                email="draw-owner@example.test",
                hashed_password="hash",
            )
            other = User(
                username="draw-other",
                email="draw-other@example.test",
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
                content=(
                    "Energy is conserved. Kinetic energy depends on mass and speed. "
                    "Energy is not destroyed when it changes form."
                ),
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

        self.questions_payload = {
            "questions": [
                {
                    "index": 0,
                    "type": "single_choice",
                    "prompt": "Which statement matches the chapter?",
                    "hint": "Recall the first sentence.",
                    "explanation": "The chapter states energy is conserved.",
                    "source_quote": "Energy is conserved.",
                    "concept_id": self.concept,
                    "options": ["Potential energy", "Mass", "Energy is conserved", "Speed"],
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
                    "source_quote": "Energy is not destroyed when it changes form.",
                    "concept_id": self.concept,
                    "sentences": [
                        "Energy is conserved.",
                        "Kinetic energy depends on mass and speed.",
                        "Energy disappears when used.",
                        "Energy changes form.",
                    ],
                    "wrong_index": 2,
                },
            ]
        }
        card_specs = [
            ("What is conserved throughout a process?", "Energy.", "Energy is conserved."),
            ("Which two quantities influence kinetic energy?", "Mass and speed.", "Kinetic energy depends on mass and speed."),
            ("What happens to energy when its form changes?", "It is not destroyed.", "Energy is not destroyed when it changes form."),
            ("State the first key takeaway about energy.", "Energy is conserved.", "Energy is conserved."),
            ("State how kinetic energy relates to motion.", "Kinetic energy depends on mass and speed.", "Kinetic energy depends on mass and speed."),
        ]
        self.cards_payload = {
            "cards": [
                {
                    "index": index,
                    "type": "card",
                    "prompt": prompt,
                    "answer": answer,
                    "hint": "Think of the chapter sentence.",
                    "explanation": "This is a core point of the chapter.",
                    "source_quote": quote,
                    "concept_id": self.concept,
                }
                for index, (prompt, answer, quote) in enumerate(card_specs)
            ]
        }
        self.provider = SimpleNamespace(model="test-model", chat=AsyncMock(side_effect=self._chat))
        self._card_cursor = 0
        self.stub = patch.object(
            service, "_provider", AsyncMock(return_value=(self.provider, "English"))
        )
        self.stub.start()
        service.set_background_session_factory(self.factory)
        self.headers = {"x-user": str(self.uid)}

    async def asyncTearDown(self):
        service.set_background_session_factory(None)
        self.stub.stop()
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def _chat(self, messages, **kwargs):
        content = messages[0]["content"]
        if "two-sided knowledge card" in content:
            import re

            match = re.search(r"Create exactly ([A-Z]+|\d+) two-sided", content)
            words = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5}
            count = 5
            if match:
                token = match.group(1)
                count = words.get(token, int(token) if token.isdigit() else 5)
            payload = copy.deepcopy(self.cards_payload)
            start = self._card_cursor
            selected = payload["cards"][start : start + count]
            self._card_cursor += len(selected)
            for new_index, card in enumerate(selected):
                card["index"] = new_index
            payload["cards"] = selected
            return json.dumps(payload)
        return json.dumps(copy.deepcopy(self.questions_payload))

    async def start(self, mode="cards", key=None, chapter_id=None, headers=None):
        return await self.client.post(
            f"/api/quiz/chapters/{chapter_id or self.chapter}/draw",
            headers=headers or self.headers,
            json={"attempt_id": key or str(uuid4()), "mode": mode},
        )

    async def answer(self, draw_id, index, body):
        return await self.client.post(
            f"/api/quiz/draw/{draw_id}/answer",
            headers=self.headers,
            json={"index": index, **body},
        )

    async def hidden_questions(self, draw_id):
        async with self.factory() as db:
            row = await db.get(ChapterQuizAttempt, draw_id)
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
        if kind == "spot_error":
            return str(question["wrong_index"])
        raise AssertionError(kind)

    async def test_cards_mode_generates_five_cards_completes_and_excludes_latest_quiz(self):
        response = await self.start("cards")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["draw_mode"], "cards")
        self.assertEqual(body["status"], "ready")
        self.assertEqual(len(body["questions"]), 1)
        self.assertEqual(body["questions"][0]["type"], "card")
        self.assertEqual(body["questions"][0]["index"], 0)
        self.assertTrue(body["generation"]["pending"])
        self.assertEqual(body["generation"]["total"], 5)
        self.assertEqual(self.provider.chat.await_count, 1)
        draw_id = body["id"]
        await service.wait_draw_background_tasks()
        got = await self.client.get(f"/api/quiz/draw/{draw_id}", headers=self.headers)
        self.assertEqual(got.status_code, 200, got.text)
        full = got.json()
        self.assertFalse(full["generation"]["pending"])
        self.assertEqual(len(full["questions"]), 5)
        self.assertEqual([q["type"] for q in full["questions"]], ["card"] * 5)
        self.assertEqual([q["index"] for q in full["questions"]], list(range(5)))
        for question in full["questions"]:
            self.assertEqual(question["state"], "unanswered")
            self.assertIn("back", question["payload"])
        self.assertEqual(self.provider.chat.await_count, 5)
        self.assertEqual(full["progress"], {"answered": 0, "total": 5})

        first = await self.answer(draw_id, 0, {"known": True})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertTrue(first.json()["feedback"]["completed"])
        self.assertTrue(first.json()["feedback"]["correct"])
        self.assertEqual(first.json()["attempt"]["progress"]["answered"], 1)
        same = await self.answer(draw_id, 0, {"known": True})
        self.assertEqual(same.status_code, 200)
        conflict = await self.answer(draw_id, 0, {"known": False})
        self.assertEqual(conflict.status_code, 409)
        invalid = await self.answer(draw_id, 1, {"answer": "Energy"})
        self.assertEqual(invalid.status_code, 422)

        for index in range(1, 5):
            done = await self.answer(draw_id, index, {"known": index != 4})
            self.assertEqual(done.status_code, 200, done.text)
        final = done.json()["attempt"]
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["summary"]["cards_total"], 5)
        self.assertEqual(final["summary"]["cards_known"], 4)
        self.assertEqual(final["summary"]["questions_total"], 0)
        self.assertEqual(final["summary"]["correct_count"], 4)
        self.assertEqual(final["summary"]["wrong_question_ids"], {})
        self.assertEqual(self.provider.chat.await_count, 5)

        got = await self.client.get(f"/api/quiz/draw/{draw_id}", headers=self.headers)
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.json()["status"], "completed")
        latest = await self.client.get(
            f"/api/quiz/chapters/{self.chapter}/latest", headers=self.headers
        )
        self.assertIsNone(latest.json()["attempt"])
        wrong_save = await self.client.post(
            f"/api/quiz/draw/{draw_id}/wrong-question",
            headers=self.headers,
            json={"index": 0},
        )
        self.assertEqual(wrong_save.status_code, 422)

    async def test_questions_mode_finalizes_wrong_questions_and_manual_save(self):
        response = await self.start("questions")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual([q["type"] for q in body["questions"]], list(TYPES))
        draw_id = body["id"]
        hidden = await self.hidden_questions(draw_id)
        for question in hidden:
            index = question["index"]
            if index == 4:
                result = await self.answer(draw_id, index, {"unknown": True})
            else:
                result = await self.answer(
                    draw_id, index, {"answer": self.correct_answer(question)}
                )
            self.assertEqual(result.status_code, 200, result.text)
        final = result.json()["attempt"]
        self.assertEqual(final["status"], "completed")
        summary = final["summary"]
        self.assertEqual(summary["questions_total"], 5)
        self.assertEqual(summary["questions_correct"], 4)
        self.assertEqual(summary["cards_total"], 0)
        self.assertEqual(summary["correct_count"], 4)
        self.assertIn("4", summary["wrong_question_ids"])
        async with self.factory() as db:
            count = await db.scalar(select(func.count(WrongQuestion.id)))
            self.assertEqual(count, 1)
        saved = await self.client.post(
            f"/api/quiz/draw/{draw_id}/wrong-question",
            headers=self.headers,
            json={"index": 0},
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(saved.json()["saved"])
        reflected = await self.client.post(
            f"/api/quiz/draw/{draw_id}/reflection",
            headers=self.headers,
            json={"index": 0, "text": " 因为条件不同 "},
        )
        self.assertEqual(reflected.status_code, 200, reflected.text)
        self.assertEqual(reflected.json()["self_explanation"], "因为条件不同")

    async def test_questions_mode_keeps_confidence_and_accepts_reflection(self):
        response = await self.start("questions")
        self.assertEqual(response.status_code, 200, response.text)
        draw_id = response.json()["id"]
        hidden = await self.hidden_questions(draw_id)
        for question in hidden:
            index = question["index"]
            if index < 4:
                result = await self.answer(
                    draw_id,
                    index,
                    {"answer": self.correct_answer(question), "confidence": "unsure"},
                )
                self.assertEqual(result.status_code, 200, result.text)
                continue
            result = await self.answer(
                draw_id,
                index,
                {"unknown": True, "confidence": "certain"},
            )
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["feedback"]["confidence"], "certain")
        final = result.json()["attempt"]
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["summary"]["high_confidence_wrong"], 1)
        self.assertEqual(final["results"][0]["confidence"], "unsure")
        async with self.factory() as db:
            wrong = await db.scalar(select(WrongQuestion))
            self.assertEqual(wrong.answer_confidence, "certain")
        reflected = await self.client.post(
            f"/api/quiz/draw/{draw_id}/reflection",
            headers=self.headers,
            json={"index": 0, "text": "因为能量守恒"},
        )
        self.assertEqual(reflected.status_code, 200, reflected.text)
        fetched = await self.client.get(f"/api/quiz/draw/{draw_id}", headers=self.headers)
        self.assertEqual(fetched.json()["results"][0]["self_explanation"], "因为能量守恒")

    async def test_mixed_mode_draws_both_types_and_reuses_attempt(self):
        key = str(uuid4())
        response = await self.start("mixed", key=key)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["draw_mode"], "mixed")
        self.assertEqual(len(body["questions"]), 5)
        cards = [q for q in body["questions"] if q["type"] == "card"]
        questions = [q for q in body["questions"] if q["type"] != "card"]
        self.assertIn(len(cards), (2, 3))
        self.assertEqual(len(cards) + len(questions), 5)
        self.assertTrue(questions)
        self.assertEqual(self.provider.chat.await_count, 2)

        again = await self.start("mixed", key=key)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["id"], body["id"])
        self.assertEqual(self.provider.chat.await_count, 2)
        conflict = await self.start("questions", key=key)
        self.assertEqual(conflict.status_code, 409)

    async def test_outline_stub_falls_back_to_material_body(self):
        toc = "第 1 章 能量 /1\n1.1 能量 /1\n1.2 动能 /2\n"
        async with self.factory.begin() as db:
            material = await db.get(Material, self.material)
            material.content = (
                "第 1 章 能量\n"
                + (
                    "Energy is conserved. Kinetic energy depends on mass and speed. "
                    "Energy is not destroyed when it changes form. "
                )
                * 80
            )
            chapter = Chapter(
                material_id=self.material, title="第 1 章 能量", content=toc, order_index=0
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

        response = await self.start("cards", chapter_id=stub_chapter)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.provider.chat.await_count, 1)
        async with self.factory() as db:
            row = await db.get(ChapterQuizAttempt, response.json()["id"])
            source = row.source_json or {}
            self.assertTrue(source.get("source_from_material"))
            self.assertIn("Energy is conserved.", source["content"])
            self.assertNotIn("1.2 动能 /2", source["content"])
        got = await self.client.get(
            f"/api/quiz/draw/{response.json()['id']}", headers=self.headers
        )
        self.assertEqual(got.status_code, 200, got.text)

    async def test_generation_failure_returns_503_without_fabrication(self):
        async def broken(messages, **kwargs):
            raise RuntimeError("model offline")

        self.provider.chat = AsyncMock(side_effect=broken)
        response = await self.start("cards")
        self.assertEqual(response.status_code, 503, response.text)
        body = response.json()
        self.assertEqual(body["status"], "generation_failed")
        self.assertEqual(body["questions"], [])
        self.assertIsNone(body["summary"])
