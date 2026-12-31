"""Isolated generation requests, durable card counts and per-batch retries."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import Depends, FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.anki import AnkiCard
from app.models.learning_event import LearningEvent
from app.models.sync import SyncReceipt
from app.models.user import User
from app.routers import anki
from app.utils.utc import utc_now_db


class AnkiGenerationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        engine = create_async_engine(f"sqlite+aiosqlite:///{Path(directory) / 'cards.db'}")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with self.sessions.begin() as db:
            db.add_all(User(id=i, username=f"cards{i}", email=f"cards{i}@example.test", hashed_password="unused")
                       for i in (1, 2))

        async def database():
            async with self.sessions() as db:
                yield db
                await db.commit()

        async def owner(db=Depends(get_db)):
            return await db.get(User, 1)

        app = FastAPI()
        app.include_router(anki.router, prefix="/api/anki")
        app.dependency_overrides[get_db] = database
        app.dependency_overrides[get_current_user] = owner
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ))
        self.chat = AsyncMock()
        self.truncated = False
        self.transactions = []

        async def provider(*, db, user_id):
            async def chat(**kwargs):
                self.transactions.append(db.in_transaction())
                return await self.chat(**kwargs)

            return SimpleNamespace(chat=chat, last_response_truncated=self.truncated)

        self.factory = self.enterContext(patch.object(anki.AIProviderFactory, "create_provider", side_effect=provider))
        self.auto_tag = self.enterContext(patch.object(anki, "schedule_anki_auto_tag"))

    async def generate(self, key=None, **payload):
        return await self.client.post("/api/anki/cards/ai-generate", json={
            "topic": "Physics", "count": 2, **payload,
        }, headers={"Idempotency-Key": key} if key else {})

    async def saved(self):
        async with self.sessions() as db:
            cards = (await db.scalars(select(AnkiCard).where(AnkiCard.user_id == 1).order_by(AnkiCard.id))).all()
            events = (await db.scalars(select(LearningEvent).where(LearningEvent.event_type == "review.scheduled"))).all()
        return [(c.front, c.back) for c in cards], [event.event_data["item_id"] for event in events]

    async def test_valid_rows_after_bad_rows_fill_limit_without_overwriting_user_cards(self):
        async with self.sessions.begin() as db:
            db.add_all([
                AnkiCard(user_id=1, front="My question", back="Edited"),
                AnkiCard(user_id=1, front="Removed", back="Old", retracted_at=utc_now_db()),
                AnkiCard(user_id=2, front="Energy?", back="Other"),
            ])
        rows = [None, {}, {"front": " my  QUESTION", "back": "Rewrite"}, {"front": "Removed", "back": "New"},
                {"front": " Energy? ", "back": " Conserved "}, {"front": "energy?", "back": "Again"},
                {"front": "Force?", "back": "ma"}, {"front": "Overflow", "back": "More"}]
        self.chat.return_value = f"<think>plan</think>\n```JSON\n{json.dumps(rows)}\n```"
        response = await self.generate(tags="Unit 1")
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual((result["status"], result["created"], result["remaining"]), ("complete", 2, 0))
        self.assertEqual(self.transactions, [False])
        prompt = self.chat.call_args.kwargs["messages"][0]["content"]
        self.assertEqual(json.loads(prompt.split("格式：")[-1]), [{"front": "问题", "back": "答案"}])
        self.assertNotIn("My question", prompt)
        self.assertEqual(await self.saved(), (
            [("My question", "Edited"), ("Removed", "Old"), ("Energy?", "Conserved"), ("Force?", "ma")],
            [c["id"] for c in result["cards"]],
        ))
        self.auto_tag.assert_not_called()

    async def test_invalid_sides_and_empty_array_are_not_new_cards(self):
        invalid = [None, False, 1, ["answer"], {"text": "answer"}, "   ", "\u200b", "\x00", "x" * 6001]
        rows = [{"front": value, "back": "Answer"} for value in invalid]
        rows += [{"front": "Question", "back": value} for value in invalid]
        rows += [{"front": "same", "back": " same "}, {"front": "问题", "back": "答案"}]
        for raw in ("[]", json.dumps(rows)):
            self.chat.return_value = raw
            response = await self.generate()
            self.assertEqual(response.json(), {"status": "empty", "requested": 2, "created": 0,
                                               "remaining": 2, "cards": []})
        self.assertEqual(await self.saved(), ([], []))
        self.auto_tag.assert_not_called()

    async def test_partial_replay_and_gap_retry_schedule_only_new_cards(self):
        first = {"front": "What is speed?", "back": "Distance per time"}
        second = {"front": "What is momentum?", "back": "Mass times velocity"}
        self.chat.side_effect = [json.dumps([first, {}]), json.dumps([first, second])]
        key = str(uuid4())
        result = (await self.generate(key)).json()
        self.assertEqual((result["status"], result["created"], result["remaining"]), ("partial", 1, 1))
        self.assertEqual((await self.generate(key)).json(), result)
        self.assertEqual((await self.generate(key, count=1)).status_code, 409)
        self.assertEqual(self.chat.await_count, 1)
        batch = dict(count=1, avoid_fronts=[first["front"]])
        retry_key = str(uuid4())
        retry = (await self.generate(retry_key, **batch)).json()
        self.assertEqual((retry["status"], retry["created"], retry["remaining"]), ("complete", 1, 0))
        self.assertEqual((await self.generate(retry_key, **batch)).json(), retry)
        self.assertEqual(self.transactions, [False, False])
        self.assertEqual(self.auto_tag.call_count, 2)
        prompt = self.chat.call_args.kwargs["messages"][0]["content"]
        self.assertIn("数量: 1", prompt)
        self.assertIn(first["front"], prompt)
        self.assertEqual(await self.saved(), (
            [(c["front"], c["back"]) for c in (first, second)],
            [result["cards"][0]["id"], retry["cards"][0]["id"]],
        ))

    async def test_unusable_response_and_provider_failure_do_not_write_or_consume_key(self):
        valid = '[{"front":"Speed?","back":"Distance per time"}]'
        self.chat.side_effect = ["prose", "[{'front':'Q','back':'A'}]", "{}", valid + "[]",
                                 TimeoutError("private upstream details"), valid, valid]
        key = str(uuid4())
        for status in (502, 502, 502, 502, 503, 503):
            self.truncated = self.chat.await_count == 5
            response = await self.generate(key, count=1)
            self.assertEqual(response.status_code, status, response.text)
            self.assertNotIn("private upstream details", response.text)
        self.assertEqual(await self.saved(), ([], []))
        self.truncated = False
        self.assertEqual((await self.generate(key, count=1)).json()["status"], "complete")

    async def test_bad_request_and_missing_model_do_not_call_chat(self):
        for payload in ({"topic": "  "}, {"count": True}, {"count": 21}):
            self.assertEqual((await self.generate(**payload)).status_code, 422)
        self.factory.assert_not_called()
        self.factory.side_effect = ValueError("unconfigured")
        self.assertEqual((await self.generate()).status_code, 503)
        self.chat.assert_not_called()
        self.assertEqual(await self.saved(), ([], []))

    async def test_save_failure_rolls_back_schedule_and_receipt_before_retry(self):
        self.chat.return_value = '[{"front":"Unit of force?","back":"Newton"}]'
        key = str(uuid4())
        with patch.object(anki, "complete_idempotent_operation", side_effect=RuntimeError("write error")):
            with self.assertRaisesRegex(RuntimeError, "write error"):
                await self.generate(key, count=1)
        self.assertEqual(await self.saved(), ([], []))
        self.auto_tag.assert_not_called()
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(SyncReceipt)))
        self.assertEqual((await self.generate(key, count=1)).json()["created"], 1)

    async def test_concurrent_results_with_different_keys_only_insert_once(self):
        self.chat.return_value = '[{"front":"Unit of power?","back":"Watt"}]'
        responses = await asyncio.gather(*(self.generate(str(uuid4()), count=1) for _ in range(2)))
        self.assertCountEqual([r.json()["status"] for r in responses], ["complete", "empty"])
        cards, events = await self.saved()
        self.assertEqual(cards, [("Unit of power?", "Watt")])
        self.assertEqual(len(events), 1)
