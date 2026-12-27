"""One read-only selection policy for confirmed memories across consumers."""
from __future__ import annotations

from sqlalchemy import case, func, or_, select

from app.models.memory import MemoryDeclaration, UserMemory
from app.services.context_policy import ContextRequest, query_terms, relevance
from app.utils.utc import to_db_utc, to_utc_iso

_INTERNAL_KEYS = (
    "agent_core_profile",
    "agent_learning_profile",
    "agent_memory_learning_checkpoint",
    "agent_learner_dna",
    "demo_mnemox_seeded",
)


def eligible_memory_statement(user_id, request, *, candidate=False):
    """Authoritative lifecycle/scope checks, independent of search similarity."""
    now = to_db_utc(request.now)
    review_status = "staged" if candidate else "confirmed"
    stmt = select(UserMemory).where(
        UserMemory.user_id == user_id,
        UserMemory.status.in_(("active", "staged") if candidate else ("active",)),
        UserMemory.review_status == review_status,
        UserMemory.memory_key.notin_(_INTERNAL_KEYS),
        or_(UserMemory.expires_at.is_(None), UserMemory.expires_at > now),
    )
    has_declaration = select(MemoryDeclaration.id).where(
        MemoryDeclaration.memory_id == UserMemory.id, MemoryDeclaration.user_id == user_id,
    ).exists()
    valid_declaration = select(MemoryDeclaration.id).where(
        MemoryDeclaration.memory_id == UserMemory.id, MemoryDeclaration.user_id == user_id,
        MemoryDeclaration.review_status == review_status, MemoryDeclaration.valid_from <= now,
        or_(MemoryDeclaration.valid_to.is_(None), MemoryDeclaration.valid_to > now),
    ).exists()
    stmt = stmt.where(or_(~has_declaration, valid_declaration))
    if request.material_ids:
        stmt = stmt.where(or_(UserMemory.material_id.is_(None), UserMemory.material_id.in_(request.material_ids)))
    return stmt


def memory_to_context(row, request):
    from app.config import settings
    timestamps = ({"created_at": to_utc_iso(row.created_at),
                   "last_seen_at": to_utc_iso(row.last_seen_at)}
                  if settings.MEMORY_RELATIVE_TIME_ENABLED else {})
    return {**timestamps,
        "id": row.id, "key": row.memory_key, "value": row.memory_value,
        "category": row.category, "memory_type": row.memory_type,
        "source": f"memory:{row.id}", "source_type": row.source_type,
        "source_id": row.source_id, "review_status": row.review_status,
        "confirmed_by": row.confirmed_by,
        "version": to_utc_iso(row.updated_at) if row.updated_at else None,
        "expires_at": to_utc_iso(row.expires_at) if row.expires_at else None,
        "material_id": row.material_id, "confidence": row.confidence,
        "locked": bool(row.is_locked), "evidence": row.evidence,
        "score": relevance(request.query, row.memory_key, row.memory_value),
    }


async def select_memory_context(db, user_id: int, request: ContextRequest, *, limit=10, memory_ids=None, diagnostics=None):
    """Current facts only. Semantic hits use the SAME validity checks, not a keyword gate."""
    from time import perf_counter
    started = perf_counter()
    lexical = await _select_memory_context(db, user_id, request, limit=limit, memory_ids=memory_ids)
    from app.config import settings
    result = lexical
    if memory_ids is None and request.query.strip() and settings.MEMORY_SEMANTIC_ENABLED:
        from app.services.memory_retrieval_service import augment_memory_results
        result = await augment_memory_results(db, user_id, request, lexical, limit=limit, diagnostics=diagnostics)
    if settings.MEMORY_RECALL_DECAY_ENABLED and result:
        from app.services.memory_recall_service import rank_memory_results
        result = await rank_memory_results(db, user_id, request, result)
    if diagnostics is not None:
        diagnostics.update(lexical_hits=len(lexical), selected=len(result),
                           elapsed_ms=round((perf_counter() - started) * 1000, 2))
    return result


async def select_memory_candidates(db, user_id: int, request: ContextRequest, *, limit=10):
    """Inspect staged candidates without promoting them to facts or indexing them."""
    return await _select_memory_context(db, user_id, request, limit=limit, candidate=True)


async def _select_memory_context(db, user_id, request, *, limit=10, memory_ids=None, candidate=False):
    terms = query_terms(request.query)
    text = func.lower(UserMemory.memory_key + " " + UserMemory.memory_value)
    matches = [case((text.contains(t, autoescape=True), min(len(t), 8)), else_=0) for t in terms]
    score = sum(matches) if matches else UserMemory.id * 0
    stmt = eligible_memory_statement(user_id, request, candidate=candidate)
    if memory_ids is not None:
        stmt = stmt.where(UserMemory.id.in_(memory_ids))
    if terms:
        stmt = stmt.where(score > 0)
    from app.config import settings
    cap = max(1, min(limit, 30))
    rows = (await db.scalars(stmt.order_by(score.desc(), UserMemory.is_locked.desc(),
        UserMemory.last_seen_at.desc(), UserMemory.id.desc()).limit(256 if settings.MEMORY_RECALL_DECAY_ENABLED else cap)
        .execution_options(populate_existing=True))).all()
    if settings.MEMORY_RECALL_DECAY_ENABLED:
        from app.services.memory_recall_service import freshness_weight
        rows.sort(key=lambda row: (memory_to_context(row, request)["score"] * freshness_weight(row, request.now),
                                  bool(row.is_locked), row.id), reverse=True)
    return [memory_to_context(row, request) for row in rows[:cap]]


async def get_top_conversational_conflict_hint(
    db,
    user_id: int,
    query: str,
    *,
    now=None,
) -> dict | None:
    """Return at most 1 topic-relevant unresolved red-tier conflict so Coach can clarify naturally in chat."""
    request = ContextRequest.from_query(query or "", now=now)
    staged_hits = await select_memory_candidates(db, user_id, request, limit=3)
    if not staged_hits:
        return None
    top = staged_hits[0]
    staged_id = top.get("id")
    if staged_id is None:
        return None
    staged_row = await db.get(UserMemory, int(staged_id))
    if staged_row is None or staged_row.user_id != int(user_id):
        return None
    active_row = await db.scalar(
        select(UserMemory)
        .where(
            UserMemory.user_id == int(user_id),
            UserMemory.memory_key == staged_row.memory_key,
            UserMemory.status == "active",
            UserMemory.review_status == "confirmed",
            UserMemory.id != staged_row.id,
        )
        .order_by(UserMemory.is_locked.desc(), UserMemory.id.desc())
        .limit(1)
    )
    if active_row is None:
        return None
    return {
        "staged_memory_id": int(staged_row.id),
        "memory_key": staged_row.memory_key,
        "staged_value": staged_row.memory_value,
        "active_memory_id": int(active_row.id),
        "active_value": active_row.memory_value,
        "active_is_locked": bool(active_row.is_locked),
        "hint": (
            f"检测到与当前话题相关的记忆矛盾（旧：#{active_row.id}「{active_row.memory_value[:80]}」"
            f" vs 新：#{staged_row.id}「{staged_row.memory_value[:80]}」），"
            "可在回复末尾用一句话顺口向用户核实，确认后用 manage_memories(op='resolve_conflict') 直接化解。"
        ),
    }
