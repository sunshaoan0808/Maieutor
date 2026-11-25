"""Canonical, owner-scoped source snapshots for disposable memory projections.

Index data is never authoritative. Every hit is rehydrated from these sources.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from sqlalchemy import case, func, or_, select

from app.config import settings
from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import ConversationSummary, UserMemory
from app.models.understanding import UnderstandingPreference
from app.services.context_policy import ContextRequest, query_terms, relevance
from app.utils.utc import to_utc_iso


@dataclass(frozen=True)
class MemoryDocument:
    source: str
    kind: str
    text: str
    version: str
    content: dict[str, Any]
    conversation_id: int | None = None

    @classmethod
    def create(cls, source, kind, text, content, *, conversation_id=None):
        payload = json.dumps(content, ensure_ascii=False, sort_keys=True, default=str)
        version = hashlib.sha256(payload.encode()).hexdigest()
        return cls(source, kind, text, version, content, conversation_id)

    def metadata(self, user_id: int):
        return {"user_id": str(user_id), "kind": self.kind, "source": self.source,
                "source_version": self.version, "conversation_id": self.conversation_id or 0}


def memory_document(row: UserMemory) -> MemoryDocument:
    from app.services.memory_context_service import memory_to_context
    content = memory_to_context(row, ContextRequest.from_query(""))
    content.pop("score", None)
    return MemoryDocument.create(f"memory:{row.id}", "memory",
        f"{row.memory_key}\n{row.memory_value}", content)


def goal_document(row) -> MemoryDocument:
    content = {"id": row.id, "key": "当前学习目标", "value": row.title,
        "category": "goal", "source": f"goal:{row.id}", "source_type": "learning_goal",
        "version": str(row.sync_version), "review_status": "confirmed",
        "material_id": row.material_id, "locked": False,
        "created_at": to_utc_iso(row.created_at), "updated_at": to_utc_iso(row.updated_at)}
    return MemoryDocument.create(content["source"], "memory",
        content["key"]+"\n"+content["value"], content)


def summary_document(row: ConversationSummary) -> MemoryDocument:
    content = {"conversation_id": row.conversation_id, "text": row.summary or "",
        "key_points": row.key_points, "open_questions": row.open_questions,
        "decisions": row.decisions, "covers_until_message_id": row.covers_until_message_id,
        "digest_until_message_id": row.digest_until_message_id,
        "updated_at": to_utc_iso(row.updated_at) if row.updated_at else None,
        "epistemic_type": "generated_summary", "source": f"summary:{row.id}"}
    text = "\n".join(str(content.get(key) or "") for key in
                     ("text", "key_points", "open_questions", "decisions"))
    return MemoryDocument.create(f"summary:{row.id}", "history", text, content,
                                conversation_id=row.conversation_id)


def message_document(row: ChatMessage) -> MemoryDocument:
    content = {"conversation_id": row.conversation_id, "message_id": row.id,
        "role": row.role, "text": row.content or "", "status": row.status,
        "created_at": to_utc_iso(row.created_at) if row.created_at else None,
        "epistemic_type": "user_report" if row.role == "user" else "assistant_output",
        "source": f"message:{row.id}"}
    return MemoryDocument.create(f"message:{row.id}", "raw", row.content or "",
                                content, conversation_id=row.conversation_id)


async def allowed_conversation_ids(db, user_id, request, current_id=None):
    from app.services.coach_conversation_search import cross_conversation_enabled
    stmt = select(ChatConversation.id).where(ChatConversation.user_id == user_id)
    if not await cross_conversation_enabled(db, user_id):
        stmt = stmt.where(ChatConversation.id == current_id) if current_id else stmt.where(False)
    if request.material_ids:
        stmt = stmt.where(or_(ChatConversation.material_id.is_(None),
                             ChatConversation.material_id.in_(request.material_ids)))
    return stmt


async def source_documents(db, user_id: int, request: ContextRequest, *,
                           sources=None, current_id=None, query="", limit=30,
                           after_id=0, index_kind=None, kinds=None):
    """Resolve IDs without lexical gates, or rank SQL matches before limiting.

    Index sync uses per-kind keyset pagination, never a newest-N snapshot.
    Experience source validation remains owned by live_experiences.
    """
    from app.services.memory_context_service import eligible_memory_statement
    wanted = set(sources) if sources is not None else None
    limit = max(1, min(int(limit), 500))
    docs: list[MemoryDocument] = []
    needs_conversations = (index_kind in (None, "history", "raw") and
        (wanted is None or any(s.startswith(("summary:", "message:")) for s in wanted)))
    convs = await allowed_conversation_ids(db, user_id, request, current_id) if needs_conversations else None
    terms = query_terms(query)

    def ids(prefix):
        return [int(s.split(":", 1)[1]) for s in wanted or ()
                if s.startswith(prefix + ":") and s.split(":", 1)[1].isdigit()]

    def ranked(stmt, model, text):
        if wanted is not None:
            prefix = {UserMemory: "memory", ConversationSummary: "summary",
                      ChatMessage: "message"}[model]
            return stmt.where(model.id.in_(ids(prefix))).order_by(model.id).limit(limit)
        if index_kind:
            return stmt.where(model.id > after_id).order_by(model.id).limit(limit)
        score = sum((case((func.lower(text).contains(t, autoescape=True), min(len(t), 8)),
                          else_=0) for t in terms), model.id * 0)
        if terms:
            stmt = stmt.where(score > 0)
        return stmt.order_by(score.desc(), model.id.desc()).limit(limit)

    if (kinds is None or "memory" in kinds) and index_kind in (None, "memory") and (wanted is None or ids("memory")):
        rows = (await db.scalars(ranked(eligible_memory_statement(user_id, request),
            UserMemory, UserMemory.memory_key + " " + UserMemory.memory_value)
            .execution_options(populate_existing=True))).all()
        docs.extend(memory_document(row) for row in rows)
    if (kinds is None or "memory" in kinds) and index_kind is None and wanted is not None and ids("goal"):
        from app.models.goal import Goal
        statement = select(Goal).where(Goal.user_id == user_id, Goal.status == "active",
                                       Goal.id.in_(ids("goal")))
        if request.material_ids:
            statement = statement.where(or_(Goal.material_id.is_(None), Goal.material_id.in_(request.material_ids)))
        rows = (await db.scalars(statement.execution_options(populate_existing=True))).all()
        docs.extend(goal_document(row) for row in rows)
    if (kinds is None or "history" in kinds) and index_kind in (None, "history") and (wanted is None or ids("summary")):
        stmt = select(ConversationSummary).where(ConversationSummary.user_id == user_id,
            ConversationSummary.conversation_id.in_(convs),
            ConversationSummary.summary.is_not(None), ConversationSummary.summary != "")
        text = func.coalesce(ConversationSummary.summary, "") + " " + func.coalesce(
            ConversationSummary.open_questions, "") + " " + func.coalesce(ConversationSummary.key_points, "")
        rows = (await db.scalars(ranked(stmt, ConversationSummary, text)
                                .execution_options(populate_existing=True))).all()
        docs.extend(summary_document(row) for row in rows)
    if (kinds is None or "raw" in kinds) and index_kind in (None, "raw") and (wanted is None or ids("message")):
        stmt = select(ChatMessage).where(ChatMessage.conversation_id.in_(convs),
            ChatMessage.role.in_(("user", "assistant")),
            ChatMessage.status.in_(("completed", "interrupted")),
            ChatMessage.content.is_not(None), ChatMessage.content != "")
        rows = (await db.scalars(ranked(stmt, ChatMessage, ChatMessage.content)
                                .execution_options(populate_existing=True))).all()
        docs.extend(message_document(row) for row in rows)
    if (kinds is None or "experience" in kinds) and index_kind in (None, "experience") and (
            wanted is None or any(s.startswith("experience:") for s in wanted)):
        pref = await db.get(UnderstandingPreference, user_id, populate_existing=True)
        if settings.UNDERSTANDING_ENABLED and pref and pref.consume_enabled:
            from app.services.experience_service import live_experiences, public_experience
            live, _ = await live_experiences(db, user_id, now=request.now)
            experiences = []
            for row in live:
                source = f"experience:{row.id}"
                if index_kind == "experience" and after_id and row.id <= str(after_id):
                    continue
                if wanted is not None and source not in wanted:
                    continue
                content = public_experience(row)
                text = json.dumps(content, ensure_ascii=False, default=str)
                if wanted is None and not index_kind and terms and relevance(query, text) <= 0:
                    continue
                experiences.append(MemoryDocument.create(source, "experience", text, content))
            # IDs are strings. A single experience page is explicitly bounded.
            docs.extend(sorted(experiences, key=lambda d: d.source)[:limit])
    return docs
