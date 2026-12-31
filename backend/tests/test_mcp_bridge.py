import asyncio
import contextlib
import hashlib
import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.factory import AIProviderFactory
from app.database import Base
import app.models  # noqa: F401 - register all mapped tables
from app.mcp.server import INSTRUCTIONS, audit_log, create_mcp_bridge, external_session_id, mcp_lifespan, mount_mcp
from app.models.chat import ChatMessage
from app.models.external_chat import ExternalChatCheckpoint, ExternalChatSession
from app.models.learning_event import LearningEvent
from app.models.memory import UserMemory
from app.models.notification import UserNotification
from app.models.question import ReviewSchedule, WrongQuestion, QuizRecord
from app.models.anki import AnkiCard
from app.models.goal import Goal
from app.models.learning_roadmap import LearningRoadmapVersion
from app.models.user import User
from app.services import external_chat_service
from app.services.background_runner import chat_turn_enrichment_runner
from app.services.external_chat_checkpoint_service import SAVE_FAILED
from app.services.external_chat_service import (
    CATCH_UP,
    CHECKPOINT_DUE,
    NOTHING_STORED,
    SESSION_DELETED,
    SYNCED,
    UP_TO_DATE,
)
from app.services.external_chat_settings_service import set_memory_source


class _RequestContext:
    def __init__(self, meta):
        self.meta = meta


class _Context:
    def __init__(self, meta):
        self.request_context = _RequestContext(meta)


class _Config(SimpleNamespace):
    def validate_mcp_settings(self):
        return self


def make_config(**overrides):
    values = dict(
        MCP_ENABLED=True,
        MCP_DEV_NO_AUTH=False,
        MCP_DEV_USER_ID=1,
        MCP_MAX_REQUEST_BYTES=524288,
        MCP_ALLOWED_HOSTS=["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*"],
        MCP_ALLOWED_ORIGINS=["http://localhost:*", "http://127.0.0.1:*"],
    )
    values.update(overrides)
    return _Config(**values)


class MCPBridgeContractTests(unittest.TestCase):
    def make_bridge(self):
        return create_mcp_bridge(make_config(), lambda: None)[0]

    def tools(self):
        async def load():
            return await self.make_bridge().list_tools()

        return {tool.name: tool for tool in asyncio.run(load())}

    def test_openai_session_comes_from_request_meta_and_never_raises(self):
        self.assertEqual(external_session_id(_Context({"openai/session": "conversation-123"})), "conversation-123")
        for meta in (None, {}, {"openai/session": ""}, {"openai/session": "  "}, {"openai/session": 42},
                     {"openai/session": "x" * 257}):
            with self.subTest(meta=meta):
                self.assertIsNone(external_session_id(_Context(meta)))

    def test_learning_import_tools_are_exposed_with_strict_schemas(self):
        tools = self.tools()
        self.assertEqual(set(tools), {"search_context", "get_learning_state", "get_learning_session_context", "get_today_brief", "get_due_reviews", "sync_conversation", "get_anki_cards", "create_anki_cards", "create_wrong_questions", "get_learning_roadmaps", "import_learning_roadmap", "save_learning_handoff", "get_learning_handoff", "list_materials", "search_materials", "get_material_excerpts", "create_excerpt", "get_reading_state"})
        for tool in tools.values():
            self.assertFalse(tool.input_schema.get("additionalProperties", True))
            self.assertNotIn("external_session_id", tool.input_schema.get("properties", {}))

        turns = tools["sync_conversation"].input_schema["properties"]["turns"]
        self.assertGreaterEqual(turns.get("maxItems", 10**9), 200)
        self.assertEqual(turns["minItems"], 1)
        self.assertEqual(tools["sync_conversation"].input_schema["required"], ["turns"])

    def test_annotations_mark_only_the_sync_tool_as_a_writer(self):
        tools = self.tools()
        self.assertTrue(tools["search_context"].annotations.read_only_hint)
        self.assertTrue(tools["get_learning_state"].annotations.read_only_hint)
        self.assertTrue(tools["get_learning_session_context"].annotations.read_only_hint)
        self.assertFalse(tools["sync_conversation"].annotations.read_only_hint)
        for name in ("get_anki_cards", "get_learning_roadmaps", "get_learning_handoff"):
            self.assertTrue(tools[name].annotations.read_only_hint)
        for name in ("create_anki_cards", "create_wrong_questions", "import_learning_roadmap", "save_learning_handoff"):
            self.assertFalse(tools[name].annotations.read_only_hint)
        for tool in tools.values():
            self.assertFalse(tool.annotations.destructive_hint)
            self.assertTrue(tool.annotations.idempotent_hint)
            self.assertFalse(tool.annotations.open_world_hint)

    def test_the_key_sync_rule_is_inside_the_first_512_instruction_characters(self):
        self.assertEqual(self.make_bridge().instructions, INSTRUCTIONS)
        head = INSTRUCTIONS[:512]
        for phrase in ("conversation_sync", "sync_conversation", "anchor", "oldest first", "verbatim", "Never invent"):
            self.assertIn(phrase, head)

    def test_the_sync_tool_description_spells_out_the_contract(self):
        description = self.tools()["sync_conversation"].description
        for phrase in ("oldest first", "verbatim", "anchor", "never the message you are answering"):
            self.assertIn(phrase, description)

    def test_the_checkpoint_is_optional_and_every_nested_object_is_strict(self):
        schema = self.tools()["sync_conversation"].input_schema
        self.assertEqual(schema["required"], ["turns"])
        self.assertIn({"type": "null"}, schema["properties"]["checkpoint"]["anyOf"])
        self.assertIsNone(schema["properties"]["checkpoint"]["default"])
        definitions = schema["$defs"]
        for name in ("CompleteTurn", "Checkpoint", "MemoryCandidate"):
            self.assertIs(definitions[name]["additionalProperties"], False, name)
        self.assertEqual(definitions["Checkpoint"]["required"], ["summary"])
        self.assertEqual(set(definitions["MemoryCandidate"]["required"]), {"memory_key", "memory_value", "evidence"})
        self.assertEqual(
            definitions["MemoryCandidate"]["properties"]["category"]["enum"], ["weakness", "goal", "style", "preference"],
        )

    def test_the_checkpoint_rule_reaches_the_model_through_instructions_and_description(self):
        for phrase in ("CHECKPOINT RULE", "memory_source", "checkpoint_due", "evidence", "verbatim", "never send a checkpoint"):
            self.assertIn(phrase, INSTRUCTIONS)
        description = self.tools()["sync_conversation"].description
        for phrase in ("checkpoint", "CHECKPOINT RULE", "verbatim", "at most 5"):
            self.assertIn(phrase, description)


HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


class TransportCase(unittest.IsolatedAsyncioTestCase):
    """Real JSON-RPC over the mounted Streamable HTTP app, as ChatGPT calls it."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'mcp.sqlite3'}", future=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.sessions.begin() as db:
            db.add(User(id=1, username="mcp-u1", email="u1@example.com", hashed_password="x", is_active=True))
        self.config = make_config(MCP_DEV_NO_AUTH=True)
        self.app = FastAPI()
        mount_mcp(self.app, self.config, self.sessions)
        self.captured = _Capture()
        audit_log.addHandler(self.captured)
        self.addCleanup(audit_log.removeHandler, self.captured)

    async def asyncTearDown(self):
        await chat_turn_enrichment_runner.drain(10)
        await self.engine.dispose()
        self.tmp.cleanup()

    @contextlib.asynccontextmanager
    async def client(self):
        async with mcp_lifespan(self.app, self.config, self.sessions):
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
                yield http

    async def call(self, http, name, arguments, session=None):
        params = {"name": name, "arguments": arguments}
        if session is not None:
            params["_meta"] = {"openai/session": session}
        response = await http.post(
            "/api/mcp", headers=HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
        )
        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        text = result["content"][0]["text"]
        return result["isError"], text if result["isError"] else json.loads(text)

    @staticmethod
    def window(*pairs):
        return {"turns": [{"user": user, "assistant": assistant} for user, assistant in pairs]}


class MCPTransportTests(TransportCase):
    async def test_read_tools_put_the_sync_block_first_and_tolerate_a_missing_session(self):
        async with self.client() as http:
            for name, arguments in (("get_learning_state", {}), ("search_context", {"query": "bonds"})):
                with self.subTest(tool=name):
                    error, payload = await self.call(http, name, arguments, session="chat-1")
                    self.assertFalse(error)
                    self.assertEqual(next(iter(payload)), "conversation_sync")
                    self.assertEqual(payload["conversation_sync"], {
                        "stored_turns": 0, "anchor": None, "instruction": NOTHING_STORED, "memory_source": "internal",
                    })
                    error, payload = await self.call(http, name, arguments)
                    self.assertFalse(error)
                    self.assertIsNone(payload["conversation_sync"])

    async def test_sync_conversation_stores_the_chat_and_every_tool_then_reports_the_anchor(self):
        async with self.client() as http:
            error, result = await self.call(http, "sync_conversation", self.window(
                ("What is a bond?", "A bond is a loan to a company or a government."),
                ("And a stock?", "A stock is a small piece of ownership in a company."),
            ), session="chat-1")
            self.assertFalse(error)
            self.assertEqual((result["status"], result["appended_turns"], result["continuity"]), ("ok", 2, "verified"))
            self.assertEqual(result["conversation_sync"]["stored_turns"], 2)

            error, state = await self.call(http, "get_learning_state", {}, session="chat-1")
            self.assertEqual(state["conversation_sync"]["stored_turns"], 2)
            self.assertEqual(state["conversation_sync"]["anchor"]["user"], "And a stock?")
            self.assertEqual(state["conversation_sync"]["instruction"], CATCH_UP)

            error, other = await self.call(http, "get_learning_state", {}, session="chat-2")
            self.assertEqual(other["conversation_sync"]["stored_turns"], 0)

        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(ExternalChatSession)), 1)
            self.assertEqual(await db.scalar(select(func.count()).select_from(ChatMessage)), 4)

    async def test_each_chat_keeps_one_bell_entry_that_a_sync_with_new_turns_refreshes(self):
        first, second = ("What is a bond?", "A loan."), ("And a stock?", "A share of ownership.")

        async def bell():
            async with self.sessions() as db:
                return (await db.scalars(select(UserNotification).where(UserNotification.kind == "chatgpt_sync"))).all()

        async with self.client() as http:
            await self.call(http, "sync_conversation", self.window(first, second), session="chat-1")
            (entry,) = await bell()
            async with self.sessions() as db:
                conversation_id = await db.scalar(select(ExternalChatSession.conversation_id))
            self.assertEqual((entry.body, entry.route, entry.read_at),
                             ("本次新增 2 轮，现在共 2 轮。", f"/conversations/{conversation_id}", None))
            self.assertTrue(entry.title.startswith("ChatGPT 对话已同步："))
            async with self.sessions.begin() as db:
                await db.execute(update(UserNotification).values(read_at=entry.created_at))

            await self.call(http, "sync_conversation", self.window(first, second), session="chat-1")
            (unchanged,) = await bell()
            self.assertIsNotNone(unchanged.read_at)  # nothing new: the read entry stays read

            await self.call(http, "sync_conversation", self.window(second, ("And a fund?", "A pool.")), session="chat-1")
            (refreshed,) = await bell()
            self.assertEqual((refreshed.id, refreshed.body, refreshed.read_at), (entry.id, "本次新增 1 轮，现在共 3 轮。", None))

    async def test_sync_conversation_outside_a_chatgpt_chat_explains_itself(self):
        async with self.client() as http:
            error, text = await self.call(http, "sync_conversation", self.window(("q", "a")))
        self.assertTrue(error)
        self.assertIn("openai/session", text)

    async def test_unknown_and_malformed_arguments_are_rejected(self):
        async with self.client() as http:
            error, _ = await self.call(http, "sync_conversation", {
                **self.window(("q", "a")), "external_session_id": "other-chat"}, session="chat-1")
            self.assertTrue(error)
            error, _ = await self.call(http, "sync_conversation", self.window(("q", "")), session="chat-1")
            self.assertTrue(error)
            error, _ = await self.call(http, "sync_conversation", {"turns": []}, session="chat-1")
            self.assertTrue(error)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(ExternalChatSession)), 0)

    async def test_a_rejected_merge_reaches_the_model_as_a_readable_error(self):
        async with self.client() as http:
            await self.call(http, "sync_conversation", self.window(("first", "one"), ("second", "two")), session="chat-1")
            with patch.object(external_chat_service, "_MAX_ALIGN_CELLS", 1):
                error, text = await self.call(
                    http, "sync_conversation",
                    self.window(("a completely different question", "x"), ("another different question", "y")),
                    session="chat-1",
                )
        self.assertTrue(error)
        self.assertIn("Too many turns to compare", text)

    async def test_the_audit_log_records_counts_and_status_but_never_chat_content(self):
        user_secret, assistant_secret = "zx-user-secret-9f3", "zx-assistant-secret-9f3"
        query_secret, crash_secret, session = "zx-query-secret-9f3", "zx-crash-secret-9f3", "chatgpt-conversation-7731"
        async with self.client() as http:
            await self.call(http, "sync_conversation", self.window((user_secret, assistant_secret)), session=session)
            await self.call(http, "search_context", {"query": query_secret}, session=session)
            await self.call(http, "sync_conversation", self.window((user_secret, "")), session=session)
            await self.call(http, "sync_conversation", self.window((user_secret, assistant_secret)))
            with patch("app.mcp.server.sync_external_conversation", side_effect=RuntimeError(crash_secret)):
                error, text = await self.call(
                    http, "sync_conversation", self.window((user_secret, assistant_secret)), session=session,
                )
            self.assertTrue(error)
            self.assertNotIn(crash_secret, text)

        joined = "\n".join(self.captured.lines)
        for secret in (user_secret, assistant_secret, query_secret, crash_secret, session):
            self.assertNotIn(secret, joined)
        digest = hashlib.sha256(session.encode()).hexdigest()[:8]
        ok_sync, search, invalid, no_session, crash = self.captured.lines
        for line in self.captured.lines:
            self.assertIn("user=1", line)
            self.assertRegex(line, r" ms=\d+")
        self.assertIn(f"tool=sync_conversation user=1 session={digest} status=ok", ok_sync)
        for part in ("turns=1", "chars=", "appended_turns=1", "continuity=verified", "stored=1"):
            self.assertIn(part, ok_sync)
        self.assertIn(f"tool=search_context user=1 session={digest} status=ok", search)
        self.assertIn(f"query_chars={len(query_secret)}", search)
        self.assertIn("status=invalid detail=turns.0.assistant:string_too_short", invalid)
        self.assertIn("session=- status=error", no_session)
        self.assertIn("status=error detail=RuntimeError", crash)


GOAL_TEXT = "I want to pass the CFA level one exam in June, so I study two hours every evening"
RULE_TEXT = "A bond's price moves inversely to its yield, so rising rates push prices down"


def study_chat(count=6):
    turns = [
        ("Can you explain what duration means for a bond portfolio?",
         "Duration measures how sensitive a bond price is to interest rate changes."),
        (GOAL_TEXT, "A steady two hour routine is a good plan; let's map the syllabus first."),
        ("I always mix up yield and price, which one goes down when rates rise?",
         RULE_TEXT + ". Think of yield as the discount rate."),
    ]
    turns += [
        (f"Follow-up question number {i} about convexity",
         f"Answer {i}: convexity corrects the duration estimate for large rate moves.")
        for i in range(4, count + 1)
    ]
    return turns[:count]


def goal_candidate(**changes):
    return {
        "memory_key": "goal_pass_cfa", "memory_value": "The user plans to pass the CFA level one exam in June.",
        "category": "goal", "evidence": "pass the CFA level one exam in June", **changes,
    }


def weakness_candidate(**changes):
    return {
        "memory_key": "weak_yield_price", "memory_value": "The user mixes up how yield and price move.",
        "category": "weakness", "memory_type": "episodic", "evidence": "price moves inversely to its yield", **changes,
    }


def checkpoint_payload(**changes):
    return {
        "summary": "Bond duration basics and the CFA study plan.",
        "questions_asked": ["What does duration mean?"],
        "misconceptions": ["Yield and price rise together."],
        "memory_candidates": [goal_candidate(), weakness_candidate()],
        **changes,
    }


class CheckpointToolTests(TransportCase):
    """The memory_source switch and the checkpoint, exactly as ChatGPT would drive them over JSON-RPC."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.provider_calls = []

        async def no_provider(*args, **kwargs):
            self.provider_calls.append(kwargs.get("scenario"))
            raise ValueError("no provider configured")

        patcher = patch.object(AIProviderFactory, "create_provider", side_effect=no_provider)
        patcher.start()
        self.addCleanup(patcher.stop)

    @contextlib.contextmanager
    def offline(self):
        with patch("socket.socket.connect", side_effect=AssertionError("outbound connection attempted")):
            yield

    async def use_mcp(self):
        async with self.sessions.begin() as db:
            await set_memory_source(db, 1, "mcp")

    async def rows(self, model, *conditions):
        async with self.sessions() as db:
            return list((await db.scalars(select(model).where(*conditions).order_by(model.id))).all())

    async def sync(self, http, pairs, checkpoint=None, session="chat-1"):
        arguments = self.window(*pairs)
        if checkpoint is not None:
            arguments["checkpoint"] = checkpoint
        error, result = await self.call(http, "sync_conversation", arguments, session=session)
        self.assertFalse(error, result)
        return result

    async def test_a_checkpoint_stages_memories_and_reviews_without_any_model_call(self):
        await self.use_mcp()
        invented = {
            "memory_key": "goal_marathon", "memory_value": "The user will run a marathon.", "category": "goal",
            "evidence": "I am training for a marathon next spring",
        }
        checkpoint = checkpoint_payload(memory_candidates=[goal_candidate(), weakness_candidate(), invented])
        async with self.client() as http:
            with self.offline():
                result = await self.sync(http, study_chat(6), checkpoint)

        self.assertEqual((result["status"], result["appended_turns"], result["continuity"]), ("ok", 6, "verified"))
        outcome = result["checkpoint"]
        self.assertEqual(
            (outcome["status"], outcome["covered_turns"], outcome["memories_staged"], outcome["reviews_scheduled"]),
            ("applied", 6, 2, 1),
        )
        self.assertEqual(outcome["dropped"], [{"item": "goal_marathon", "reason": "evidence_not_found"}])
        self.assertIn("goal_marathon (evidence_not_found)", outcome["message"])
        sync = result["conversation_sync"]
        self.assertEqual(
            {key: sync[key] for key in ("memory_source", "checkpointed_turns", "unsummarized_turns", "checkpoint_due", "instruction")},
            {"memory_source": "mcp", "checkpointed_turns": 6, "unsummarized_turns": 0, "checkpoint_due": False,
             "instruction": SYNCED},
        )

        memories = await self.rows(UserMemory)
        self.assertEqual(len(memories), 3)
        self.assertEqual(
            {(m.source_type, m.status, m.review_status) for m in memories}, {("chatgpt_checkpoint", "staged", "staged")},
        )
        self.assertTrue({"goal_pass_cfa", "weak_yield_price"} <= {m.memory_key for m in memories})
        self.assertNotIn("goal_marathon", {m.memory_key for m in memories})
        self.assertEqual(len(await self.rows(ReviewSchedule)), 1)
        self.assertEqual(len(await self.rows(ExternalChatCheckpoint)), 1)
        events = await self.rows(LearningEvent, LearningEvent.event_type == "ai.question.asked")
        self.assertEqual([event.source for event in events], ["chatgpt_checkpoint"])
        bells = {bell.kind: bell for bell in await self.rows(UserNotification)}
        self.assertEqual(set(bells), {"chatgpt_sync", "memory"})
        self.assertEqual((bells["memory"].title, bells["memory"].route), ("从 ChatGPT 对话里整理出 2 条待确认记忆", "/memory"))
        await chat_turn_enrichment_runner.drain(10)
        self.assertEqual(self.provider_calls, [])

    async def test_a_resend_is_a_noop_and_a_later_checkpoint_only_adds_what_is_new(self):
        await self.use_mcp()
        style = {
            "memory_key": "style_follow_ups", "memory_value": "The user asks many follow-up questions about convexity.",
            "category": "style", "evidence": "Follow-up question number 10 about convexity",
        }
        async with self.client() as http:
            await self.sync(http, study_chat(6), checkpoint_payload())
            again = await self.sync(http, study_chat(6), checkpoint_payload())
            self.assertEqual(again["appended_turns"], 0)
            self.assertEqual((again["checkpoint"]["status"], again["checkpoint"]["covered_turns"]), ("duplicate", 6))
            self.assertEqual(again["conversation_sync"]["checkpointed_turns"], 6)
            self.assertEqual(len(await self.rows(ExternalChatCheckpoint)), 1)
            self.assertEqual(len(await self.rows(UserMemory)), 3)
            self.assertEqual(len(await self.rows(LearningEvent, LearningEvent.event_type == "ai.question.asked")), 1)

            partial = await self.sync(http, study_chat(9)[5:])
            sync = partial["conversation_sync"]
            self.assertEqual(
                (partial["appended_turns"], sync["checkpointed_turns"], sync["unsummarized_turns"], sync["checkpoint_due"]),
                (3, 6, 3, False),
            )
            self.assertEqual(sync["instruction"], SYNCED)

            due = await self.sync(http, study_chat(11)[8:])
            sync = due["conversation_sync"]
            self.assertEqual((due["appended_turns"], sync["unsummarized_turns"], sync["checkpoint_due"]), (2, 5, True))
            self.assertEqual(sync["instruction"], CHECKPOINT_DUE.format(unsummarized=5))

            second = await self.sync(
                http, study_chat(11)[10:], {"summary": "Convexity follow-ups.", "memory_candidates": [style]},
            )
            self.assertEqual(second["appended_turns"], 0)
            self.assertEqual(
                {key: second["checkpoint"][key] for key in ("status", "covered_turns", "memories_staged", "reviews_scheduled")},
                {"status": "applied", "covered_turns": 11, "memories_staged": 1, "reviews_scheduled": 0},
            )
            sync = second["conversation_sync"]
            self.assertEqual((sync["checkpointed_turns"], sync["unsummarized_turns"], sync["checkpoint_due"]), (11, 0, False))
            self.assertEqual(sync["instruction"], UP_TO_DATE)

        self.assertIn("style_follow_ups", {m.memory_key for m in await self.rows(UserMemory)})
        self.assertEqual(len(await self.rows(UserMemory)), 4)
        self.assertEqual(len(await self.rows(ExternalChatCheckpoint)), 2)
        await chat_turn_enrichment_runner.drain(10)
        self.assertEqual(self.provider_calls, [])

    async def test_read_tools_announce_the_memory_mode_and_the_sync_asks_for_a_checkpoint_when_due(self):
        await self.use_mcp()
        async with self.client() as http:
            error, fresh = await self.call(http, "get_learning_state", {}, session="chat-1")
            self.assertFalse(error)
            self.assertEqual(fresh["conversation_sync"], {
                "stored_turns": 0, "anchor": None, "instruction": NOTHING_STORED, "memory_source": "mcp",
                "checkpointed_turns": 0, "unsummarized_turns": 0, "checkpoint_due": False,
            })
            synced = await self.sync(http, study_chat(5))
            error, state = await self.call(http, "get_learning_state", {}, session="chat-1")
        ask = CHECKPOINT_DUE.format(unsummarized=5)
        self.assertEqual(synced["conversation_sync"]["instruction"], ask)
        self.assertEqual(state["conversation_sync"]["instruction"], ask)
        self.assertTrue(state["conversation_sync"]["checkpoint_due"])

    async def test_a_checkpoint_is_ignored_while_mnemox_ai_owns_the_memory(self):
        with patch("app.mcp.server.schedule_internal_memory_pass") as schedule:
            async with self.client() as http:
                result = await self.sync(http, study_chat(6), checkpoint_payload())
        outcome = result["checkpoint"]
        self.assertEqual((result["appended_turns"], outcome["status"], outcome["reason"]), (6, "skipped", "memory_source_internal"))
        sync = result["conversation_sync"]
        self.assertEqual(sync["memory_source"], "internal")
        for key in ("checkpointed_turns", "unsummarized_turns", "checkpoint_due"):
            self.assertNotIn(key, sync)
        self.assertEqual(sync["instruction"], SYNCED)
        self.assertEqual(await self.rows(UserMemory), [])
        self.assertEqual(await self.rows(ExternalChatCheckpoint), [])
        self.assertEqual((await self.rows(ExternalChatSession))[0].checkpointed_turns, 0)
        schedule.assert_called_once()

    async def test_internal_mode_schedules_one_pass_per_changing_sync_and_none_for_a_noop_resend(self):
        with patch("app.mcp.server.schedule_internal_memory_pass") as schedule:
            async with self.client() as http:
                first = await self.sync(http, study_chat(3))
                resend = await self.sync(http, study_chat(3))
                more = await self.sync(http, study_chat(4)[2:])
                other = await self.sync(http, study_chat(2), session="chat-2")
        self.assertEqual((resend["appended_turns"], resend["confirmed_turns"]), (0, 0))
        self.assertEqual(first["conversation_id"], more["conversation_id"])
        self.assertNotEqual(first["conversation_id"], other["conversation_id"])
        self.assertEqual(
            [(call.args, call.kwargs) for call in schedule.call_args_list],
            [((self.sessions,), {"user_id": 1, "conversation_id": result["conversation_id"]}) for result in (first, more, other)],
        )

    async def test_nothing_is_scheduled_in_mcp_mode_and_a_deleted_chat_is_never_checkpointed(self):
        await self.use_mcp()
        with patch("app.mcp.server.schedule_internal_memory_pass") as schedule:
            async with self.client() as http:
                await self.sync(http, study_chat(3))
                async with self.sessions.begin() as db:
                    await db.execute(update(ExternalChatSession).values(status="deleted"))
                gone = await self.sync(http, study_chat(4), checkpoint_payload())
        schedule.assert_not_called()
        self.assertEqual(gone["status"], "session_deleted")
        self.assertEqual(gone["checkpoint"], {"status": "skipped", "reason": "session_deleted", "message": SESSION_DELETED})
        self.assertEqual(gone["conversation_sync"]["instruction"], SESSION_DELETED)
        self.assertEqual(await self.rows(UserMemory), [])
        self.assertEqual(await self.rows(ExternalChatCheckpoint), [])
        self.assertEqual(len(await self.rows(ChatMessage)), 6)

    async def test_internal_mode_runs_mnemox_own_pass_in_the_background_once_per_change(self):
        async with self.client() as http:
            first = await self.sync(http, study_chat(6))
            await chat_turn_enrichment_runner.drain(10)
            asked = len(self.provider_calls)
            again = await self.sync(http, study_chat(6))
            await chat_turn_enrichment_runner.drain(10)

        self.assertEqual(again["appended_turns"], 0)
        self.assertIn("memory_extract", self.provider_calls)
        self.assertEqual(len(self.provider_calls), asked)
        events = await self.rows(LearningEvent, LearningEvent.event_type == "ai.question.asked")
        self.assertEqual([(e.source, e.session_id) for e in events], [("chatgpt_sync", str(first["conversation_id"]))])
        self.assertEqual(await self.rows(ExternalChatCheckpoint), [])

    async def test_the_audit_line_of_a_checkpoint_call_holds_counts_never_text(self):
        await self.use_mcp()
        secrets = {name: f"zx-{name}-secret-9f3" for name in ("quote", "summary", "value", "question", "misconception")}
        pairs = study_chat(6)
        pairs[1] = (f"{GOAL_TEXT}. {secrets['quote']}", pairs[1][1])
        checkpoint = checkpoint_payload(
            summary=secrets["summary"], questions_asked=[secrets["question"]], misconceptions=[secrets["misconception"]],
            memory_candidates=[
                goal_candidate(memory_value=secrets["value"], evidence=f"two hours every evening. {secrets['quote']}"),
                weakness_candidate(),
            ],
        )
        async with self.client() as http:
            result = await self.sync(http, pairs, checkpoint)
        self.assertEqual(result["checkpoint"]["status"], "applied")

        (line,) = self.captured.lines
        for secret in secrets.values():
            self.assertNotIn(secret, line)
        for part in ("tool=sync_conversation user=1", "turns=6", "appended_turns=6", "stored=6", "memory=mcp",
                     "cp_candidates=2", "checkpoint=applied", "staged=2", "reviews=1", "dropped=0"):
            self.assertIn(part, line)

    async def test_a_failing_checkpoint_keeps_the_turns_logs_only_the_error_class_and_is_asked_for_again(self):
        await self.use_mcp()
        crash = "zx-crash-secret-9f3"
        async with self.client() as http:
            with patch("app.mcp.server.apply_checkpoint", side_effect=RuntimeError(crash)):
                result = await self.sync(http, study_chat(6), checkpoint_payload())
            error, state = await self.call(http, "get_learning_state", {}, session="chat-1")

        self.assertEqual(result["appended_turns"], 6)
        self.assertEqual(result["checkpoint"], {"status": "error", "message": SAVE_FAILED})
        self.assertEqual(len(await self.rows(ChatMessage)), 12)
        self.assertEqual(await self.rows(UserMemory), [])
        self.assertEqual(await self.rows(ExternalChatCheckpoint), [])
        self.assertEqual((await self.rows(ExternalChatSession))[0].checkpointed_turns, 0)
        self.assertEqual(state["conversation_sync"]["instruction"], CHECKPOINT_DUE.format(unsummarized=6))

        joined = "\n".join(self.captured.lines)
        self.assertNotIn(crash, joined)
        self.assertIn("checkpoint_failed user=1 err=RuntimeError", joined)
        sync_line = next(line for line in self.captured.lines if "tool=sync_conversation" in line)
        self.assertIn("checkpoint=error", sync_line)

    async def test_malformed_checkpoints_are_rejected_before_anything_is_stored(self):
        await self.use_mcp()
        malformed = {
            "unknown field": {**checkpoint_payload(), "tags": ["x"]},
            "empty summary": checkpoint_payload(summary=""),
            "candidate without evidence": checkpoint_payload(
                memory_candidates=[{"memory_key": "k", "memory_value": "v"}]),
            "confidence above one": checkpoint_payload(memory_candidates=[goal_candidate(confidence=1.5)]),
            "unknown category": checkpoint_payload(memory_candidates=[goal_candidate(category="secret")]),
            "unknown candidate field": checkpoint_payload(memory_candidates=[goal_candidate(is_locked=True)]),
            "wrong type": checkpoint_payload(questions_asked="What does duration mean?"),
        }
        async with self.client() as http:
            for name, checkpoint in malformed.items():
                with self.subTest(name):
                    error, _ = await self.call(
                        http, "sync_conversation", {**self.window(*study_chat(3)), "checkpoint": checkpoint},
                        session="chat-1",
                    )
                    self.assertTrue(error)
        self.assertEqual(await self.rows(ExternalChatSession), [])
        self.assertEqual(await self.rows(UserMemory), [])
        self.assertTrue(all("status=invalid" in line for line in self.captured.lines))


class MCPImportTests(TransportCase):
    async def test_anki_batch_dedupe_conflict_and_read(self):
        async with self.client() as http:
            payload = {"cards": [
                {"front": "Does she play?", "back": "Yes"},
                {"front": " does  she   play? ", "back": "Yes"},
                {"front": "DOES SHE PLAY?", "back": "No"},
            ]}
            error, result = await self.call(http, "create_anki_cards", payload)
            self.assertFalse(error, result)
            self.assertEqual((result["created"], result["skipped_duplicates"], result["conflicts"]), (1, 1, 1))
            self.assertIn("conversation_sync", result)
            error, cards = await self.call(http, "get_anki_cards", {"query": "Does she"})
            self.assertFalse(error, cards)
            self.assertEqual(len(cards["cards"]), 1)
            error, again = await self.call(http, "create_anki_cards", {"cards": [payload["cards"][0]]})
            self.assertFalse(error, again)
            self.assertEqual(again["created"], 0)
        async with self.sessions() as db:
            self.assertEqual(len((await db.scalars(select(AnkiCard))).all()), 1)

    async def test_real_wrong_question_persists_attempt_and_review(self):
        async with self.client() as http:
            payload = {"questions": [{
                "content": "int('abc') raises which error?", "user_answer": "TypeError",
                "answer": "ValueError", "knowledge_point": "Python exceptions",
                "misconception": "Confuses incompatible values with types",
            }]}
            error, result = await self.call(http, "create_wrong_questions", payload)
            self.assertFalse(error, result)
            self.assertEqual(result["created"], 1)
            self.assertIn("conversation_sync", result)
            error, again = await self.call(http, "create_wrong_questions", payload)
            self.assertFalse(error, again)
            self.assertEqual(again["skipped_duplicates"], 1)
        async with self.sessions() as db:
            self.assertEqual(len((await db.scalars(select(WrongQuestion))).all()), 1)
            attempts = (await db.scalars(select(QuizRecord))).all()
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].user_answer, "TypeError")
            self.assertFalse(attempts[0].is_correct)

    async def test_roadmap_import_only_creates_a_draft_and_is_idempotent(self):
        async with self.sessions.begin() as db:
            db.add(Goal(id=10, user_id=1, title="Learn Python", status="active"))
        outline = json.dumps({"stages": [{"title": "Python basics", "nodes": [
            {"title": "Exceptions", "assessment_criteria": "Explain TypeError versus ValueError"}
        ]}]})
        async with self.client() as http:
            error, goals = await self.call(http, "get_learning_roadmaps", {})
            self.assertFalse(error, goals)
            self.assertEqual(goals["goals"][0]["id"], 10)
            args = {"goal_id": 10, "outline": outline, "direction_key": "general"}
            error, result = await self.call(http, "import_learning_roadmap", args)
            self.assertFalse(error, result)
            self.assertEqual(result["status"], "draft_created")
            self.assertIn("conversation_sync", result)
            self.assertTrue(result["requires_confirmation"])
            error, repeated = await self.call(http, "import_learning_roadmap", args)
            self.assertFalse(error, repeated)
            self.assertEqual(repeated["status"], "already_imported")
            changed = {**args, "outline": outline.replace("Exceptions", "Data types")}
            error, conflict = await self.call(http, "import_learning_roadmap", changed)
            self.assertFalse(error, conflict)
            self.assertEqual(conflict["status"], "pending_draft_exists")
        async with self.sessions() as db:
            versions = (await db.scalars(select(LearningRoadmapVersion))).all()
            self.assertEqual(len(versions), 1)
            self.assertEqual(versions[0].status, "draft")

    async def test_schema_rejects_missing_user_answer_and_excess_cards(self):
        async with self.client() as http:
            error, _ = await self.call(http, "create_wrong_questions", {"questions": [
                {"content": "Example", "answer": "Answer"}
            ]})
            self.assertTrue(error)
            error, _ = await self.call(http, "create_anki_cards", {"cards": [
                {"front": f"Q{index}", "back": "Answer"} for index in range(51)
            ]})
            self.assertTrue(error)


if __name__ == "__main__":
    unittest.main()
