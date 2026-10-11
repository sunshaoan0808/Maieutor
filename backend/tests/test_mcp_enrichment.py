import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.factory import AIProviderFactory
import app.models  # noqa: F401 - register all mapped tables
from app.database import Base
from app.mcp import enrichment
from app.mcp.enrichment import run_internal_memory_pass, schedule_internal_memory_pass
from app.mcp.schemas import CompleteTurn
from app.models.chat import ChatConversation
from app.models.external_chat import ExternalChatSession
from app.models.learning_event import LearningEvent
from app.models.memory import ConversationSummary, UserMemory
from app.models.notification import UserNotification
from app.models.user import User
from app.services.external_chat_service import sync_external_conversation
from app.services.external_chat_settings_service import set_memory_source

LAST_USER = "Why does a longer bond duration make the price swing harder?"
LAST_ASSISTANT = "Because more of its cash flows sit far in the future, so a rate change discounts them harder."

EXTRACTION = json.dumps([{
    "memory_key": "prefers_worked_examples", "memory_value": "The user learns best from worked examples.",
    "category": "style", "confidence": 0.8,
}])
REFLECTION = json.dumps({
    "summary": "Bond duration and rate sensitivity.",
    "questions_asked": ["Why does duration drive price swings?"],
    "confusions": [],
    "misconceptions": [],
    "memory_candidates": [{
        "memory_key": "weak_convexity", "memory_value": "The user is still unsure about convexity.",
        "category": "weakness", "confidence": 0.7, "memory_type": "episodic",
    }],
    "review_prompts": ["What does duration measure?"],
})


def exchanges(count):
    early = [
        (f"Question {i}: how does the discount rate act on cash flow number {i}?", f"Answer {i}: it divides it by the compounded rate.")
        for i in range(1, count)
    ]
    return [*early, (LAST_USER, LAST_ASSISTANT)]


class ModelDouble:
    """Stands in for AIProviderFactory.create_provider and records every request."""

    def __init__(self, **replies):
        self.replies = {"memory_extract": EXTRACTION, "reflection": REFLECTION, **replies}
        self.requests = []

    async def create_provider(self, *, scenario=None, user_id=None, db=None, **_):
        double = self

        class Provider:
            async def chat(self, messages, **_options):
                double.requests.append((scenario, user_id, messages[0]["content"]))
                reply = double.replies[scenario]
                if isinstance(reply, Exception):
                    raise reply
                return reply

        return Provider()

    @property
    def scenarios(self):
        return [scenario for scenario, _user, _prompt in self.requests]

    def prompt(self, scenario):
        return next(prompt for name, _user, prompt in self.requests if name == scenario)


class EnrichmentCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'en.sqlite3'}", future=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.sessions.begin() as db:
            db.add_all([
                User(id=1, username="en-u1", email="u1@example.com", hashed_password="x", is_active=True),
                User(id=2, username="en-u2", email="u2@example.com", hashed_password="x", is_active=True),
            ])
        self.model = ModelDouble()
        patcher = patch.object(AIProviderFactory, "create_provider", side_effect=self.model.create_provider)
        patcher.start()
        self.addCleanup(patcher.stop)
        enrichment._latest.clear()

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def sync(self, pairs, user_id=1, session_id="chat"):
        turns = [CompleteTurn(user=user, assistant=assistant) for user, assistant in pairs]
        async with self.sessions.begin() as db:
            return await sync_external_conversation(
                db, user_id=user_id, external_session_id=session_id, turns=turns,
            )

    async def conversation_id(self, user_id=1, session_id="chat"):
        async with self.sessions() as db:
            return await db.scalar(select(ExternalChatSession.conversation_id).where(
                ExternalChatSession.user_id == user_id, ExternalChatSession.external_session_id == session_id))

    async def rows(self, model, *conditions):
        async with self.sessions() as db:
            return list((await db.scalars(select(model).where(*conditions).order_by(model.id))).all())

    async def run_pass(self, user_id=1, conversation_id=None):
        return await run_internal_memory_pass(
            self.sessions, user_id=user_id,
            conversation_id=conversation_id if conversation_id is not None else await self.conversation_id(user_id),
        )


class InternalPassTests(EnrichmentCase):
    async def test_one_extraction_on_the_last_exchange_and_one_gated_reflection(self):
        await self.sync(exchanges(6))
        conversation_id = await self.conversation_id()

        result = await self.run_pass()

        self.assertEqual(result, {"memory": "ok", "reflection": "ok", "activity": "ok", "notification": "ok"})
        self.assertEqual(self.model.requests and [(s, u) for s, u, _ in self.model.requests],
                         [("memory_extract", 1), ("reflection", 1)])
        self.assertIn(LAST_USER, self.model.prompt("memory_extract"))
        self.assertNotIn("Question 1:", self.model.prompt("memory_extract"))

        by_key = {m.memory_key: m for m in await self.rows(UserMemory, UserMemory.user_id == 1)}
        self.assertEqual(set(by_key), {"prefers_worked_examples", "weak_convexity"})
        self.assertEqual((by_key["prefers_worked_examples"].source_type, by_key["prefers_worked_examples"].status,
                          by_key["prefers_worked_examples"].review_status), ("chat_turn", "staged", "staged"))
        self.assertEqual(by_key["weak_convexity"].source_type, "conversation_reflection")
        self.assertEqual({m.source_conversation_id for m in by_key.values()}, {conversation_id})
        (summary,) = await self.rows(ConversationSummary, ConversationSummary.conversation_id == conversation_id)
        self.assertEqual(summary.summary, "Bond duration and rate sensitivity.")

        (bell,) = await self.rows(UserNotification, UserNotification.user_id == 1)
        self.assertEqual((bell.kind, bell.title, bell.route), ("memory", "从 ChatGPT 对话里整理出 2 条待确认记忆", "/memory"))
        again = await self.run_pass()  # the same memories again: nothing newly waits, so no second entry
        self.assertNotIn("notification", again)
        self.assertEqual(len(await self.rows(UserNotification)), 1)

    async def test_a_short_chat_stays_below_the_reflection_gate(self):
        await self.sync(exchanges(2))

        result = await self.run_pass()

        self.assertEqual(result, {"memory": "ok", "reflection": "ok", "activity": "ok", "notification": "ok"})
        self.assertEqual(self.model.scenarios, ["memory_extract"])

    async def test_one_aggregated_activity_event_per_chat_state(self):
        await self.sync(exchanges(3))
        conversation_id = await self.conversation_id()
        await self.run_pass()
        await self.run_pass()

        (event,) = await self.rows(LearningEvent, LearningEvent.user_id == 1)
        self.assertEqual((event.event_type, event.source, event.session_id), ("ai.question.asked", "chatgpt_sync", str(conversation_id)))
        self.assertEqual(event.event_data, {"conversation_id": conversation_id, "turns": 3, "chat_mode": "chatgpt_sync"})

        await self.sync(exchanges(3) + [("One more question about convexity?", "Convexity is the curvature of the price curve.")])
        await self.run_pass()
        events = await self.rows(LearningEvent, LearningEvent.user_id == 1)
        self.assertEqual([e.event_data["turns"] for e in events], [3, 4])

    async def test_mcp_memory_source_makes_no_model_call_and_writes_nothing(self):
        async with self.sessions.begin() as db:
            await set_memory_source(db, 1, "mcp")
        await self.sync(exchanges(6))

        result = await self.run_pass()

        self.assertEqual(result, {"skipped": "memory_source_mcp"})
        self.assertEqual(self.model.requests, [])
        self.assertEqual(await self.rows(UserMemory), [])
        self.assertEqual(await self.rows(LearningEvent), [])

    async def test_without_a_working_provider_the_heuristics_still_apply_for_free(self):
        self.model.replies["memory_extract"] = RuntimeError("API Key 未配置")
        self.model.replies["reflection"] = RuntimeError("API Key 未配置")
        await self.sync([*exchanges(6)[:-1], ("我喜欢用例子来学习债券", "好的，我们用例子来讲久期。")])

        result = await self.run_pass()

        self.assertEqual(result, {"memory": "ok", "reflection": "ok", "activity": "ok", "notification": "ok"})
        (memory,) = await self.rows(UserMemory, UserMemory.user_id == 1)
        self.assertEqual((memory.memory_key, memory.memory_value, memory.source_type, memory.status),
                         ("preference_like_0", "用例子来学习债券", "chat_turn", "staged"))
        self.assertEqual(len(await self.rows(LearningEvent, LearningEvent.user_id == 1)), 1)

    async def test_a_failing_step_is_logged_without_chat_text_and_does_not_block_the_next_ones(self):
        await self.sync(exchanges(6))

        async def broken(*_args, **_kwargs):
            raise RuntimeError(f"database said: {LAST_USER}")

        with patch.object(enrichment, "upsert_user_memories_from_turn", broken), \
                self.assertLogs("app.mcp.enrichment", "WARNING") as logged:
            result = await self.run_pass()

        self.assertEqual(result, {"memory": "failed", "reflection": "ok", "activity": "ok", "notification": "ok"})
        (line,) = logged.output
        self.assertIn("step=memory", line)
        self.assertIn("RuntimeError", line)
        self.assertNotIn(LAST_USER, line)
        self.assertEqual(self.model.scenarios, ["reflection"])
        self.assertEqual(len(await self.rows(LearningEvent, LearningEvent.user_id == 1)), 1)

    async def test_another_users_chat_is_never_read_or_sent_to_a_model(self):
        await self.sync(exchanges(6))
        conversation_id = await self.conversation_id()

        result = await run_internal_memory_pass(self.sessions, user_id=2, conversation_id=conversation_id)

        self.assertEqual(result, {"skipped": "no_exchange"})
        self.assertEqual(self.model.requests, [])
        self.assertEqual(await self.rows(UserMemory), [])
        self.assertEqual(await self.rows(LearningEvent), [])

    async def test_a_chat_deleted_before_the_pass_runs_is_skipped(self):
        await self.sync(exchanges(6))
        conversation_id = await self.conversation_id()
        async with self.sessions.begin() as db:
            (await db.scalar(select(ExternalChatSession))).status = "deleted"
            await db.delete(await db.get(ChatConversation, conversation_id))

        result = await self.run_pass(conversation_id=conversation_id)

        self.assertEqual(result, {"skipped": "no_exchange"})
        self.assertEqual(self.model.requests, [])


class ScheduleTests(EnrichmentCase):
    async def test_a_burst_of_syncs_costs_one_pass_that_reads_the_latest_exchange(self):
        await self.sync(exchanges(2))
        conversation_id = await self.conversation_id()
        tasks = [
            schedule_internal_memory_pass(self.sessions, user_id=1, conversation_id=conversation_id)
            for _ in range(4)
        ]
        await asyncio.gather(*tasks)

        self.assertEqual(self.model.scenarios, ["memory_extract"])
        self.assertIn(LAST_USER, self.model.prompt("memory_extract"))
        self.assertEqual(enrichment._latest, {})

    async def test_syncs_of_different_chats_are_not_merged(self):
        await self.sync(exchanges(2), session_id="a")
        await self.sync(exchanges(2), session_id="b")
        await asyncio.gather(*[
            schedule_internal_memory_pass(self.sessions, user_id=1, conversation_id=await self.conversation_id(session_id=name))
            for name in ("a", "b")
        ])

        self.assertEqual(self.model.scenarios, ["memory_extract", "memory_extract"])

    async def test_a_sync_that_arrives_while_a_pass_runs_gets_its_own_pass(self):
        await self.sync(exchanges(2))
        conversation_id = await self.conversation_id()
        started, release = asyncio.Event(), asyncio.Event()
        original = self.model.create_provider

        async def slow(**kwargs):
            started.set()
            await release.wait()
            return await original(**kwargs)

        with patch.object(AIProviderFactory, "create_provider", side_effect=slow):
            first = schedule_internal_memory_pass(self.sessions, user_id=1, conversation_id=conversation_id)
            await started.wait()
            second = schedule_internal_memory_pass(self.sessions, user_id=1, conversation_id=conversation_id)
            release.set()
            await asyncio.gather(first, second)

        self.assertEqual(self.model.scenarios, ["memory_extract", "memory_extract"])
        self.assertEqual(enrichment._latest, {})


if __name__ == "__main__":
    unittest.main()
