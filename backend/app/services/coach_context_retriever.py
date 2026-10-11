"""Composite context retrieval for coach skills.

Phase 3 starts deliberately small: retrieve only user-scoped notes and memories,
return explicit source indicators, and wrap retrieved text as untrusted context.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.note import Note

def _terms_from_text(value: Any) -> list[str]:
    text = str(value or "").strip().lower()
    if not text:
        return []
    raw_terms = re.findall(r"[\w\u4e00-\u9fff]{2,}", text)
    stop = {
        "我",
        "我们",
        "这个",
        "那个",
        "今天",
        "现在",
        "学习",
        "任务",
        "复习",
        "the",
        "and",
        "that",
        "this",
    }
    terms: list[str] = []

    def add_term(term: str) -> None:
        if term in stop or term in terms:
            return
        terms.append(term[:40])

    for term in raw_terms:
        add_term(term)
        if re.search(r"[\u4e00-\u9fff]", term) and len(term) > 4:
            # Chinese text often arrives as one long token. Add stable short
            # windows so "线性代数任务太多了" can still match notes/memories
            # containing "线性代数".
            for size in (4, 3, 2):
                for idx in range(0, len(term) - size + 1):
                    add_term(term[idx : idx + size])
    return terms[:8]


def _query_terms(event: dict[str, Any], snapshot: dict[str, Any]) -> list[str]:
    payload = event.get("payload") or {}
    values: list[Any] = [
        payload.get("text"),
        payload.get("message"),
        payload.get("task_name"),
        event.get("event_type"),
    ]
    tasks = snapshot.get("tasks") or {}
    for item in (tasks.get("today_tasks") or [])[:2]:
        values.append(item.get("title"))
    for item in (tasks.get("overdue_tasks") or [])[:2]:
        values.append(item.get("title"))
    for item in ((snapshot.get("review") or {}).get("due_review_items") or [])[:2]:
        values.append(item.get("title"))
        values.append(item.get("knowledge_point"))

    terms: list[str] = []
    for value in values:
        for term in _terms_from_text(value):
            if term not in terms:
                terms.append(term)
    return terms[:10]


def _score_text(terms: list[str], *values: Any) -> int:
    text = "\n".join(str(v or "").lower() for v in values)
    return sum(1 for term in terms if term and term.lower() in text)


def _compact(value: Any, limit: int = 240) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


async def retrieve_coach_context(
    db: AsyncSession,
    user_id: int,
    event: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    max_notes: int = 3,
    max_memories: int = 3,
) -> dict[str, Any]:
    terms = _query_terms(event, snapshot)
    sources: list[dict[str, Any]] = []
    from app.services.context_builder import ContextBuilder, add_personal_context
    from app.services.context_policy import request_for_user

    builder = ContextBuilder(token_budget=7000)

    if terms:
        note_filters = []
        for term in terms[:6]:
            like = f"%{term}%"
            note_filters.append(or_(Note.title.ilike(like), Note.content.ilike(like), Note.tags.ilike(like)))

        note_result = await db.execute(
            select(Note)
            .where(Note.user_id == user_id, or_(*note_filters))
            .order_by(Note.updated_at.desc(), Note.created_at.desc(), Note.id.desc())
            .limit(max_notes * 4)
        )
        note_candidates = note_result.scalars().all()
        note_candidates.sort(key=lambda n: _score_text(terms, n.title, n.content, n.tags), reverse=True)
        for note in note_candidates[:max_notes]:
            source = {
                "type": "note",
                "id": note.id,
                "title": note.title or "无标题笔记",
                "route": "/notes",
                "snippet": _compact(note.content, 160),
            }
            sources.append(source)
            builder.add(f"note:{note.id}", "note", {"title": note.title,
                "text": (note.content or "")[:1800], "truncated": len(note.content or "") > 1800},
                version=str(note.updated_at), priority=80)

    payload = event.get("payload") or {}
    query = str(payload.get("text") or payload.get("message") or payload.get("task_name") or " ".join(terms))
    request = await request_for_user(db, user_id, query,
        target_scope={"task_type": payload["task_type"]} if payload.get("task_type") else None)
    await add_personal_context(builder, db, user_id, request, memory_limit=max_memories)
    bundle = builder.build()
    selected = {item.source for item in bundle.items}
    sources = [source for source in sources if f"note:{source['id']}" in selected]
    for item in bundle.items:
        if item.kind == "memory":
            memory = item.content
            sources.append({"type": "memory", "id": memory["id"], "title": memory["key"],
                "category": memory["category"], "snippet": _compact(memory["value"], 160)})
        elif item.kind in {"hypothesis", "correction", "experience"}:
            sources.append({"type": item.kind, "id": item.source.split(":", 1)[1],
                "version": item.version, "title": "阶段性理解与连续经历"})

    return {
        "query_terms": terms,
        "sources": sources,
        "wrapped_context": bundle.render(),
        "context_manifest": bundle.diagnostics,
    }
