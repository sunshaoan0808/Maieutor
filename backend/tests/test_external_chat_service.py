import asyncio
import random
import string
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
import app.models  # noqa: F401 - register all mapped tables
from app.mcp.schemas import CompleteTurn
from app.models.chat import ChatConversation, ChatMessage
from app.models.external_chat import ExternalChatSession, ExternalChatTurn
from app.models.user import User
from app.services import external_chat_service
from app.services.external_chat_service import (
    CATCH_UP,
    NOTHING_STORED,
    SESSION_DELETED,
    SYNCED,
    UNVERIFIED,
    UP_TO_DATE,
    SyncRejected,
    align_turns,
    clean_external_user_text,
    external_conversation_title,
    get_sync_state,
    sync_external_conversation,
    turn_fingerprint,
)
from app.services.external_chat_settings_service import set_memory_source
from app.utils.utc import utc_now_db


def _words(rng, count):
    return " ".join("".join(rng.choices(string.ascii_lowercase, k=rng.randint(4, 9))) for _ in range(count))


def ask(i):
    return f"Question {i}: " + _words(random.Random(f"q{i}"), 8)


def reply(i, words=80):
    return f"Answer {i}: " + _words(random.Random(f"a{i}"), words)


def exchange(i):
    return ask(i), reply(i)


def retyped(text):
    """What a model produces when it re-types a message: other case, cut short."""
    return text[: int(len(text) * 0.85)].lower()


def preview(text):
    flat = " ".join(text.split())
    return flat if len(flat) <= 100 else flat[:100] + "…"


class AlignTurnsTests(unittest.TestCase):
    def test_a_window_is_matched_against_the_stored_tail(self):
        stored = [exchange(i) for i in range(1, 5)]
        self.assertEqual(align_turns(stored, [exchange(i) for i in (3, 4, 5)]), [(2, 0), (3, 1)])

    def test_unrelated_turns_do_not_match(self):
        self.assertEqual(align_turns([exchange(1), exchange(2)], [exchange(8), exchange(9)]), [])

    def test_case_spacing_and_punctuation_do_not_matter(self):
        stored = [("What is compound interest, and why does it matter?", "Interest earned on interest.")]
        incoming = [("what is   compound interest and why does it matter", "interest earned on interest")]
        self.assertEqual(align_turns(stored, incoming), [(0, 0)])

    def test_a_long_user_message_matches_even_when_the_answer_was_paraphrased(self):
        self.assertEqual(align_turns([exchange(1)], [(ask(1), "A completely different summary.")]), [(0, 0)])

    def test_a_long_user_message_cut_short_still_matches_but_a_tiny_prefix_does_not(self):
        user = "Please explain how the snowball effect works when investing small amounts monthly"
        self.assertEqual(align_turns([(user, reply(1))], [(user[:40], reply(1))]), [(0, 0)])
        self.assertEqual(align_turns([(user, reply(1))], [(user[:15], reply(2))]), [])

    def test_a_short_user_message_needs_a_similar_answer(self):
        stored = [("继续", reply(1))]
        self.assertEqual(align_turns(stored, [("继续", retyped(reply(1)))]), [(0, 0)])
        self.assertEqual(align_turns(stored, [("继续", reply(2))]), [])
        self.assertEqual(align_turns([("好", "ok")], [("好", "ok")]), [(0, 0)])
        self.assertEqual(align_turns([("好", "ok")], [("好", "fine")]), [])

    def test_repeated_short_messages_align_to_the_right_occurrence(self):
        stored = [("继续", reply(1)), exchange(2), ("继续", reply(3)), exchange(4)]
        incoming = [("继续", reply(3)), exchange(4), exchange(5)]
        self.assertEqual(align_turns(stored, incoming), [(2, 0), (3, 1)])

    def test_identical_repeats_are_counted_per_occurrence(self):
        self.assertEqual(align_turns([("好", "same")], [("好", "same"), ("好", "same")]), [(0, 0)])
        self.assertEqual(align_turns([("好", "same")] * 2, [("好", "same")] * 2), [(0, 0), (1, 1)])

    def test_pairs_never_cross(self):
        stored = [exchange(i) for i in range(1, 7)]
        incoming = [exchange(i) for i in (5, 2, 6, 1)]
        pairs = align_turns(stored, incoming)
        self.assertEqual([a for a, _ in pairs], sorted(a for a, _ in pairs))
        self.assertEqual([b for _, b in pairs], sorted(b for _, b in pairs))

    def test_an_oversized_comparison_is_rejected_instead_of_stalling(self):
        stored = [exchange(i) for i in range(1, 351)]
        incoming = [exchange(i) for i in range(1001, 1351)]
        with self.assertRaises(SyncRejected):
            align_turns(stored, incoming)


class ExternalChatTextTests(unittest.TestCase):
    def test_app_chip_is_removed_and_book_title_is_concise(self):
        raw = "[$mnemox](app://asdk_app_123) 使用 Mnemox 查询我关于《富爸爸穷爸爸》的学习情况，然后我们继续聊这个话题。"
        self.assertEqual(
            clean_external_user_text(raw),
            "使用 Mnemox 查询我关于《富爸爸穷爸爸》的学习情况，然后我们继续聊这个话题。",
        )
        self.assertEqual(external_conversation_title(raw), "《富爸爸穷爸爸》学习讨论")

    def test_fingerprint_preserves_meaningful_text(self):
        self.assertNotEqual(turn_fingerprint("Hello", "World"), turn_fingerprint("hello", "World"))
        self.assertEqual(turn_fingerprint("A\r\nB", "C"), turn_fingerprint("A\nB", "C"))


class ServiceCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "mcp.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", future=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.sessions.begin() as db:
            db.add_all([
                User(id=1, username="mcp-u1", email="u1@example.com", hashed_password="x", is_active=True),
                User(id=2, username="mcp-u2", email="u2@example.com", hashed_password="x", is_active=True),
            ])

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def sync(self, user_id, session_id, pairs):
        turns = [CompleteTurn(user=user, assistant=assistant) for user, assistant in pairs]
        async with self.sessions() as db:
            async with db.begin():
                return await sync_external_conversation(
                    db, user_id=user_id, external_session_id=session_id, turns=turns,
                )

    async def state(self, user_id, session_id):
        async with self.sessions() as db:
            return await get_sync_state(db, user_id=user_id, external_session_id=session_id)

    async def snapshot(self, user_id=1, session_id=None):
        async with self.sessions() as db:
            query = select(ExternalChatSession).where(ExternalChatSession.user_id == user_id)
            if session_id is not None:
                query = query.where(ExternalChatSession.external_session_id == session_id)
            mapping = await db.scalar(query)
            if mapping is None:
                return None, [], []
            ledgers = (await db.scalars(
                select(ExternalChatTurn)
                .where(ExternalChatTurn.external_session_row_id == mapping.id)
                .order_by(ExternalChatTurn.sequence_no)
            )).all()
            messages = (await db.scalars(
                select(ChatMessage)
                .where(ChatMessage.conversation_id == mapping.conversation_id)
                .order_by(ChatMessage.id)
            )).all()
            return mapping, ledgers, messages

    async def title(self, conversation_id):
        async with self.sessions() as db:
            return (await db.get(ChatConversation, conversation_id)).title

    @staticmethod
    def flat(indexes):
        return [item for i in indexes for item in (("user", ask(i)), ("assistant", reply(i)))]

    async def assert_chat(self, session_id, indexes):
        _, ledgers, messages = await self.snapshot(session_id=session_id)
        self.assertEqual([row.sequence_no for row in ledgers], list(range(1, len(indexes) + 1)))
        self.assertTrue(all(row.sync_status == "confirmed" for row in ledgers))
        self.assertEqual([(m.role, m.content) for m in messages], self.flat(indexes))

    async def create_legacy_chat(self, session_id, turns):
        """Rows as the removed commit_turn tool left them; turns are (user, assistant, sync_status)."""
        async with self.sessions() as db:
            async with db.begin():
                conversation = ChatConversation(user_id=1, title="legacy")
                db.add(conversation)
                await db.flush()
                mapping = ExternalChatSession(
                    user_id=1, provider="chatgpt", external_session_id=session_id,
                    conversation_id=conversation.id, status="active",
                )
                db.add(mapping)
                await db.flush()
                for number, (user, assistant, status) in enumerate(turns, start=1):
                    turn_id = f"legacy-{number}"
                    db.add(ExternalChatTurn(
                        external_session_row_id=mapping.id, conversation_id=conversation.id, sequence_no=number,
                        internal_turn_id=turn_id, turn_fingerprint=f"legacy-{status}-{number}",
                        sync_status=status, updated_at=utc_now_db(),
                    ))
                    await db.flush()
                    for role, content in (("user", user), ("assistant", assistant)):
                        db.add(ChatMessage(
                            conversation_id=conversation.id, turn_id=turn_id, role=role,
                            content=content, status="completed",
                        ))
                        await db.flush()


class ExternalChatServiceTests(ServiceCase):
    async def test_first_sync_creates_the_conversation_in_native_order(self):
        result = await self.sync(1, "chat", [exchange(i) for i in (1, 2, 3)])
        self.assertEqual(
            {key: result[key] for key in ("status", "received_turns", "matched_turns", "appended_turns",
                                          "confirmed_turns", "rebuilt", "continuity")},
            {"status": "ok", "received_turns": 3, "matched_turns": 0, "appended_turns": 3,
             "confirmed_turns": 0, "rebuilt": False, "continuity": "verified"},
        )
        await self.assert_chat("chat", [1, 2, 3])
        mapping, ledgers, _ = await self.snapshot(session_id="chat")
        self.assertEqual(ledgers[0].turn_fingerprint, turn_fingerprint(*exchange(1)))
        self.assertEqual(result["conversation_id"], mapping.conversation_id)
        self.assertEqual(await self.title(mapping.conversation_id), external_conversation_title(ask(1)))
        self.assertEqual(result["conversation_sync"], {
            "stored_turns": 3,
            "anchor": {"user": preview(ask(3)), "assistant": preview(reply(3))},
            "instruction": SYNCED,
            "memory_source": "internal",
        })

    async def test_repeating_a_window_changes_nothing(self):
        window = [exchange(i) for i in (1, 2, 3)]
        await self.sync(1, "chat", window)
        _, before, _ = await self.snapshot(session_id="chat")
        again = await self.sync(1, "chat", window)
        self.assertEqual((again["matched_turns"], again["appended_turns"], again["rebuilt"]), (3, 0, False))
        self.assertEqual(again["conversation_sync"]["instruction"], UP_TO_DATE)
        _, after, _ = await self.snapshot(session_id="chat")
        self.assertEqual([row.id for row in before], [row.id for row in after])
        await self.assert_chat("chat", [1, 2, 3])

    async def test_a_partial_first_send_is_completed_by_a_count_check_and_resends_stop_when_nothing_is_new(self):
        first = await self.sync(1, "chat", [exchange(i) for i in (5, 6, 7)])
        self.assertEqual((first["continuity"], first["conversation_sync"]["stored_turns"]), ("verified", 3))
        self.assertEqual(first["conversation_sync"]["instruction"], SYNCED)
        self.assertIn("`stored_turns`", SYNCED)

        second = await self.sync(1, "chat", [exchange(i) for i in range(1, 8)])
        self.assertEqual((second["matched_turns"], second["appended_turns"], second["rebuilt"]), (3, 4, True))
        self.assertEqual((second["conversation_sync"]["stored_turns"], second["conversation_sync"]["instruction"]),
                         (7, SYNCED))
        await self.assert_chat("chat", [1, 2, 3, 4, 5, 6, 7])

        third = await self.sync(1, "chat", [exchange(i) for i in range(1, 8)])
        self.assertEqual((third["appended_turns"], third["conversation_sync"]["instruction"]), (0, UP_TO_DATE))
        await self.assert_chat("chat", [1, 2, 3, 4, 5, 6, 7])

    async def test_a_window_starting_at_the_anchor_appends_without_a_rebuild(self):
        await self.sync(1, "chat", [exchange(i) for i in (1, 2, 3)])
        _, before, _ = await self.snapshot(session_id="chat")
        result = await self.sync(1, "chat", [exchange(i) for i in (3, 4, 5)])
        self.assertEqual((result["matched_turns"], result["appended_turns"], result["rebuilt"]), (1, 2, False))
        self.assertEqual(result["continuity"], "verified")
        _, after, _ = await self.snapshot(session_id="chat")
        self.assertEqual([row.id for row in before], [row.id for row in after[:3]])
        await self.assert_chat("chat", [1, 2, 3, 4, 5])

    async def test_new_turns_without_overlap_are_stored_but_flagged(self):
        await self.sync(1, "chat", [exchange(i) for i in (1, 2, 3)])
        result = await self.sync(1, "chat", [exchange(4), exchange(5)])
        self.assertEqual((result["matched_turns"], result["appended_turns"], result["rebuilt"]), (0, 2, False))
        self.assertEqual(result["continuity"], "unverified")
        sync = result["conversation_sync"]
        self.assertEqual(sync["stored_turns"], 5)
        self.assertEqual(sync["instruction"], UNVERIFIED)
        self.assertEqual(sync["previous_anchor"], {"user": preview(ask(3)), "assistant": preview(reply(3))})
        await self.assert_chat("chat", [1, 2, 3, 4, 5])

    async def test_a_later_overlap_fills_the_gap_in_place_and_keeps_stored_rows(self):
        await self.sync(1, "chat", [exchange(i) for i in (1, 2, 3)])
        await self.sync(1, "chat", [exchange(6), exchange(7)])
        _, _, before = await self.snapshot(session_id="chat")
        sixth_created = next(m.created_at for m in before if m.content == ask(6))

        result = await self.sync(1, "chat", [exchange(i) for i in range(1, 8)])
        self.assertEqual((result["matched_turns"], result["appended_turns"], result["rebuilt"]), (5, 2, True))
        self.assertEqual(result["continuity"], "verified")
        await self.assert_chat("chat", [1, 2, 3, 4, 5, 6, 7])
        _, ledgers, after = await self.snapshot(session_id="chat")
        self.assertEqual(next(m.created_at for m in after if m.content == ask(6)), sixth_created)
        self.assertEqual(len({row.internal_turn_id for row in ledgers}), 7)

    async def test_a_missing_prefix_is_repaired_and_the_title_follows_the_first_turn(self):
        await self.sync(1, "partial", [exchange(i) for i in (5, 6, 7)])
        mapping, _, _ = await self.snapshot(session_id="partial")
        self.assertEqual(await self.title(mapping.conversation_id), external_conversation_title(ask(5)))

        result = await self.sync(1, "partial", [exchange(i) for i in range(1, 8)])
        self.assertEqual((result["matched_turns"], result["appended_turns"], result["rebuilt"]), (3, 4, True))
        await self.assert_chat("partial", [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(await self.title(mapping.conversation_id), external_conversation_title(ask(1)))

    async def test_a_title_the_user_changed_is_kept(self):
        await self.sync(1, "partial", [exchange(i) for i in (5, 6, 7)])
        mapping, _, _ = await self.snapshot(session_id="partial")
        async with self.sessions() as db:
            async with db.begin():
                (await db.get(ChatConversation, mapping.conversation_id)).title = "My notes"
        await self.sync(1, "partial", [exchange(i) for i in range(1, 8)])
        self.assertEqual(await self.title(mapping.conversation_id), "My notes")

    async def test_long_chats_have_no_turn_cap(self):
        result = await self.sync(1, "long", [exchange(i) for i in range(1, 61)])
        self.assertEqual(result["appended_turns"], 60)
        await self.assert_chat("long", list(range(1, 61)))

    async def test_stored_text_is_never_overwritten_by_a_retyped_copy(self):
        await self.sync(1, "chat", [exchange(i) for i in (1, 2, 3)])
        resent = [(ask(2).upper(), "A shorter paraphrase of the second answer."), (ask(3), retyped(reply(3))), exchange(4)]
        result = await self.sync(1, "chat", resent)
        self.assertEqual((result["matched_turns"], result["appended_turns"], result["rebuilt"]), (2, 1, False))
        await self.assert_chat("chat", [1, 2, 3, 4])

    async def test_short_repeated_messages_are_not_mixed_up(self):
        first = [("继续", reply(1)), exchange(2), ("继续", reply(3))]
        await self.sync(1, "chat", first)
        result = await self.sync(1, "chat", [("继续", reply(3)), exchange(4)])
        self.assertEqual((result["matched_turns"], result["appended_turns"], result["rebuilt"]), (1, 1, False))
        _, _, messages = await self.snapshot(session_id="chat")
        self.assertEqual(
            [m.content for m in messages if m.role == "user"], ["继续", ask(2), "继续", ask(4)],
        )

    async def test_identical_repeated_turns_are_counted_per_occurrence(self):
        await self.sync(1, "repeat", [("好", "same")])
        grown = await self.sync(1, "repeat", [("好", "same"), ("好", "same")])
        self.assertEqual((grown["matched_turns"], grown["appended_turns"], grown["rebuilt"]), (1, 1, False))
        again = await self.sync(1, "repeat", [("好", "same"), ("好", "same")])
        self.assertEqual((again["matched_turns"], again["appended_turns"]), (2, 0))
        _, ledgers, _ = await self.snapshot(session_id="repeat")
        self.assertEqual(len(ledgers), 2)

    async def test_a_legacy_provisional_turn_is_confirmed_by_the_matching_text(self):
        await self.create_legacy_chat("legacy", [("U1", "proposed answer", "provisional")])
        result = await self.sync(1, "legacy", [("U1", "the answer actually shown in the chat"), exchange(2)])
        self.assertEqual(
            (result["matched_turns"], result["confirmed_turns"], result["appended_turns"], result["rebuilt"]),
            (1, 1, 1, False),
        )
        _, ledgers, messages = await self.snapshot(session_id="legacy")
        self.assertEqual([row.sync_status for row in ledgers], ["confirmed", "confirmed"])
        self.assertEqual(ledgers[0].turn_fingerprint, turn_fingerprint("U1", "the answer actually shown in the chat"))
        self.assertEqual(
            [(m.role, m.content) for m in messages],
            [("user", "U1"), ("assistant", "the answer actually shown in the chat"),
             ("user", ask(2)), ("assistant", reply(2))],
        )

    async def test_an_unconfirmed_legacy_turn_keeps_its_text_and_status_through_a_rebuild(self):
        await self.create_legacy_chat("legacy", [(*exchange(1), "confirmed"), ("U2", "proposed answer", "provisional")])
        result = await self.sync(1, "legacy", [exchange(0), exchange(1)])
        self.assertEqual((result["matched_turns"], result["appended_turns"], result["rebuilt"]), (1, 1, True))
        _, ledgers, messages = await self.snapshot(session_id="legacy")
        self.assertEqual([row.sequence_no for row in ledgers], [1, 2, 3])
        self.assertEqual([row.sync_status for row in ledgers], ["confirmed", "confirmed", "provisional"])
        self.assertEqual(
            [(m.role, m.content) for m in messages],
            [("user", ask(0)), ("assistant", reply(0)), ("user", ask(1)), ("assistant", reply(1)),
             ("user", "U2"), ("assistant", "proposed answer")],
        )

    async def test_app_chip_is_stripped_from_the_stored_message_and_the_title(self):
        chip = "[$mnemox](app://asdk_app_xyz) 使用 Mnemox 查询我关于《富爸爸穷爸爸》的学习情况。"
        await self.sync(1, "chip", [(chip, "answer")])
        mapping, ledgers, messages = await self.snapshot(session_id="chip")
        self.assertEqual(messages[0].content, "使用 Mnemox 查询我关于《富爸爸穷爸爸》的学习情况。")
        self.assertEqual(await self.title(mapping.conversation_id), "《富爸爸穷爸爸》学习讨论")
        again = await self.sync(1, "chip", [(chip, "answer")])
        self.assertEqual((again["matched_turns"], again["appended_turns"]), (1, 0))

    async def test_a_message_that_is_only_an_app_chip_is_kept(self):
        chip = "[$mnemox](app://asdk_app_xyz)"
        result = await self.sync(1, "chip-only", [(chip, "answer")])
        self.assertEqual(result["appended_turns"], 1)
        _, _, messages = await self.snapshot(session_id="chip-only")
        self.assertEqual(messages[0].content, chip)

    async def test_native_messages_in_the_same_conversation_survive_a_rebuild(self):
        await self.sync(1, "chat", [exchange(i) for i in (5, 6)])
        mapping, _, _ = await self.snapshot(session_id="chat")
        async with self.sessions() as db:
            async with db.begin():
                for role, content in (("user", "typed in Mnemox"), ("assistant", "answered in Mnemox")):
                    db.add(ChatMessage(
                        conversation_id=mapping.conversation_id, turn_id="native", role=role,
                        content=content, status="completed",
                    ))
                    await db.flush()
        result = await self.sync(1, "chat", [exchange(i) for i in (4, 5, 6)])
        self.assertTrue(result["rebuilt"])
        _, ledgers, messages = await self.snapshot(session_id="chat")
        self.assertEqual(len(ledgers), 3)
        self.assertIn("typed in Mnemox", [m.content for m in messages])
        self.assertIn("answered in Mnemox", [m.content for m in messages])

    async def test_the_same_external_session_is_scoped_per_user(self):
        one = await self.sync(1, "same-id", [exchange(1)])
        two = await self.sync(2, "same-id", [exchange(2)])
        self.assertNotEqual(one["conversation_id"], two["conversation_id"])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(ExternalChatSession)), 2)
        self.assertEqual((await self.state(1, "same-id"))["anchor"]["user"], preview(ask(1)))
        self.assertEqual((await self.state(2, "same-id"))["anchor"]["user"], preview(ask(2)))

    async def test_a_deleted_chat_is_not_resurrected(self):
        first = await self.sync(1, "deleted-id", [exchange(1)])
        async with self.sessions() as db:
            async with db.begin():
                mapping = await db.scalar(select(ExternalChatSession).where(
                    ExternalChatSession.user_id == 1, ExternalChatSession.external_session_id == "deleted-id",
                ))
                mapping.status = "deleted"
                mapping.conversation_id = None
        result = await self.sync(1, "deleted-id", [exchange(1), exchange(2)])
        self.assertEqual((result["status"], result["appended_turns"]), ("session_deleted", 0))
        self.assertEqual(result["conversation_sync"]["instruction"], SESSION_DELETED)
        state = await self.state(1, "deleted-id")
        self.assertEqual((state["status"], state["stored_turns"], state["anchor"]), ("deleted", 0, None))
        async with self.sessions() as db:
            other = await db.scalar(select(ChatConversation).where(ChatConversation.id != first["conversation_id"]))
            self.assertIsNone(other)

    async def test_a_status_deleted_mapping_with_a_live_conversation_is_also_closed(self):
        await self.sync(1, "marked", [exchange(1)])
        async with self.sessions() as db:
            async with db.begin():
                mapping = await db.scalar(select(ExternalChatSession).where(
                    ExternalChatSession.external_session_id == "marked",
                ))
                mapping.status = "deleted"
        result = await self.sync(1, "marked", [exchange(1), exchange(2)])
        self.assertEqual(result["status"], "session_deleted")
        _, ledgers, _ = await self.snapshot(session_id="marked")
        self.assertEqual(len(ledgers), 1)

    async def test_sync_state_tells_the_model_where_to_continue(self):
        self.assertIsNone(await self.state(1, None))
        self.assertEqual(
            await self.state(1, "unseen"),
            {"stored_turns": 0, "anchor": None, "instruction": NOTHING_STORED, "memory_source": "internal"},
        )
        async with self.sessions.begin() as db:
            await set_memory_source(db, 2, "mcp")
        self.assertEqual(await self.state(2, "unseen"), {
            "stored_turns": 0, "anchor": None, "instruction": NOTHING_STORED, "memory_source": "mcp",
            "checkpointed_turns": 0, "unsummarized_turns": 0, "checkpoint_due": False,
        })
        await self.sync(1, "chat", [exchange(1), ("short question", "x" * 300)])
        state = await self.state(1, "chat")
        self.assertEqual(state, {
            "stored_turns": 2,
            "anchor": {"user": "short question", "assistant": "x" * 100 + "…"},
            "instruction": CATCH_UP,
            "memory_source": "internal",
        })

    async def test_empty_snapshots_are_rejected(self):
        with self.assertRaises(ValueError):
            await self.sync(1, "chat", [])

    async def test_an_oversized_comparison_leaves_the_chat_untouched(self):
        await self.sync(1, "big", [exchange(i) for i in range(1, 6)])
        with patch.object(external_chat_service, "_MAX_ALIGN_CELLS", 4):
            with self.assertRaises(SyncRejected):
                await self.sync(1, "big", [exchange(i) for i in (11, 12, 13)])
        await self.assert_chat("big", [1, 2, 3, 4, 5])

    async def test_parallel_syncs_of_one_chat_store_it_once(self):
        window = [exchange(1), exchange(2)]
        results = await asyncio.gather(*(self.sync(1, "race", window) for _ in range(3)))
        self.assertEqual(sorted(r["appended_turns"] for r in results), [0, 0, 2])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(ExternalChatSession)), 1)
        await self.assert_chat("race", [1, 2])


class ContactPatternReplayTests(ServiceCase):
    """ChatGPT only calls Mnemox on @mentioned messages: here at messages 1, 4 and 7 of a 10-message chat."""

    CHAT = [exchange(1), ("继续", reply(2)), ("继续", reply(3)), exchange(4), exchange(5), exchange(6),
            exchange(7), exchange(8), exchange(9)]

    def flat_chat(self, count):
        return [item for user, assistant in self.CHAT[:count] for item in (("user", user), ("assistant", assistant))]

    async def assert_stored(self, session_id, count):
        _, ledgers, messages = await self.snapshot(session_id=session_id)
        self.assertEqual([row.sequence_no for row in ledgers], list(range(1, count + 1)))
        self.assertEqual([(m.role, m.content) for m in messages], self.flat_chat(count))

    async def first_three_synced_at_the_second_contact(self, session_id):
        self.assertEqual((await self.state(1, session_id))["instruction"], NOTHING_STORED)
        await self.sync(1, session_id, self.CHAT[:3])
        state = await self.state(1, session_id)
        self.assertEqual((state["stored_turns"], state["instruction"]), (3, CATCH_UP))
        self.assertEqual(state["anchor"]["user"], "继续")

    async def test_every_way_the_model_may_resend_the_missing_turns_ends_in_the_same_chat(self):
        variants = {
            "from the anchor": (self.CHAT[2:6], "verified"),
            "only the new turns": (self.CHAT[3:6], "unverified"),
            "the whole history": (self.CHAT[:6], "verified"),
            "anchor retyped": ([("继续", retyped(reply(3))), *self.CHAT[3:6]], "verified"),
            "a stale earlier anchor": (self.CHAT[1:6], "verified"),
        }
        for name, (payload, continuity) in variants.items():
            with self.subTest(name):
                session_id = f"replay-{name}"
                await self.first_three_synced_at_the_second_contact(session_id)
                result = await self.sync(1, session_id, payload)
                self.assertEqual(result["continuity"], continuity)
                self.assertEqual(result["conversation_sync"]["stored_turns"], 6)
                self.assertFalse(result["rebuilt"])
                await self.assert_stored(session_id, 6)

    async def test_session_end_sync_picks_up_the_turns_after_the_last_contact(self):
        session_id = "replay-end"
        await self.first_three_synced_at_the_second_contact(session_id)
        await self.sync(1, session_id, self.CHAT[2:6])
        state = await self.state(1, session_id)
        self.assertEqual((state["stored_turns"], state["anchor"]["user"]), (6, preview(ask(6))))
        result = await self.sync(1, session_id, self.CHAT[5:9])
        self.assertEqual((result["matched_turns"], result["appended_turns"]), (1, 3))
        await self.assert_stored(session_id, 9)


if __name__ == "__main__":
    unittest.main()
