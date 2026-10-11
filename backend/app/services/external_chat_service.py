"""External ChatGPT chats merged into native Maieutor chat rows by tolerant catch-up sync."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.mcp.schemas import CompleteTurn
from app.models.chat import ChatConversation, ChatMessage
from app.models.external_chat import ExternalChatSession, ExternalChatTurn
from app.services.external_chat_settings_service import get_memory_source
from app.services.memory_service import upsert_conversation_summary
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_now_db

_APP_LINK_RE = re.compile(r"(?:^|\s)\[\$[^\]]+\]\(app://[^)]+\)\s*", re.IGNORECASE)
_BOOK_TITLE_RE = re.compile(r"《([^》]{1,60})》")
_NON_WORD_RE = re.compile(r"[\W_]+")

# Folded user text this long identifies a turn by itself; shorter text ("继续") repeats.
_DISTINCTIVE_USER_CHARS = 20
# A retyped user message may be cut short, but only long messages are trusted to be a prefix.
_TRUNCATED_USER_MIN_CHARS = 24
_GRAM_CHARS = 4
_SIMILARITY_CHARS = 1500
_MIN_GRAMS = 5
_SIMILARITY_THRESHOLD = 0.6
_ANCHOR_PREVIEW_CHARS = 100
_DELETE_CHUNK = 500
# Realistic merges cost ~0.25 us per cell; repeated short messages cost ~35 us, so bound the table.
_MAX_ALIGN_CELLS = 100_000

NOTHING_STORED = (
    "Maieutor has no turns of this chat yet. If this chat already has complete user/assistant exchanges "
    "(not counting the message you are answering now), call sync_conversation once with all of them, "
    "oldest first, copied verbatim."
)
CATCH_UP = (
    "Maieutor has this chat up to `anchor`. If the chat has complete exchanges after the anchor (not counting "
    "the message you are answering now), call sync_conversation with them, oldest first, copied verbatim, "
    "starting from the anchor exchange. If there are none, do nothing."
)
SYNCED = (
    "Saved up to `anchor`. If this chat has more complete exchanges than `stored_turns` (not counting the message "
    "you are answering now), call sync_conversation once more with all of them, oldest first, copied verbatim. "
    "Otherwise you are done: do not call it again in this reply."
)
UP_TO_DATE = "Everything you sent was already saved. Do not call sync_conversation again in this reply."
UNVERIFIED = (
    "Saved, but the turns you sent did not overlap what Maieutor already had (see `previous_anchor`), so exchanges "
    "between them may be missing. If the chat has such exchanges, call sync_conversation once more with them "
    "plus the turns you just sent; otherwise do nothing more."
)
SESSION_DELETED = "The user deleted this chat in Maieutor. Do not sync it again."
# Matches the native reflection gate (10 messages = 5 turns).
CHECKPOINT_DUE_TURNS = 5
CHECKPOINT_DUE = (
    "{unsummarized} turns of this chat are not summarised yet and the user keeps memory on the ChatGPT side. "
    "Call sync_conversation once more in this reply: `turns` = the complete exchanges after `anchor` (if there are "
    "none, just the last complete exchange), oldest first, verbatim; and a `checkpoint` that records only what the "
    "user actually said or was corrected on in this chat, with verbatim `evidence` quotes. Do not call it again after that."
)


class SyncRejected(ValueError):
    """The request cannot be merged as sent; the message is safe to show the model."""


def clean_external_user_text(value: str) -> str:
    """Remove ChatGPT app-chip markdown from semantic user text."""
    cleaned = _APP_LINK_RE.sub(" ", value.replace("\r\n", "\n"))
    return re.sub(r"[ \t]+", " ", cleaned).strip()


def external_conversation_title(value: str) -> str:
    cleaned = clean_external_user_text(value)
    book = _BOOK_TITLE_RE.search(cleaned)
    if book and any(word in cleaned for word in ("学习", "查询", "掌握", "聊")):
        return f"《{book.group(1)}》学习讨论"[:50]
    compact = re.sub(r"\s+", " ", cleaned).strip(" ，。！？、:：")
    return (compact or "外部学习对话")[:50]


def turn_fingerprint(user: str, assistant: str) -> str:
    pair = [user.replace("\r\n", "\n"), assistant.replace("\r\n", "\n")]
    return hashlib.sha256(json.dumps([1, *pair], ensure_ascii=False).encode()).hexdigest()


def _canonical(turn: CompleteTurn) -> tuple[str, str]:
    return clean_external_user_text(turn.user) or turn.user.strip(), turn.assistant


def _fold(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold()
    return _NON_WORD_RE.sub("", text) or "".join(text.split())


fold_text = _fold


@dataclass
class _Folded:
    user: str
    assistant: str
    provisional: bool = False

    @cached_property
    def grams(self) -> frozenset[str]:
        text = self.assistant[:_SIMILARITY_CHARS]
        return frozenset(text[i:i + _GRAM_CHARS] for i in range(len(text) - _GRAM_CHARS + 1))


def _folded(user: str, assistant: str, *, provisional: bool = False) -> _Folded:
    return _Folded(_fold(clean_external_user_text(user)), _fold(assistant), provisional)


def _user_related(a: str, b: str) -> bool:
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= _TRUNCATED_USER_MIN_CHARS and long.startswith(short)


def _assistant_similar(a: _Folded, b: _Folded) -> bool:
    if a.assistant == b.assistant:
        return True
    small, large = sorted((a.grams, b.grams), key=len)
    if len(small) < _MIN_GRAMS:
        return False
    return len(small & large) / len(small) >= _SIMILARITY_THRESHOLD


def _same_turn(stored: _Folded, incoming: _Folded) -> bool:
    if not _user_related(stored.user, incoming.user):
        return False
    if stored.provisional or max(len(stored.user), len(incoming.user)) >= _DISTINCTIVE_USER_CHARS:
        return True
    return _assistant_similar(stored, incoming)


def _lcs_pairs(stored: list[_Folded], incoming: list[_Folded]) -> list[tuple[int, int]]:
    n, m = len(stored), len(incoming)
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for a in range(n - 1, -1, -1):
        for b in range(m - 1, -1, -1):
            if _same_turn(stored[a], incoming[b]):
                best[a][b] = best[a + 1][b + 1] + 1
            else:
                best[a][b] = max(best[a + 1][b], best[a][b + 1])
    pairs: list[tuple[int, int]] = []
    a = b = 0
    while a < n and b < m:
        if _same_turn(stored[a], incoming[b]):
            pairs.append((a, b))
            a, b = a + 1, b + 1
        elif best[a + 1][b] >= best[a][b + 1]:
            a += 1
        else:
            b += 1
    return pairs


def _align(stored: list[_Folded], incoming: list[_Folded]) -> list[tuple[int, int]]:
    head = 0
    while head < min(len(stored), len(incoming)) and _same_turn(stored[head], incoming[head]):
        head += 1
    pairs = [(k, k) for k in range(head)]
    if head < len(stored) and head < len(incoming):
        if (len(stored) - head) * (len(incoming) - head) > _MAX_ALIGN_CELLS:
            raise SyncRejected(
                "Too many turns to compare in one call. Send only the newest turns, starting at the `anchor` exchange."
            )
        pairs += [(a + head, b + head) for a, b in _lcs_pairs(stored[head:], incoming[head:])]
    return pairs


def align_turns(
    stored: Sequence[tuple[str, str]], incoming: Sequence[tuple[str, str]],
) -> list[tuple[int, int]]:
    """Ordered (stored_index, incoming_index) pairs that are the same user/assistant exchange."""
    return _align([_folded(*turn) for turn in stored], [_folded(*turn) for turn in incoming])


def _merge_plan(stored_count: int, incoming_count: int, pairs: list[tuple[int, int]]) -> list[tuple[str, int]]:
    """Stored order is kept; unmatched incoming turns slot in after the stored gap they share."""
    plan: list[tuple[str, int]] = []
    s = i = 0
    for stored_index, incoming_index in [*pairs, (stored_count, incoming_count)]:
        plan += [("stored", k) for k in range(s, stored_index)]
        plan += [("new", k) for k in range(i, incoming_index)]
        if stored_index < stored_count:
            plan.append(("stored", stored_index))
        s, i = stored_index + 1, incoming_index + 1
    return plan


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _ANCHOR_PREVIEW_CHARS else flat[:_ANCHOR_PREVIEW_CHARS] + "…"


def _anchor(turn: tuple[str, str] | None) -> dict | None:
    return None if turn is None else {"user": _preview(turn[0]), "assistant": _preview(turn[1])}


def memory_progress(memory_source: str, stored_turns: int, checkpointed_turns: int) -> dict:
    """Who distils memory for this chat, and (ChatGPT mode only) whether a checkpoint is wanted now."""
    progress: dict = {"memory_source": memory_source}
    if memory_source == "mcp":
        unsummarized = max(stored_turns - checkpointed_turns, 0)
        progress.update(
            checkpointed_turns=checkpointed_turns,
            unsummarized_turns=unsummarized,
            checkpoint_due=unsummarized >= CHECKPOINT_DUE_TURNS,
        )
    return progress


def _sync_state(
    stored_turns: int, last_turn: tuple[str, str] | None, *,
    instruction: str | None = None, previous_turn: tuple[str, str] | None = None,
    memory: dict | None = None, offer_checkpoint: bool = True,
) -> dict:
    state = {
        "stored_turns": stored_turns,
        "anchor": _anchor(last_turn),
        "instruction": instruction or (CATCH_UP if stored_turns and last_turn else NOTHING_STORED),
    }
    if previous_turn is not None:
        state["previous_anchor"] = _anchor(previous_turn)
    if memory:
        state.update(memory)
        # An unverified gap still has to be closed first; every other state yields to the checkpoint ask.
        if offer_checkpoint and memory.get("checkpoint_due") and previous_turn is None:
            state["instruction"] = CHECKPOINT_DUE.format(unsummarized=memory["unsummarized_turns"])
    return state


def _deleted_state() -> dict:
    return {"stored_turns": 0, "anchor": None, "status": "deleted", "instruction": SESSION_DELETED}


@dataclass
class _StoredTurn:
    ledger: ExternalChatTurn
    user_message: ChatMessage
    assistant_message: ChatMessage


async def _get_mapping_and_conversation(
    db: AsyncSession, *, user_id: int, external_session_id: str, title_seed: str,
) -> tuple[ExternalChatSession, ChatConversation] | None:
    """None when the user deleted the Maieutor conversation for this chat."""
    await lock_user_mutation(db, user_id)
    mapping = await db.scalar(
        select(ExternalChatSession).where(
            ExternalChatSession.user_id == user_id,
            ExternalChatSession.provider == "chatgpt",
            ExternalChatSession.external_session_id == external_session_id,
        ).with_for_update()
    )
    if mapping and (mapping.status != "active" or mapping.conversation_id is None):
        return None
    if mapping:
        conversation = await db.scalar(
            select(ChatConversation).where(
                ChatConversation.id == mapping.conversation_id,
                ChatConversation.user_id == user_id,
            )
        )
        if conversation is None:
            raise ValueError("External conversation is unavailable")
        return mapping, conversation

    conversation = ChatConversation(user_id=user_id, title=external_conversation_title(title_seed))
    db.add(conversation)
    await db.flush()
    mapping = ExternalChatSession(
        user_id=user_id,
        provider="chatgpt",
        external_session_id=external_session_id,
        conversation_id=conversation.id,
        status="active",
    )
    db.add(mapping)
    await db.flush()
    return mapping, conversation


async def find_active_session(
    db: AsyncSession, *, user_id: int, external_session_id: str,
) -> tuple[ExternalChatSession, ChatConversation] | None:
    """The already-synced chat of this ChatGPT session, row-locked; None if never synced or deleted."""
    await lock_user_mutation(db, user_id)
    mapping = await db.scalar(
        select(ExternalChatSession).where(
            ExternalChatSession.user_id == user_id,
            ExternalChatSession.provider == "chatgpt",
            ExternalChatSession.external_session_id == external_session_id,
        ).with_for_update()
    )
    if mapping is None or mapping.status != "active" or mapping.conversation_id is None:
        return None
    conversation = await db.scalar(
        select(ChatConversation).where(
            ChatConversation.id == mapping.conversation_id, ChatConversation.user_id == user_id,
        )
    )
    return None if conversation is None else (mapping, conversation)


async def _load_stored_turns(
    db: AsyncSession, mapping: ExternalChatSession, conversation: ChatConversation,
) -> list[_StoredTurn]:
    ledgers = (
        await db.scalars(
            select(ExternalChatTurn)
            .where(ExternalChatTurn.external_session_row_id == mapping.id)
            .order_by(ExternalChatTurn.sequence_no)
        )
    ).all()
    if not ledgers:
        return []
    messages = (
        await db.scalars(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conversation.id)
            .order_by(ChatMessage.id)
        )
    ).all()
    by_turn: dict[str, dict[str, ChatMessage]] = {}
    for message in messages:
        if message.turn_id:
            by_turn.setdefault(message.turn_id, {})[message.role] = message
    result: list[_StoredTurn] = []
    for ledger in ledgers:
        pair = by_turn.get(ledger.internal_turn_id, {})
        if "user" not in pair or "assistant" not in pair:
            raise ValueError("External turn ledger is missing native chat messages")
        result.append(_StoredTurn(ledger=ledger, user_message=pair["user"], assistant_message=pair["assistant"]))
    return result


async def _append_turn(
    db: AsyncSession, *, mapping: ExternalChatSession, conversation: ChatConversation,
    sequence_no: int, user: str, assistant: str, sync_status: str = "confirmed", created_at=None,
) -> None:
    turn_id = str(uuid4())
    db.add(
        ExternalChatTurn(
            external_session_row_id=mapping.id,
            conversation_id=conversation.id,
            sequence_no=sequence_no,
            internal_turn_id=turn_id,
            turn_fingerprint=turn_fingerprint(user, assistant),
            sync_status=sync_status,
            updated_at=utc_now_db(),
        )
    )
    await db.flush()
    for role, content in (("user", user), ("assistant", assistant)):
        db.add(
            ChatMessage(
                conversation_id=conversation.id, turn_id=turn_id, role=role,
                content=content, status="completed", created_at=created_at,
            )
        )
        # Native order is ChatMessage.id, so insert one row at a time.
        await db.flush()


def _confirm_provisional(stored: _StoredTurn, user: str, assistant: str) -> None:
    """Legacy provisional rows hold a proposed answer; the first matching sync replaces it."""
    stored.user_message.content = user
    stored.assistant_message.content = assistant
    stored.ledger.turn_fingerprint = turn_fingerprint(user, assistant)
    stored.ledger.sync_status = "confirmed"
    stored.ledger.updated_at = utc_now_db()


async def _delete_turns(db: AsyncSession, doomed: list[_StoredTurn]) -> None:
    for start in range(0, len(doomed), _DELETE_CHUNK):
        chunk = doomed[start:start + _DELETE_CHUNK]
        message_ids = [m.id for turn in chunk for m in (turn.user_message, turn.assistant_message)]
        await db.execute(delete(ChatMessage).where(ChatMessage.id.in_(message_ids)))
        await db.execute(delete(ExternalChatTurn).where(ExternalChatTurn.id.in_([t.ledger.id for t in chunk])))
    await db.flush()


async def _refresh_conversation_metadata(
    db: AsyncSession, conversation: ChatConversation, mapping: ExternalChatSession, *,
    title: str | None = None, keep_summary: bool = False,
) -> None:
    if title:
        conversation.title = external_conversation_title(title)
    conversation.updated_at = utc_now_db()
    mapping.last_synced_at = utc_now_db()
    if not keep_summary:
        await upsert_conversation_summary(conversation.id, db, user_id=conversation.user_id)
    await db.flush()


async def get_sync_state(db: AsyncSession, *, user_id: int, external_session_id: str | None) -> dict | None:
    """Read-only `conversation_sync` block for any tool result; None outside a ChatGPT chat."""
    if external_session_id is None:
        return None
    mapping = await db.scalar(
        select(ExternalChatSession).where(
            ExternalChatSession.user_id == user_id,
            ExternalChatSession.provider == "chatgpt",
            ExternalChatSession.external_session_id == external_session_id,
        )
    )
    if mapping is None:
        return _sync_state(0, None, memory=memory_progress(await get_memory_source(db, user_id), 0, 0))
    if mapping.status != "active" or mapping.conversation_id is None:
        return _deleted_state()
    count = await db.scalar(
        select(func.count()).select_from(ExternalChatTurn).where(ExternalChatTurn.external_session_row_id == mapping.id)
    )
    last = await db.scalar(
        select(ExternalChatTurn)
        .where(ExternalChatTurn.external_session_row_id == mapping.id)
        .order_by(ExternalChatTurn.sequence_no.desc())
        .limit(1)
    )
    anchor = None
    if last is not None:
        rows = await db.scalars(
            select(ChatMessage).where(
                ChatMessage.conversation_id == mapping.conversation_id,
                ChatMessage.turn_id == last.internal_turn_id,
            )
        )
        by_role = {row.role: row.content for row in rows}
        if "user" in by_role and "assistant" in by_role:
            anchor = (by_role["user"], by_role["assistant"])
    memory = memory_progress(await get_memory_source(db, user_id), count or 0, mapping.checkpointed_turns or 0)
    return _sync_state(count or 0, anchor, memory=memory)


async def sync_external_conversation(
    db: AsyncSession, *, user_id: int, external_session_id: str, turns: list[CompleteTurn],
    checkpoint_supplied: bool = False,
) -> dict:
    """Merge a window of complete turns into the stored chat; never rejects for lack of overlap.

    `checkpoint_supplied` means the same call carries the checkpoint, so the model is not asked for another.
    """
    if not turns:
        raise ValueError("At least one complete turn is required")
    incoming = [_canonical(turn) for turn in turns]
    owned = await _get_mapping_and_conversation(
        db, user_id=user_id, external_session_id=external_session_id, title_seed=incoming[0][0],
    )
    if owned is None:
        return {
            "status": "session_deleted", "received_turns": len(turns), "matched_turns": 0,
            "appended_turns": 0, "confirmed_turns": 0, "conversation_sync": _deleted_state(),
        }
    mapping, conversation = owned

    stored = await _load_stored_turns(db, mapping, conversation)
    pairs = _align(
        [
            _folded(s.user_message.content, s.assistant_message.content, provisional=s.ledger.sync_status == "provisional")
            for s in stored
        ],
        [_folded(user, assistant) for user, assistant in incoming],
    )
    confirmed = 0
    for stored_index, incoming_index in pairs:
        if stored[stored_index].ledger.sync_status == "provisional":
            _confirm_provisional(stored[stored_index], *incoming[incoming_index])
            confirmed += 1

    snapshots = [
        (s.user_message.content, s.assistant_message.content, s.ledger.sync_status, s.user_message.created_at)
        for s in stored
    ]
    old_auto_title = external_conversation_title(snapshots[0][0]) if snapshots else None
    plan = _merge_plan(len(stored), len(incoming), pairs)
    first_new = next((pos for pos, (kind, _) in enumerate(plan) if kind == "new"), None)
    appended = sum(1 for kind, _ in plan if kind == "new")
    rebuilt = first_new is not None and first_new < len(stored)

    if first_new is not None:
        if rebuilt:
            await _delete_turns(db, stored[first_new:])
            # Only the untouched prefix is still what a checkpoint distilled.
            mapping.checkpointed_turns = min(mapping.checkpointed_turns or 0, first_new)
        sequence_no = stored[first_new - 1].ledger.sequence_no if first_new else 0
        for kind, index in plan[first_new:]:
            sequence_no += 1
            if kind == "stored":
                user, assistant, status, created_at = snapshots[index]
            else:
                (user, assistant), status, created_at = incoming[index], "confirmed", None
            await _append_turn(
                db, mapping=mapping, conversation=conversation, sequence_no=sequence_no,
                user=user, assistant=assistant, sync_status=status, created_at=created_at,
            )

    memory_source = await get_memory_source(db, user_id)
    if appended or confirmed:
        new_title = None
        if first_new == 0 and conversation.title == old_auto_title:
            new_title = incoming[plan[0][1]][0]
        # A ChatGPT-written summary beats the crude rolling one until a rebuild invalidates it.
        await _refresh_conversation_metadata(
            db, conversation, mapping, title=new_title,
            keep_summary=memory_source == "mcp" and (mapping.checkpointed_turns or 0) > 0,
        )
    else:
        mapping.last_synced_at = utc_now_db()
        await db.flush()

    last_kind, last_index = plan[-1]
    last_turn = snapshots[last_index][:2] if last_kind == "stored" else incoming[last_index]
    continuity = "verified" if not stored or pairs else "unverified"
    previous_turn = snapshots[-1][:2] if continuity == "unverified" else None
    instruction = UNVERIFIED if previous_turn else (SYNCED if appended or confirmed else UP_TO_DATE)
    return {
        "status": "ok",
        "conversation_id": conversation.id,
        "received_turns": len(turns),
        "matched_turns": len(pairs),
        "appended_turns": appended,
        "confirmed_turns": confirmed,
        "rebuilt": rebuilt,
        "continuity": continuity,
        "conversation_sync": _sync_state(
            len(plan), last_turn, previous_turn=previous_turn, instruction=instruction,
            memory=memory_progress(memory_source, len(plan), mapping.checkpointed_turns or 0),
            offer_checkpoint=not checkpoint_supplied,
        ),
    }
