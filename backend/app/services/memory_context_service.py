"""One read-only selection policy for confirmed memories across consumers."""
from __future__ import annotations

from sqlalchemy import case, func, or_, select

from app.models.memory import MemoryDeclaration, UserMemory
from app.services.context_policy import ContextRequest, query_terms, relevance
from app.utils.utc import to_db_utc, to_utc_iso

_INTERNAL_KEYS = ("agent_core_profile", "agent_learning_profile", "agent_memory_learning_checkpoint", "demo_mnemox_seeded")


async def select_memory_context(db, user_id: int, request: ContextRequest, *, limit=10, memory_ids=None):
    """Filter before rank, rank before cap. No lifecycle writes during retrieval."""
    now = to_db_utc(request.now)
    terms = query_terms(request.query)
    text = func.lower(UserMemory.memory_key + " " + UserMemory.memory_value)
    matches = [case((text.contains(t, autoescape=True), min(len(t), 8)), else_=0) for t in terms]
    score = sum(matches) if matches else UserMemory.id * 0
    stmt = select(UserMemory).where(
        UserMemory.user_id == user_id,
        UserMemory.status == "active",
        UserMemory.review_status == "confirmed",
        UserMemory.memory_key.notin_(_INTERNAL_KEYS),
        or_(UserMemory.expires_at.is_(None), UserMemory.expires_at > now),
    )
    # Declarations may have a future effective time even while the projection
    # is marked active. Legacy rows without declarations remain compatible.
    has_declaration = select(MemoryDeclaration.id).where(
        MemoryDeclaration.memory_id == UserMemory.id, MemoryDeclaration.user_id == user_id,
    ).exists()
    valid_declaration = select(MemoryDeclaration.id).where(
        MemoryDeclaration.memory_id == UserMemory.id, MemoryDeclaration.user_id == user_id,
        MemoryDeclaration.review_status == "confirmed", MemoryDeclaration.valid_from <= now,
        or_(MemoryDeclaration.valid_to.is_(None), MemoryDeclaration.valid_to > now),
    ).exists()
    stmt = stmt.where(or_(~has_declaration, valid_declaration))
    if memory_ids is not None:
        stmt = stmt.where(UserMemory.id.in_(memory_ids))
    if request.material_ids:
        stmt = stmt.where(or_(UserMemory.material_id.is_(None), UserMemory.material_id.in_(request.material_ids)))
    if terms:
        stmt = stmt.where(score > 0)
    rows = (await db.scalars(stmt.order_by(score.desc(), UserMemory.is_locked.desc(),
        UserMemory.last_seen_at.desc(), UserMemory.id.desc()).limit(max(1, min(limit, 30)))
        .execution_options(populate_existing=True))).all()
    result = []
    for row in rows:
        result.append({
            "id": row.id, "key": row.memory_key, "value": row.memory_value,
            "category": row.category, "memory_type": row.memory_type,
            "source": f"memory:{row.id}", "source_type": row.source_type,
            "source_id": row.source_id, "review_status": row.review_status,
            "version": to_utc_iso(row.updated_at) if row.updated_at else None,
            "expires_at": to_utc_iso(row.expires_at) if row.expires_at else None,
            "material_id": row.material_id, "confidence": row.confidence,
            "locked": bool(row.is_locked), "evidence": row.evidence,
            "score": relevance(request.query, row.memory_key, row.memory_value),
        })
    return result
