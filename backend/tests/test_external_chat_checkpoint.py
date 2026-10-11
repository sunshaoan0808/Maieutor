import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.factory import AIProviderFactory
import app.models  # noqa: F401 - register all mapped tables
from app.database import Base
from app.mcp.schemas import Checkpoint, CompleteTurn, MemoryCandidate
from app.models.chat import ChatConversation
from app.models.external_chat import ExternalChatCheckpoint, ExternalChatSession
from app.models.learning_event import LearningEvent
from app.models.memory import ConversationSummary, MemoryDeclaration, UserMemory
from app.models.question import ReviewSchedule
from app.models.user import User
from app.services.external_chat_checkpoint_service import apply_checkpoint
from app.services.external_chat_service import (
    CHECKPOINT_DUE,
    SYNCED,
    UNVERIFIED,
    get_sync_state,
    sync_external_conversation,
)
from app.services.external_chat_settings_service import get_memory_source, set_memory_source
from app.services.memory_service import misconception_memory_key

GOAL_TEXT = "I want to pass the CFA level one exam in June, so I study two hours every evening"
CONFUSED_TEXT = "I always mix up yield and price, which one goes down when rates rise?"
RULE_TEXT = "A bond's price moves inversely to its yield, so rising rates push prices down"
GOAL_QUOTE = "pass the CFA level one exam in June"
RULE_QUOTE = "price moves inversely to its yield"


def chat(count=6):
    turns = [
        ("Can you explain what duration means for a bond portfolio?",
         "Duration measures how sensitive a bond price is to interest rate changes."),
        (GOAL_TEXT, "A steady two hour routine is a good plan; let's map the syllabus first."),
        (CONFUSED_TEXT, RULE_TEXT + ". Think of yield as the discount rate."),
    ]
    turns += [
        (f"Follow-up question number {i} about convexity",
         f"Answer {i}: convexity corrects the duration estimate for large rate moves.")
        for i in range(4, count + 1)
    ]
    return turns[:count]


def goal(**changes):
    return MemoryCandidate(**{
        "memory_key": "goal_pass_cfa", "memory_value": "The user plans to pass the CFA level one exam in June.",
        "category": "goal", "memory_type": "semantic", "evidence": GOAL_QUOTE, **changes,
    })


def weakness(**changes):
    return MemoryCandidate(**{
        "memory_key": "weak_yield_price", "memory_value": "The user mixes up how yield and price move.",
        "category": "weakness", "memory_type": "episodic", "evidence": RULE_QUOTE, **changes,
    })


def checkpoint(**changes):
    return Checkpoint(**{
        "summary": "Bond duration basics and the CFA study plan.",
        "questions_asked": ["What does duration mean?"],
        "misconceptions": ["Yield and price rise together."],
        "memory_candidates": [goal(), weakness()],
        **changes,
    })


class CheckpointCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'cp.sqlite3'}", future=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.sessions.begin() as db:
            db.add_all([
                User(id=1, username="cp-u1", email="u1@example.com", hashed_password="x", is_active=True),
                User(id=2, username="cp-u2", email="u2@example.com", hashed_password="x", is_active=True),
            ])

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def use_mcp(self, *user_ids):
        async with self.sessions.begin() as db:
            for user_id in user_ids:
                await set_memory_source(db, user_id, "mcp")

    async def sync(self, user_id, session_id, pairs, **options):
        turns = [CompleteTurn(user=user, assistant=assistant) for user, assistant in pairs]
        async with self.sessions.begin() as db:
            return await sync_external_conversation(
                db, user_id=user_id, external_session_id=session_id, turns=turns, **options,
            )

    async def apply(self, user_id, session_id, cp):
        async with self.sessions.begin() as db:
            return await apply_checkpoint(db, user_id=user_id, external_session_id=session_id, checkpoint=cp)

    async def state(self, user_id, session_id):
        async with self.sessions() as db:
            return await get_sync_state(db, user_id=user_id, external_session_id=session_id)

    async def rows(self, model, *conditions):
        async with self.sessions() as db:
            return list((await db.scalars(select(model).where(*conditions).order_by(model.id))).all())

    async def count(self, model, *conditions):
        return len(await self.rows(model, *conditions))

    async def mapping(self, user_id=1, session_id="chat"):
        (row,) = await self.rows(
            ExternalChatSession,
            ExternalChatSession.user_id == user_id, ExternalChatSession.external_session_id == session_id,
        )
        return row

    async def memories(self, user_id=1):
        return await self.rows(UserMemory, UserMemory.user_id == user_id)

    async def prepared(self, count=6, user_id=1, session_id="chat"):
        await self.use_mcp(user_id)
        await self.sync(user_id, session_id, chat(count))


class ApplyCheckpointTests(CheckpointCase):
    async def test_internal_memory_source_ignores_the_checkpoint(self):
        await self.sync(1, "chat", chat())
        result = await self.apply(1, "chat", checkpoint())
        self.assertEqual((result["status"], result["reason"]), ("skipped", "memory_source_internal"))
        self.assertEqual(await self.memories(), [])
        self.assertEqual(await self.count(ExternalChatCheckpoint), 0)
        self.assertEqual((await self.mapping()).checkpointed_turns, 0)
        async with self.sessions() as db:
            self.assertEqual(await get_memory_source(db, 1), "internal")

    async def test_a_checkpoint_stages_memories_reviews_summary_and_one_learning_event(self):
        await self.prepared()
        result = await self.apply(1, "chat", checkpoint())
        self.assertEqual(
            {key: result[key] for key in ("status", "covered_turns", "summary_saved", "memories_staged",
                                          "reviews_scheduled", "dropped", "ignored_over_limit")},
            {"status": "applied", "covered_turns": 6, "summary_saved": True, "memories_staged": 2,
             "reviews_scheduled": 1, "dropped": [], "ignored_over_limit": 0},
        )
        mapping = await self.mapping()
        self.assertEqual(mapping.checkpointed_turns, 6)

        by_key = {memory.memory_key: memory for memory in await self.memories()}
        misconception_key = misconception_memory_key("Yield and price rise together.")
        self.assertEqual(set(by_key), {"goal_pass_cfa", "weak_yield_price", misconception_key})
        for memory in by_key.values():
            self.assertEqual((memory.status, memory.review_status, memory.source_type, memory.is_locked),
                             ("staged", "staged", "chatgpt_checkpoint", 0))
            self.assertEqual(memory.source_conversation_id if memory.memory_key != misconception_key else None,
                             mapping.conversation_id if memory.memory_key != misconception_key else None)
        self.assertEqual((by_key["goal_pass_cfa"].category, by_key["goal_pass_cfa"].memory_type), ("goal", "semantic"))
        self.assertEqual((by_key["weak_yield_price"].category, by_key["weak_yield_price"].memory_type),
                         ("weakness", "episodic"))
        self.assertEqual((by_key[misconception_key].category, by_key[misconception_key].memory_type),
                         ("misconception", "episodic"))
        self.assertEqual(
            json.loads(by_key["goal_pass_cfa"].evidence),
            [{"kind": "chatgpt_checkpoint", "conversation_id": mapping.conversation_id, "material_id": None,
              "quote": GOAL_QUOTE}],
        )

        (review,) = await self.rows(ReviewSchedule, ReviewSchedule.user_id == 1)
        self.assertEqual((review.item_type, review.item_id, review.status),
                         ("reflection", by_key[misconception_key].id, "pending"))

        (summary,) = await self.rows(ConversationSummary, ConversationSummary.conversation_id == mapping.conversation_id)
        self.assertEqual(summary.summary, "Bond duration basics and the CFA study plan.")
        self.assertEqual(json.loads(summary.questions_asked), ["What does duration mean?"])
        self.assertEqual(json.loads(summary.misconceptions), ["Yield and price rise together."])
        self.assertEqual((summary.reflection_turn_count, summary.message_count), (12, 12))

        (event,) = await self.rows(LearningEvent, LearningEvent.user_id == 1)
        self.assertEqual((event.event_type, event.source), ("ai.question.asked", "chatgpt_checkpoint"))
        self.assertEqual(event.event_data, {
            "conversation_id": mapping.conversation_id, "turns": 6, "questions": 1,
            "memories_staged": 2, "chat_mode": "chatgpt_checkpoint",
        })

        (ledger,) = await self.rows(ExternalChatCheckpoint)
        self.assertEqual((ledger.user_id, ledger.covered_turns), (1, 6))
        self.assertEqual(json.loads(ledger.result), {
            "dropped": 0, "ignored_over_limit": 0, "memories_staged": 2, "reviews_scheduled": 1,
        })
        self.assertNotIn(GOAL_QUOTE, ledger.result)

    async def test_declarations_never_receive_the_raw_quote(self):
        await self.prepared()
        await self.apply(1, "chat", checkpoint())
        declarations = await self.rows(MemoryDeclaration, MemoryDeclaration.user_id == 1)
        self.assertTrue(declarations)
        for declaration in declarations:
            self.assertNotIn(GOAL_QUOTE, declaration.evidence or "")
            self.assertNotIn(RULE_QUOTE, declaration.evidence or "")
            self.assertEqual(declaration.created_by, "model")
            self.assertEqual(declaration.model_version, "chatgpt-checkpoint-v1")

    async def test_a_resent_checkpoint_changes_nothing(self):
        await self.prepared()
        await self.apply(1, "chat", checkpoint())
        before = (
            await self.count(UserMemory, UserMemory.user_id == 1), await self.count(ReviewSchedule),
            await self.count(LearningEvent), await self.count(ExternalChatCheckpoint),
            await self.count(MemoryDeclaration),
        )
        again = await self.apply(1, "chat", checkpoint())
        self.assertEqual((again["status"], again["covered_turns"]), ("duplicate", 6))
        self.assertEqual(
            (await self.count(UserMemory, UserMemory.user_id == 1), await self.count(ReviewSchedule),
             await self.count(LearningEvent), await self.count(ExternalChatCheckpoint),
             await self.count(MemoryDeclaration)),
            before,
        )

    async def test_a_cosmetically_different_resend_is_the_same_checkpoint(self):
        await self.prepared()
        await self.apply(1, "chat", checkpoint())
        padded = checkpoint(summary="  Bond duration basics ​and the CFA   study plan.\n")
        self.assertEqual((await self.apply(1, "chat", padded))["status"], "duplicate")

    async def test_a_later_checkpoint_updates_the_same_memory_instead_of_duplicating_it(self):
        await self.prepared()
        await self.apply(1, "chat", checkpoint())
        await self.sync(1, "chat", chat(11))
        state = await self.state(1, "chat")
        self.assertEqual((state["stored_turns"], state["checkpointed_turns"], state["unsummarized_turns"]), (11, 6, 5))
        self.assertTrue(state["checkpoint_due"])

        second = await self.apply(1, "chat", checkpoint(
            summary="Convexity follow-ups after the duration basics.",
            memory_candidates=[goal(memory_value="The user is sitting CFA level one in June and studies nightly.")],
            misconceptions=[],
        ))
        self.assertEqual((second["status"], second["covered_turns"], second["memories_staged"]), ("applied", 11, 1))
        goals = [m for m in await self.memories() if m.memory_key == "goal_pass_cfa"]
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0].memory_value, "The user is sitting CFA level one in June and studies nightly.")
        self.assertEqual(await self.count(ExternalChatCheckpoint), 2)
        self.assertEqual((await self.mapping()).checkpointed_turns, 11)
        state = await self.state(1, "chat")
        self.assertEqual((state["unsummarized_turns"], state["checkpoint_due"]), (0, False))

    async def test_a_quote_that_is_not_in_the_chat_drops_only_that_memory(self):
        await self.prepared()
        result = await self.apply(1, "chat", checkpoint(memory_candidates=[
            goal(), weakness(memory_key="made_up", evidence="the user is secretly an actuary at a bank"),
        ]))
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["memories_staged"], 1)
        self.assertEqual(result["dropped"], [{"item": "made_up", "reason": "evidence_not_found"}])
        self.assertIn("made_up (evidence_not_found)", result["message"])
        keys = {m.memory_key for m in await self.memories()}
        self.assertIn("goal_pass_cfa", keys)
        self.assertNotIn("made_up", keys)

    async def test_personal_facts_need_a_quote_from_the_user_not_the_assistant(self):
        await self.prepared()
        result = await self.apply(1, "chat", checkpoint(memory_candidates=[
            goal(memory_key="pref_assistant_words", category="preference", evidence=RULE_QUOTE),
            weakness(),
        ]))
        self.assertEqual(result["dropped"], [{"item": "pref_assistant_words", "reason": "evidence_not_from_user"}])
        self.assertEqual({m.memory_key for m in await self.memories() if m.category != "misconception"},
                         {"weak_yield_price"})

    async def test_quotes_match_ignoring_case_spacing_and_punctuation_but_must_be_long_enough(self):
        await self.prepared()
        result = await self.apply(1, "chat", checkpoint(memory_candidates=[
            goal(evidence="  PASS the CFA   level-one exam, in June "),
            weakness(memory_key="too_short", evidence="CFA"),
        ]))
        self.assertEqual(result["memories_staged"], 1)
        self.assertEqual(result["dropped"], [{"item": "too_short", "reason": "evidence_too_short"}])

    async def test_a_quote_spanning_two_messages_is_not_evidence(self):
        await self.prepared()
        spanning = "Duration measures how sensitive a bond price is to interest rate changes. A steady two hour routine"
        result = await self.apply(1, "chat", checkpoint(memory_candidates=[weakness(evidence=spanning)]))
        self.assertEqual(result["dropped"], [{"item": "weak_yield_price", "reason": "evidence_not_found"}])

    async def test_reserved_keys_are_refused_and_internal_memory_is_untouched(self):
        await self.prepared()
        async with self.sessions.begin() as db:
            db.add(UserMemory(user_id=1, memory_key="agent_core_profile", memory_value="original profile",
                              status="active", review_status="confirmed", source_type="system"))
        hostile = [
            "agent_core_profile", "Agent Core Profile", "agent_memory_learning_checkpoint",
            "demo_mnemox_seeded", "misconception_abc123",
        ]
        result = await self.apply(1, "chat", checkpoint(
            memory_candidates=[goal(memory_key=key, memory_value=f"overwrite via {key}") for key in hostile],
        ))
        self.assertEqual((result["status"], result["memories_staged"]), ("applied", 0))
        self.assertEqual([d["reason"] for d in result["dropped"]], ["reserved_key"] * 5)
        profile = [m for m in await self.memories() if m.memory_key == "agent_core_profile"]
        self.assertEqual([(m.memory_value, m.status) for m in profile], [("original profile", "active")])
        self.assertFalse([m for m in await self.memories() if m.memory_value.startswith("overwrite via")])

    async def test_locked_and_rejected_memories_are_never_overwritten(self):
        await self.prepared()
        async with self.sessions.begin() as db:
            db.add_all([
                UserMemory(user_id=1, memory_key="goal_pass_cfa", memory_value="locked original", status="active",
                           review_status="confirmed", is_locked=1, source_type="manual"),
                UserMemory(user_id=1, memory_key="weak_yield_price", memory_value="rejected original",
                           status="ignored", review_status="ignored", source_type="chatgpt_checkpoint"),
            ])
        result = await self.apply(1, "chat", checkpoint(misconceptions=[]))
        self.assertEqual(result["memories_staged"], 0)
        self.assertEqual(
            sorted((d["item"], d["reason"]) for d in result["dropped"]),
            [("goal_pass_cfa", "already_decided_by_user"), ("weak_yield_price", "already_decided_by_user")],
        )
        self.assertEqual(
            sorted((m.memory_key, m.memory_value, m.status) for m in await self.memories()),
            [("goal_pass_cfa", "locked original", "active"), ("weak_yield_price", "rejected original", "ignored")],
        )

    async def test_a_dismissed_misconception_is_not_scheduled_again(self):
        await self.prepared()
        async with self.sessions.begin() as db:
            db.add(UserMemory(
                user_id=1, memory_key=misconception_memory_key("Yield and price rise together."),
                memory_value="Yield and price rise together.", category="misconception",
                status="ignored", review_status="ignored", source_type="chatgpt_checkpoint",
            ))
        result = await self.apply(1, "chat", checkpoint(memory_candidates=[]))
        self.assertEqual((result["status"], result["reviews_scheduled"]), ("applied", 0))
        self.assertEqual(await self.count(ReviewSchedule), 0)

    async def test_text_is_sanitized_and_every_list_is_capped(self):
        await self.prepared()
        nasty = "Zero​width ‮flip‬, null\x00byte,\ttab\nnewline " + "x" * 700
        candidates = [
            goal(memory_key="Weak Topic: Binary-Search!", memory_value="  spaced\n\nvalue  "),
            goal(memory_key="薄弱点递归", memory_value="Key without any ASCII letters"),
            goal(memory_key="weak_topic_binary_search", memory_value="same key after cleaning"),
        ] + [goal(memory_key=f"extra_{i}", memory_value=f"Extra fact {i}") for i in range(5)]
        result = await self.apply(1, "chat", checkpoint(
            summary=nasty,
            questions_asked=[f"Distinct question {i} about convexity" for i in range(9)] + ["distinct QUESTION 0 about convexity!"],
            confusions=["one", "two", "three", "four", "five"],
            misconceptions=[f"Misconception number {i}" for i in range(6)],
            review_prompts=["a", "b", "c", "d"],
            memory_candidates=candidates,
        ))
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["dropped"], [{"item": "weak_topic_binary_search", "reason": "duplicate_key"}])
        # 4 questions + 2 confusions + 3 misconceptions + 1 review prompt + 2 candidates beyond the 5 kept
        self.assertEqual(result["ignored_over_limit"], 4 + 2 + 3 + 1 + 2)

        mapping = await self.mapping()
        (summary,) = await self.rows(ConversationSummary, ConversationSummary.conversation_id == mapping.conversation_id)
        self.assertLessEqual(len(summary.summary), 500)
        for forbidden in ("​", "‮", "‬", "\x00", "\t", "\n"):
            self.assertNotIn(forbidden, summary.summary)
        self.assertTrue(summary.summary.startswith("Zerowidth flip, nullbyte, tab newline x"))
        self.assertEqual(len(json.loads(summary.questions_asked)), 5)
        self.assertEqual(len(json.loads(summary.confusions)), 3)
        self.assertEqual(len(json.loads(summary.misconceptions)), 3)
        self.assertEqual(len(json.loads(summary.review_prompts)), 3)

        keys = sorted(m.memory_key for m in await self.memories() if m.category != "misconception")
        fallback = "chatgpt_" + sha256(b"keywithoutanyasciiletters").hexdigest()[:12]
        self.assertEqual(keys, sorted(["weak_topic_binary_search", fallback, "extra_0", "extra_1", "extra_2"]))
        spaced = next(m for m in await self.memories() if m.memory_key == "weak_topic_binary_search")
        self.assertEqual(spaced.memory_value, "spaced value")
        self.assertEqual(result["memories_staged"], 5)
        self.assertEqual(result["reviews_scheduled"], 3)

    async def test_the_misconception_identity_is_stable_across_processes(self):
        # Pinned literal: the builtin hash() this replaced differs on every interpreter start.
        expected = "misconception_6be0248ef4250def"
        self.assertEqual(misconception_memory_key("Yield and price rise together."), expected)
        self.assertEqual(misconception_memory_key("  YIELD  and\nprice rise   together. "), expected)

        await self.prepared()
        await self.apply(1, "chat", checkpoint())
        keys = {m.memory_key for m in await self.memories()}
        self.assertIn(expected, keys)

    async def test_two_users_with_the_same_session_id_stay_apart(self):
        await self.use_mcp(1, 2)
        await self.sync(1, "openai/session", chat())
        await self.sync(2, "openai/session", chat())
        first = await self.apply(1, "openai/session", checkpoint())
        self.assertEqual(first["status"], "applied")

        self.assertEqual(await self.memories(2), [])
        self.assertEqual(await self.count(ExternalChatCheckpoint, ExternalChatCheckpoint.user_id == 2), 0)
        self.assertEqual(await self.count(LearningEvent, LearningEvent.user_id == 2), 0)
        self.assertEqual((await self.mapping(2, "openai/session")).checkpointed_turns, 0)
        self.assertEqual((await self.mapping(1, "openai/session")).checkpointed_turns, 6)

        second = await self.apply(2, "openai/session", checkpoint())
        self.assertEqual((second["status"], second["memories_staged"]), ("applied", 2))
        mine, theirs = await self.memories(1), await self.memories(2)
        self.assertEqual(len(mine), len(theirs))
        self.assertTrue({m.source_conversation_id for m in mine if m.source_conversation_id}.isdisjoint(
            {m.source_conversation_id for m in theirs if m.source_conversation_id}))

    async def test_nothing_is_stored_for_a_chat_without_synced_turns(self):
        await self.use_mcp(1)
        never = await self.apply(1, "never-synced", checkpoint())
        self.assertEqual(never["status"], "not_synced")

        await self.sync(1, "chat", chat())
        async with self.sessions.begin() as db:
            row = await db.scalar(select(ExternalChatSession).where(ExternalChatSession.external_session_id == "chat"))
            row.status = "deleted"
        deleted = await self.apply(1, "chat", checkpoint())
        self.assertEqual(deleted["status"], "not_synced")
        self.assertEqual(await self.memories(), [])
        self.assertEqual(await self.count(ExternalChatCheckpoint), 0)
        self.assertEqual(await self.count(LearningEvent), 0)

    async def test_an_empty_checkpoint_saves_nothing(self):
        await self.prepared()
        result = await self.apply(1, "chat", checkpoint(
            summary="​ \x00 ", questions_asked=[" "], misconceptions=[], memory_candidates=[],
        ))
        self.assertEqual(result["status"], "empty")
        self.assertEqual(await self.count(ExternalChatCheckpoint), 0)
        self.assertEqual((await self.mapping()).checkpointed_turns, 0)

    async def test_applying_a_checkpoint_calls_no_model_and_opens_no_connection(self):
        await self.prepared()
        with patch.object(AIProviderFactory, "create_provider", side_effect=AssertionError("model called")) as factory, \
                patch("socket.socket.connect", side_effect=AssertionError("network used")), \
                patch("socket.create_connection", side_effect=AssertionError("network used")):
            result = await self.apply(1, "chat", checkpoint())
        self.assertEqual(result["status"], "applied")
        factory.assert_not_called()

    async def test_a_chat_deleted_in_mnemox_is_not_resurrected_by_a_checkpoint(self):
        await self.prepared()
        mapping = await self.mapping()
        async with self.sessions.begin() as db:
            (await db.get(ExternalChatSession, mapping.id)).status = "deleted"
            await db.delete(await db.get(ChatConversation, mapping.conversation_id))
        result = await self.apply(1, "chat", checkpoint())
        self.assertEqual(result["status"], "not_synced")
        self.assertEqual([m for m in await self.memories() if m.source_type == "chatgpt_checkpoint"], [])


class SyncProgressTests(CheckpointCase):
    async def test_an_internal_user_only_sees_who_does_the_memory_work(self):
        result = await self.sync(1, "chat", chat(8))
        sync = result["conversation_sync"]
        self.assertEqual(sync["memory_source"], "internal")
        for absent in ("checkpoint_due", "unsummarized_turns", "checkpointed_turns"):
            self.assertNotIn(absent, sync)
        self.assertEqual(sync["instruction"], SYNCED)

    async def test_a_chatgpt_memory_user_is_asked_for_a_checkpoint_after_five_unsummarized_turns(self):
        await self.use_mcp(1)
        few = (await self.sync(1, "chat", chat(4)))["conversation_sync"]
        self.assertEqual((few["checkpoint_due"], few["unsummarized_turns"], few["instruction"]), (False, 4, SYNCED))

        due = (await self.sync(1, "chat", chat(5)))["conversation_sync"]
        self.assertEqual((due["checkpoint_due"], due["unsummarized_turns"]), (True, 5))
        self.assertEqual(due["instruction"], CHECKPOINT_DUE.format(unsummarized=5))
        self.assertEqual((await self.state(1, "chat"))["instruction"], CHECKPOINT_DUE.format(unsummarized=5))

    async def test_a_call_that_already_carries_the_checkpoint_is_not_asked_for_another(self):
        await self.use_mcp(1)
        sync = (await self.sync(1, "chat", chat(6), checkpoint_supplied=True))["conversation_sync"]
        self.assertTrue(sync["checkpoint_due"])
        self.assertEqual(sync["instruction"], SYNCED)

    async def test_an_unverified_gap_is_closed_before_the_checkpoint_is_requested(self):
        await self.use_mcp(1)
        await self.sync(1, "chat", chat(3))
        late = [(f"Unrelated later question number {i} about swaps", f"Swap answer {i} with enough words to differ") for i in range(1, 8)]
        sync = (await self.sync(1, "chat", late))["conversation_sync"]
        self.assertTrue(sync["checkpoint_due"])
        self.assertEqual(sync["instruction"], UNVERIFIED)

    async def test_a_rebuild_shrinks_the_checkpointed_prefix(self):
        await self.use_mcp(1)
        gapped = chat(3) + chat(9)[5:]
        await self.sync(1, "chat", gapped)
        self.assertEqual((await self.state(1, "chat"))["stored_turns"], 7)
        await self.apply(1, "chat", checkpoint())
        self.assertEqual((await self.mapping()).checkpointed_turns, 7)

        repaired = await self.sync(1, "chat", chat(9))
        self.assertTrue(repaired["rebuilt"])
        self.assertEqual(repaired["conversation_sync"]["stored_turns"], 9)
        self.assertEqual((await self.mapping()).checkpointed_turns, 3)
        self.assertEqual(repaired["conversation_sync"]["unsummarized_turns"], 6)

    async def summary_of(self, mapping):
        (row,) = await self.rows(ConversationSummary, ConversationSummary.conversation_id == mapping.conversation_id)
        return row.summary

    async def test_the_checkpoint_summary_survives_later_syncs(self):
        await self.use_mcp(1)
        await self.sync(1, "chat", chat(3))
        mapping = await self.mapping()
        rolling = await self.summary_of(mapping)
        self.assertTrue(rolling)
        self.assertNotEqual(rolling, "Bond duration basics and the CFA study plan.")
        await self.apply(1, "chat", checkpoint())
        self.assertEqual(await self.summary_of(mapping), "Bond duration basics and the CFA study plan.")
        await self.sync(1, "chat", chat(8))
        self.assertEqual(await self.summary_of(mapping), "Bond duration basics and the CFA study plan.")

    async def test_a_rebuild_that_invalidates_the_checkpoint_hands_the_summary_back_to_the_rolling_one(self):
        await self.use_mcp(1)
        await self.sync(1, "chat", chat(9)[5:])
        await self.apply(1, "chat", checkpoint())
        mapping = await self.mapping()
        self.assertEqual(mapping.checkpointed_turns, 4)

        repaired = await self.sync(1, "chat", chat(9))
        self.assertTrue(repaired["rebuilt"])
        self.assertEqual((await self.mapping()).checkpointed_turns, 0)
        self.assertEqual(repaired["conversation_sync"]["unsummarized_turns"], 9)
        self.assertNotEqual(await self.summary_of(mapping), "Bond duration basics and the CFA study plan.")

    async def test_the_internal_mode_keeps_the_rolling_heuristic_summary(self):
        await self.sync(1, "chat", chat(3))
        mapping = await self.mapping()
        await self.sync(1, "chat", chat(8))
        (row,) = await self.rows(ConversationSummary, ConversationSummary.conversation_id == mapping.conversation_id)
        self.assertIn("Follow-up question number 8", row.summary)


if __name__ == "__main__":
    unittest.main()
