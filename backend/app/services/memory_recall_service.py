"""Ranking-only decay and reply-grounded reinforcement after a later user turn."""
from __future__ import annotations

import json
import re

from sqlalchemy import select, update

from app.config import settings
from app.models.chat import ChatMessage, ChatTurn
from app.models.memory import UserMemory
from app.services.context_policy import ContextRequest, query_terms, relevance
from app.utils.utc import to_db_utc

CORRECTION = re.compile(r"不对|不是这样|记错|记反|记混|搞错|纠正|更正|我没说过|不是我说的|"
                        r"\b(?:wrong|incorrect|that's not right)\b", re.I)
_CLAUSE_SPLIT = re.compile(r"[。！？；;\n]+")
_DIRECTIVE_CATEGORIES = frozenset({"style", "habit"})
_DIRECTIVE_KEY_PREFIXES = ("habit_", "style_", "coaching_", "explain_style", "learning_style", "teaching_style")
_LITERAL_ID_ONLY = re.compile(r"^(?:请看|参见|参考|见)?\s*memory:\d+[。.!！\s]*$", re.I)
_MIN_DIRECTIVE_REPLY_CHARS = 40


def _reply_supports_memory_recall(doc, reply_text: str) -> bool:
    """Decide whether a completed assistant reply justifies refreshing recall_count.

    Topic/factual memories keep reply-grounded lexical overlap (including clause-level
    overlap for merged multi-sentence memories). Coaching-style / habit directives shape
    *how* the coach teaches without being quoted verbatim, so any substantive completed
    reply (not later corrected by the learner) counts as a gentle recall refresh.
    """
    memory_value = str(doc.content.get("value") or "").strip()
    cleaned_reply = (reply_text or "").strip()
    if not cleaned_reply or len(query_terms(memory_value)) < 2:
        return False
    if relevance(memory_value, cleaned_reply) >= 0.5:
        return True
    clauses = [
        clause.strip()
        for clause in _CLAUSE_SPLIT.split(memory_value)
        if len(query_terms(clause.strip())) >= 3
    ]
    if len(clauses) >= 2:
        reply_lower = cleaned_reply.lower()
        for clause in clauses:
            clause_terms = query_terms(clause)
            matched_count = sum(1 for term in clause_terms if term in reply_lower)
            if relevance(clause, cleaned_reply) >= 0.25 and matched_count >= 4:
                return True
    category = str(doc.content.get("category") or "").strip().lower()
    memory_key = str(doc.content.get("key") or "").strip().lower()
    is_directive = category in _DIRECTIVE_CATEGORIES or (
        category == "preference" and memory_key.startswith(_DIRECTIVE_KEY_PREFIXES)
    )
    if (
        is_directive
        and len(cleaned_reply) >= _MIN_DIRECTIVE_REPLY_CHARS
        and not _LITERAL_ID_ONLY.fullmatch(cleaned_reply)
    ):
        return True
    return False


def half_life_days(row):
    category = (row.category or "").lower()
    kind = (row.memory_kind or "").lower()
    if kind in {"plan", "promise", "commitment"} or category in {"goal", "plan", "promise", "commitment"}:
        return 30
    if row.memory_type == "episodic" or category in {"experience", "event", "emotion"}:
        return 14
    if category in {"preference", "interest", "habit"}:
        return 180
    return 365


def freshness_weight(row, now):
    if row.is_locked:
        return 1.0
    times = [to_db_utc(value) for value in
             (row.last_recalled_at, row.last_seen_at, row.created_at) if value is not None]
    if not times:
        return 1.0
    age_days = max(0.0, (to_db_utc(now) - max(times)).total_seconds() / 86400)
    return min(1.0, 0.5 ** (age_days / half_life_days(row)))


def experience_freshness_weight(row, now=None):
    from app.utils.utc import utc_now_db
    stamp = row.occurred_at or row.recorded_at or row.first_seen_at
    if stamp is None:
        return 1.0
    age = max(0.0, (to_db_utc(now or utc_now_db()) - to_db_utc(stamp)).total_seconds() / 86400)
    return min(1.0, 0.5 ** (age / 14))


async def rank_memory_results(db, user_id, request, results):
    from app.services.memory_context_service import eligible_memory_statement
    rows = (await db.scalars(eligible_memory_statement(user_id, request).where(
        UserMemory.id.in_([int(item["id"]) for item in results])))).all()
    weights = {row.id: freshness_weight(row, request.now) for row in rows}
    ranked = [{**item, "score": item.get("score", 0) * weights[int(item["id"])]}
              for item in results if int(item["id"]) in weights]
    return sorted(ranked, key=lambda item: (item["score"], item.get("locked", False), int(item["id"])), reverse=True)


async def reinforce_previous_recall(db, user_id, conversation_id, next_turn_id, user_message, *, now):
    if not settings.MEMORY_RECALL_DECAY_ENABLED:
        return []
    previous = await db.scalar(select(ChatTurn).where(
        ChatTurn.user_id == user_id, ChatTurn.conversation_id == conversation_id,
        ChatTurn.status == "completed", ChatTurn.id != next_turn_id
    ).order_by(ChatTurn.updated_at.desc(), ChatTurn.id.desc()).limit(1))
    if previous is None:
        return []
    try:
        diagnostics = json.loads(previous.context_diagnostics or "{}")
    except (ValueError, TypeError):
        return []
    if diagnostics.get("recall_checked_by_turn"):
        return []
    diagnostics["recall_checked_by_turn"] = next_turn_id
    reinforced = []
    if not CORRECTION.search(user_message or ""):
        reply = await db.scalar(select(ChatMessage).where(
            ChatMessage.conversation_id == conversation_id, ChatMessage.turn_id == previous.id,
            ChatMessage.role == "assistant", ChatMessage.status == "completed"))
        reply_text = (reply.content or "") if reply else ""
        expected = {item["source"]: item.get("version") for item in diagnostics.get("decisions", [])
                    if item.get("reason") in ("selected", "truncated")
                    and str(item.get("source", "")).startswith("memory:")}
        if expected and reply_text:
            from app.services.memory_source_service import source_documents
            request = ContextRequest.from_query("", now=now)
            docs = await source_documents(db, user_id, request, sources=list(expected), limit=30)
            for doc in docs:
                if doc.kind != "memory" or doc.version != expected.get(doc.source):
                    continue
                if not _reply_supports_memory_recall(doc, reply_text):
                    continue
                memory_id = int(doc.source.split(":")[1])
                await db.execute(update(UserMemory).where(
                    UserMemory.id == memory_id, UserMemory.user_id == user_id).values(
                        last_recalled_at=to_db_utc(now), recall_count=UserMemory.recall_count + 1,
                        # Recall does not revise the fact or its source version.
                        updated_at=UserMemory.updated_at))
                reinforced.append(doc.source)
    diagnostics["reinforced_sources"] = reinforced
    diagnostics["recall_followup_corrected"] = bool(CORRECTION.search(user_message or ""))
    previous.context_diagnostics = json.dumps(diagnostics, ensure_ascii=False)
    return reinforced
