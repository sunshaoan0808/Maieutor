"""3-tier question distillation, JIT variant generation, targeted practice & dispute routes."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.auth import get_current_user
from app.database import async_session_maker, get_db
from app.models.material import Chapter, Material
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.models.user import User
from app.services.question_variant_service import (
    cache_variant_on_analysis,
    generate_jit_counterfactual_variant,
)
from app.services.targeted_practice_service import plan_targeted_practice
from app.utils.utc import to_utc_iso

router = APIRouter(prefix="/api/question-distillation", tags=["question-distillation"])

_RESERVED_REDACTED_KEYS = frozenset({
    "official_answer",
    "answer",
    "proposed_answer",
    "independent_answer",
    "answer_explanation",
    "answer_source_ref",
    "rubric",
    "hidden_rubric",
    "teacher_rubric",
    "teacher_notes",
    "cues",
    "direct_target",
    "inferred_targets",
    "key_steps",
    "alternatives",
    "acceptable_alternatives",
    "counterfactual_directions",
    "cached_variants",
})


class SyncSourcesRequest(BaseModel):
    chapter_id: int | None = None
    source_kind: str | None = Field(default=None, max_length=32)
    run_tier1: bool = False
    force_tier1: bool = False


class AnalyzeSourceRequest(BaseModel):
    chapter_distillation_text: str = Field(default="", max_length=20000)
    force: bool = False


class GenerateVariantRequest(BaseModel):
    goal: Literal[
        "minimal_counterfactual",
        "boundary_contrast",
        "transfer_practice",
        "error_clarification",
    ] = "minimal_counterfactual"
    format_hint: Literal["short_answer", "choice"] = "short_answer"
    learner_wrong_answer: str = Field(default="", max_length=4000)
    chapter_knowledge: str = Field(default="", max_length=12000)
    cache_if_verified: bool = True


class PlanPracticeRequest(BaseModel):
    material_id: int | None = None
    chapter_id: int | None = None
    target_goal: str = Field(default="", max_length=1000)
    count: int = Field(default=3, ge=0, le=50)
    mode: Literal["practice", "formal"] = "practice"
    explain_first: bool = False
    originals_only: bool = False
    generate_counterfactual: bool = False
    learner_wrong_answer: str = Field(default="", max_length=4000)


class ReportDisputeRequest(BaseModel):
    reason_code: str = Field(..., min_length=1, max_length=64)
    note: str = Field(default="", max_length=2000)
    corrected_answer: str | None = Field(default=None, max_length=4000)
    alternative_solution: str | None = Field(default=None, max_length=4000)


class ResolveDisputeRequest(BaseModel):
    action: Literal["confirm_valid", "apply_correction"]
    corrected_answer: str | None = Field(default=None, max_length=4000)
    note: str = Field(default="", max_length=2000)


def _session_factory_for_db(db: AsyncSession):
    """Derive an AsyncSession factory bound to the same AsyncEngine as ``db``."""
    bind = getattr(db, "bind", None)
    if isinstance(bind, AsyncEngine):
        return async_sessionmaker(bind=bind, class_=AsyncSession, expire_on_commit=False)
    if isinstance(bind, AsyncConnection):
        return async_sessionmaker(bind=bind.engine, class_=AsyncSession, expire_on_commit=False)
    return async_session_maker


def _redact_reserved_data(value: Any) -> Any:
    """Recursively remove teacher-only rubrics/keys/cues for reserved items."""
    if isinstance(value, dict):
        return {
            k: _redact_reserved_data(v)
            for k, v in value.items()
            if str(k).lower() not in _RESERVED_REDACTED_KEYS
        }
    if isinstance(value, list):
        return [_redact_reserved_data(item) for item in value]
    return value


async def _require_owned_material(db: AsyncSession, uid: int, material_id: int) -> Material:
    material = await db.scalar(
        select(Material).where(
            Material.id == int(material_id),
            Material.user_id == int(uid),
        )
    )
    if material is None:
        raise HTTPException(status_code=404, detail="Material not found")
    return material


async def _require_owned_chapter(
    db: AsyncSession,
    uid: int,
    chapter_id: int,
    *,
    material_id: int | None = None,
) -> Chapter:
    stmt = (
        select(Chapter)
        .join(Material, Material.id == Chapter.material_id)
        .where(
            Chapter.id == int(chapter_id),
            Material.user_id == int(uid),
        )
    )
    if material_id is not None:
        stmt = stmt.where(Chapter.material_id == int(material_id))
    chapter = await db.scalar(stmt)
    if chapter is None:
        raise HTTPException(status_code=404, detail="Chapter not found")
    return chapter


async def _require_owned_source(db: AsyncSession, uid: int, source_id: int) -> QuestionSource:
    source = await db.scalar(
        select(QuestionSource).where(
            QuestionSource.id == int(source_id),
            QuestionSource.user_id == int(uid),
        )
    )
    if source is None:
        raise HTTPException(status_code=404, detail="Question source not found")
    return source


async def _load_chapter_distillation(db: AsyncSession, uid: int, chapter_id: int | None) -> str:
    if not chapter_id:
        return ""
    try:
        from app.services.material_distillation_service import (
            format_chapter_distillation_for_prompt,
            get_verified_chapter_distillation,
        )

        distilled = await get_verified_chapter_distillation(db, int(uid), int(chapter_id))
        if distilled:
            return str(format_chapter_distillation_for_prompt(distilled) or "").strip()
    except Exception:
        return ""
    return ""


def _compute_local_progress(
    sources: list[QuestionSource],
    tier1_map: dict[int, QuestionAnalysis],
    tier2_map: dict[int, QuestionAnalysis],
) -> dict[str, Any]:
    active = [s for s in sources if s.is_active]
    total = len(active)
    tier1_ready = sum(
        1 for s in active if int(s.id) in tier1_map and tier1_map[int(s.id)].status == "ready"
    )
    tier2_ready = sum(
        1 for s in active if int(s.id) in tier2_map and tier2_map[int(s.id)].status == "ready"
    )
    needs_check = sum(1 for s in active if s.usability_level == "needs_check")
    disputed = sum(1 for s in active if s.dispute_state == "disputed")
    reserved = sum(1 for s in active if s.usability_level == "reserved")
    return {
        "total_sources": total,
        "indexed_count": total,
        "tier1_scanned_count": tier1_ready,
        "tier2_analyzed_count": tier2_ready,
        "needs_check_count": needs_check,
        "disputed_count": disputed,
        "reserved_count": reserved,
    }


def _serialize_source_row(
    source: QuestionSource,
    *,
    tier1: QuestionAnalysis | None,
    tier2: QuestionAnalysis | None,
) -> dict[str, Any]:
    is_reserved = source.usability_level == "reserved"
    tier1_info: dict[str, Any] | None = None
    if tier1 is not None:
        raw_t1_payload = dict(tier1.payload_json) if isinstance(tier1.payload_json, dict) else {}
        tier1_info = {
            "status": tier1.status,
            "usability_level": tier1.usability_level,
            "capability_tag": tier1.capability_tag,
            "structural_signature": tier1.structural_signature,
            "novel_vs_sibling": bool(tier1.novel_vs_sibling),
            "payload": _redact_reserved_data(raw_t1_payload) if is_reserved else raw_t1_payload,
        }

    base: dict[str, Any] = {
        "id": int(source.id),
        "source_kind": source.source_kind,
        "source_id": int(source.source_id),
        "chapter_id": source.chapter_id,
        "source_revision": source.source_revision,
        "locator": source.locator,
        "part_path": source.part_path,
        "item_no": source.item_no,
        "item_revision": source.item_revision,
        "parent_ref": source.parent_ref,
        "page_no": source.page_no,
        "line_no": source.line_no,
        "needs_visual": bool(source.needs_visual),
        "is_active": bool(source.is_active),
        "usability_level": source.usability_level,
        "dispute_state": source.dispute_state,
        "dispute_note": source.dispute_note,
        "tier1": tier1_info,
        "tier2_ready": bool(tier2 is not None and tier2.status == "ready"),
        "created_at": to_utc_iso(source.created_at) if source.created_at else None,
        "updated_at": to_utc_iso(source.updated_at) if source.updated_at else None,
    }

    if is_reserved:
        # Strict anti-leakage firewall for reserved assessment items:
        # NEVER expose hidden teacher rubrics, official answers, answer refs, or Tier 2 cues.
        base.update({
            "shared_context": None,
            "stem": None,
            "options": [],
            "official_answer": None,
            "answer_origin": source.answer_origin,
            "page_image_refs": [],
            "reserved_redacted": True,
        })
        return base

    base.update({
        "shared_context": source.shared_context,
        "stem": source.stem,
        "options": list(source.options_json) if isinstance(source.options_json, list) else [],
        "official_answer": source.official_answer,
        "answer_origin": source.answer_origin,
        "answer_source_ref": source.answer_source_ref,
        "page_image_refs": list(source.page_image_refs) if isinstance(source.page_image_refs, list) else [],
        "reserved_redacted": False,
    })
    return base


@router.get("/materials/{material_id}/sources")
async def list_material_question_sources(
    material_id: int,
    chapter_id: int | None = Query(default=None),
    include_inactive: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return Tier 0 sources, progress summary, and Tier 1 tags for an owned material."""
    uid = int(current_user.id)
    await _require_owned_material(db, uid, material_id)
    if chapter_id is not None:
        await _require_owned_chapter(db, uid, chapter_id, material_id=material_id)

    stmt = select(QuestionSource).where(
        QuestionSource.user_id == uid,
        QuestionSource.source_id == int(material_id),
    )
    if chapter_id is not None:
        stmt = stmt.where(QuestionSource.chapter_id == int(chapter_id))
    if not include_inactive:
        stmt = stmt.where(QuestionSource.is_active.is_(True))
    stmt = stmt.order_by(QuestionSource.line_no.asc(), QuestionSource.id.asc())
    sources = list((await db.scalars(stmt)).all())

    tier1_map: dict[int, QuestionAnalysis] = {}
    tier2_map: dict[int, QuestionAnalysis] = {}
    if sources:
        rev_by_id = {int(s.id): str(s.item_revision or "") for s in sources}
        analyses = list(
            (
                await db.scalars(
                    select(QuestionAnalysis)
                    .where(
                        QuestionAnalysis.user_id == uid,
                        QuestionAnalysis.question_source_id.in_(list(rev_by_id.keys())),
                        QuestionAnalysis.status.notin_(("superseded", "disabled")),
                    )
                    .order_by(QuestionAnalysis.updated_at.desc(), QuestionAnalysis.id.desc())
                )
            ).all()
        )
        for row in analyses:
            sid = int(row.question_source_id)
            if str(row.item_revision or "") != rev_by_id.get(sid):
                continue
            if row.tier == "tier1_scan" and sid not in tier1_map:
                tier1_map[sid] = row
            elif row.tier == "tier2_deep" and sid not in tier2_map:
                tier2_map[sid] = row

    try:
        from app.services.question_source_service import get_question_source_progress

        progress = await get_question_source_progress(
            db,
            uid,
            int(material_id),
            chapter_id=chapter_id,
        )
    except ImportError:
        progress = _compute_local_progress(sources, tier1_map, tier2_map)

    return {
        "material_id": int(material_id),
        "chapter_id": chapter_id,
        "progress": progress,
        "sources": [
            _serialize_source_row(
                src,
                tier1=tier1_map.get(int(src.id)),
                tier2=tier2_map.get(int(src.id)),
            )
            for src in sources
        ],
    }


@router.post("/materials/{material_id}/sync")
async def sync_material_sources(
    material_id: int,
    body: SyncSourcesRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run Tier 0 deterministic question source extraction (+ optional Tier 1 scan)."""
    req = body or SyncSourcesRequest()
    uid = int(current_user.id)
    material = await _require_owned_material(db, uid, material_id)
    chapter = (
        await _require_owned_chapter(db, uid, req.chapter_id, material_id=material_id)
        if req.chapter_id is not None
        else None
    )

    from app.services.question_source_service import (
        get_question_source_progress,
        sync_material_question_sources,
    )

    sources = await sync_material_question_sources(
        db,
        uid,
        material,
        chapter=chapter,
        source_kind=req.source_kind,
    )
    await db.flush()

    tier1_result: dict[str, Any] | None = None
    if req.run_tier1 and sources:
        # Commit Tier 0 rows and release DB lock before external Tier 1 LLM calls.
        await db.commit()
        from app.services.question_distillation_service import run_tier1_question_scan

        sessions = _session_factory_for_db(db)
        tier1_result = await run_tier1_question_scan(
            sessions,
            uid,
            sources,
            force=req.force_tier1,
        )

    progress = await get_question_source_progress(
        db,
        uid,
        int(material_id),
        chapter_id=req.chapter_id,
    )
    return {
        "material_id": int(material_id),
        "chapter_id": req.chapter_id,
        "synced_count": len(sources),
        "tier1_result": tier1_result,
        "progress": progress,
    }


@router.post("/sources/{source_id}/analyze")
async def analyze_question_source(
    source_id: int,
    body: AnalyzeSourceRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run JIT Tier 2 deep pedagogical analysis for a single owned question source."""
    req = body or AnalyzeSourceRequest()
    uid = int(current_user.id)
    source = await _require_owned_source(db, uid, source_id)
    if not source.is_active:
        raise HTTPException(status_code=409, detail="Question source is inactive")
    if source.dispute_state == "disputed":
        raise HTTPException(status_code=409, detail="Question source is currently disputed")

    chapter_text = req.chapter_distillation_text.strip()
    if not chapter_text and source.chapter_id:
        chapter_text = await _load_chapter_distillation(db, uid, int(source.chapter_id))

    is_reserved = source.usability_level == "reserved"
    # Release DB transaction before external LLM call.
    await db.commit()

    from app.services.question_distillation_service import ensure_tier2_deep_analysis

    sessions = _session_factory_for_db(db)
    result = await ensure_tier2_deep_analysis(
        sessions,
        uid,
        int(source.id),
        chapter_distillation_text=chapter_text,
        force=req.force,
    )
    if is_reserved and isinstance(result, dict):
        redacted = _redact_reserved_data(result)
        redacted["reserved_redacted"] = True
        return redacted
    return result


@router.post("/sources/{source_id}/variant")
async def generate_question_variant(
    source_id: int,
    body: GenerateVariantRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Generate and blindly re-solve a JIT counterfactual/practice variant."""
    req = body or GenerateVariantRequest()
    uid = int(current_user.id)
    source = await _require_owned_source(db, uid, source_id)
    if not source.is_active:
        raise HTTPException(status_code=409, detail="Question source is inactive")
    if source.usability_level == "reserved":
        raise HTTPException(
            status_code=409,
            detail="Reserved assessment items cannot generate practice variants",
        )
    if source.dispute_state == "disputed":
        raise HTTPException(
            status_code=409,
            detail="Cannot generate variants from a disputed question source",
        )

    tier2 = await db.scalar(
        select(QuestionAnalysis)
        .where(
            QuestionAnalysis.user_id == uid,
            QuestionAnalysis.question_source_id == int(source.id),
            QuestionAnalysis.item_revision == source.item_revision,
            QuestionAnalysis.tier == "tier2_deep",
            QuestionAnalysis.status.notin_(("superseded", "disputed", "disabled")),
        )
        .order_by(QuestionAnalysis.updated_at.desc(), QuestionAnalysis.id.desc())
        .limit(1)
    )
    tier2_payload = dict(tier2.payload_json) if (tier2 is not None and isinstance(tier2.payload_json, dict)) else None
    chapter_knowledge = req.chapter_knowledge.strip()
    if not chapter_knowledge and source.chapter_id:
        chapter_knowledge = await _load_chapter_distillation(db, uid, int(source.chapter_id))

    source_snapshot = {
        "id": int(source.id),
        "item_revision": source.item_revision,
        "item_no": source.item_no,
        "shared_context": source.shared_context,
        "stem": source.stem,
        "options_json": list(source.options_json) if isinstance(source.options_json, list) else None,
        "official_answer": source.official_answer,
        "needs_visual": bool(source.needs_visual),
        "page_image_refs": list(source.page_image_refs) if isinstance(source.page_image_refs, list) else [],
        "usability_level": source.usability_level,
    }

    try:
        provider = await AIProviderFactory.create_provider(db=db, scenario="review", user_id=uid)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        # Release DB transaction before external LLM generation + verification calls.
        await db.commit()
        variant = await generate_jit_counterfactual_variant(
            provider,
            source=source_snapshot,
            tier2_analysis=tier2_payload,
            chapter_knowledge=chapter_knowledge,
            learner_wrong_answer=req.learner_wrong_answer,
            goal=req.goal,
            format_hint=req.format_hint,
        )
    finally:
        await close_provider_safely(provider)

    cached = False
    if req.cache_if_verified and variant.get("verified") is True:
        cached = await cache_variant_on_analysis(db, uid, int(source.id), variant)
        if cached:
            await db.flush()

    return {
        "source_id": int(source.id),
        "item_revision": source.item_revision,
        "cached": cached,
        "variant": variant,
    }


@router.post("/practice/plan")
async def create_targeted_practice_plan(
    body: PlanPracticeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Plan a frozen targeted practice or formal reserved assessment set."""
    uid = int(current_user.id)
    if body.material_id is not None:
        await _require_owned_material(db, uid, body.material_id)
    if body.chapter_id is not None:
        await _require_owned_chapter(db, uid, body.chapter_id, material_id=body.material_id)

    sessions = (
        _session_factory_for_db(db)
        if body.mode == "practice" and not body.originals_only and not body.explain_first
        else None
    )
    return await plan_targeted_practice(
        db,
        uid,
        material_id=body.material_id,
        chapter_id=body.chapter_id,
        target_goal=body.target_goal,
        count=body.count,
        mode=body.mode,
        explain_first=body.explain_first,
        originals_only=body.originals_only,
        generate_counterfactual=body.generate_counterfactual,
        learner_wrong_answer=body.learner_wrong_answer,
        sessions=sessions,
    )


@router.post("/sources/{source_id}/dispute")
async def dispute_question_source(
    source_id: int,
    body: ReportDisputeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Report a question dispute (missing figure, wrong answer key, alternative solution)."""
    uid = int(current_user.id)
    source = await _require_owned_source(db, uid, source_id)
    from app.services.question_distillation_service import report_question_dispute

    return await report_question_dispute(
        db,
        uid,
        int(source.id),
        reason_code=body.reason_code,
        note=body.note,
        corrected_answer=body.corrected_answer,
        alternative_solution=body.alternative_solution,
    )


@router.post("/sources/{source_id}/dispute/resolve")
async def resolve_question_source_dispute(
    source_id: int,
    body: ResolveDisputeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Resolve an active question dispute by confirming valid or applying correction."""
    uid = int(current_user.id)
    source = await _require_owned_source(db, uid, source_id)
    from app.services.question_distillation_service import resolve_question_dispute

    return await resolve_question_dispute(
        db,
        uid,
        int(source.id),
        action=body.action,
        corrected_answer=body.corrected_answer,
        note=body.note,
    )
