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


# ---------------------------------------------------------------------------
# P1: Cross-Exam Pattern Map, Interleaving, Behavior Coach & Exact UTC Retest
# ---------------------------------------------------------------------------


class P1PatternInterleavingRequest(BaseModel):
    folder_path: str | None = Field(default=None, max_length=500)
    material_ids: list[int] | None = None
    subject: str | None = Field(default=None, max_length=120)
    pattern_keys: list[str] | None = None
    max_items_per_pattern: int = Field(default=2, ge=1, le=6)
    max_total_items: int = Field(default=6, ge=1, le=20)
    user_requested: bool = True


class P1BehaviorFeedbackRequest(BaseModel):
    action: Literal[
        "dismiss",
        "exclude_evidence",
        "narrow_scope",
        "counter_evidence",
        "opt_out_hint",
        "request_hint",
    ]
    skill_key: str = Field(default="check_key_condition", min_length=1, max_length=120)
    discipline_scope: str = Field(default="general", max_length=80)
    evidence_root_id: str | None = Field(default=None, max_length=160)
    allowed_chapter_ids: list[int] | None = None
    note: str = Field(default="", max_length=1000)


def _project_p1_behavior_summary_for_ui(raw: dict[str, Any]) -> dict[str, Any]:
    """Project P1 behavior/scaffold/retest summary into a calm, zero-jargon UI contract."""
    raw_sug = raw.get("proactive_suggestion") or {}
    proactive_suggestion: dict[str, Any] | None = None
    if raw_sug.get("eligible") is True:
        sug_meta = raw_sug.get("suggestion") if isinstance(raw_sug.get("suggestion"), dict) else {}
        skill_label = str(raw_sug.get("skill_label") or raw_sug.get("skill_key") or "关键条件").strip()
        omissions = int(raw_sug.get("verified_omissions") or 0)
        headline = str(
            sug_meta.get("headline")
            or sug_meta.get("summary")
            or f"最近在「{skill_label}」上有 {omissions} 次同类遗漏，花 2 分钟练 1 组对比？"
        ).strip()
        evidence_quotes: list[dict[str, str]] = []
        for item in raw_sug.get("canonical_evidence") or []:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("root_id") or "").strip()
            quote = str(item.get("quote") or item.get("user_answer") or item.get("summary") or "").strip()
            if not rid and not quote:
                continue
            evidence_quotes.append({
                "root_id": rid or f"ev_{len(evidence_quotes) + 1}",
                "quote": quote[:240],
                "occurred_at": str(item.get("occurred_at") or ""),
            })
        proactive_suggestion = {
            "eligible": True,
            "skill_key": str(raw_sug.get("skill_key") or raw.get("skill_key") or "check_key_condition"),
            "headline": headline[:160],
            "action_label": str(sug_meta.get("action_label") or "试 1 题")[:32],
            "evidence_count": int(raw_sug.get("displayed_count") or raw_sug.get("verified_root_count") or 0),
            "evidence_quotes": evidence_quotes[:5],
        }

    raw_sc = raw.get("scaffold_hint") or {}
    ui_mode = str(raw_sc.get("ui_hint_mode") or "on_demand_only")
    if ui_mode not in ("line", "chip", "on_demand_only"):
        ui_mode = "on_demand_only"
    on_demand = [
        str(x).strip()
        for x in (raw_sc.get("on_demand_hints") or [])
        if str(x).strip()
    ]
    scaffold_hint: dict[str, Any] | None = {
        "skill_key": str(raw_sc.get("skill_key") or raw.get("skill_key") or "check_key_condition"),
        "ui_hint_mode": ui_mode,
        "hint_text": "" if ui_mode == "on_demand_only" else str(raw_sc.get("hint_text") or "").strip(),
        "on_demand_hints": on_demand[:3],
        "routine_reminders_paused": bool(raw_sc.get("routine_reminders_paused")),
    }

    raw_rt = raw.get("retest_status") or {}
    raw_sig = raw.get("report_signals") or {}
    facts = raw_sig.get("before_after_facts") if isinstance(raw_sig.get("before_after_facts"), dict) else {}
    then_summary = str(facts.get("then_answer") or "").strip() or None
    now_summary = str(facts.get("now_capability") or "").strip() or None
    retest_status: dict[str, Any] | None = None
    if raw_rt.get("anchor_at") is not None or then_summary or now_summary:
        meets = bool(raw_rt.get("meets_48h_no_help"))
        raw_status = str(raw_rt.get("status") or "unknown")
        ui_status = "ready_48h" if meets else ("unknown" if raw_status == "unknown" else "too_early")
        retest_status = {
            "status": ui_status,
            "meets_48h_no_help": meets,
            "elapsed_utc_hours": raw_rt.get("elapsed_utc_hours"),
            "badge_label": str(raw_rt.get("badge_label") or ("独立复测" if meets else "间隔待确认")),
            "then_summary": then_summary,
            "now_summary": now_summary,
        }

    trace = raw_sc.get("trace") if isinstance(raw_sc.get("trace"), list) else []
    independent_completed = int(raw_sc.get("independent_pass_count") or 0)
    independent_opportunities = sum(
        1
        for entry in trace
        if isinstance(entry, dict)
        and entry.get("stage") in ("independent_try", "delayed_verify")
        and entry.get("outcome") not in ("undelivered", "unknown")
    )
    if independent_opportunities < independent_completed:
        independent_opportunities = independent_completed

    retest_48h_passed = int(raw_sig.get("verified_independent_retest_count") or 0)
    retest_48h_total = retest_48h_passed
    novel_transfer_passed = int(raw_sig.get("joint_seven_day_novel_pass_count") or 0)
    has_comparable_data = bool(
        independent_opportunities > 0
        or retest_48h_total > 0
        or novel_transfer_passed > 0
    )

    return {
        "proactive_suggestion": proactive_suggestion,
        "scaffold_hint": scaffold_hint,
        "retest_status": retest_status,
        "report_signals": {
            "independent_completed": independent_completed,
            "independent_opportunities": independent_opportunities,
            "retest_48h_passed": retest_48h_passed,
            "retest_48h_total": retest_48h_total,
            "novel_transfer_passed": novel_transfer_passed,
            "has_comparable_data": has_comparable_data,
        },
    }


@router.get("/p1/pattern-map")
async def get_p1_exam_pattern_map(
    folder_path: str | None = Query(default=None, max_length=500),
    material_id: int | None = Query(default=None, ge=1),
    subject: str | None = Query(default=None, max_length=120),
    capability_tag: str | None = Query(default=None, max_length=120),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Build cross-exam/material pattern map with strict reserved & owner isolation."""
    uid = int(current_user.id)
    mat_ids: list[int] | None = None
    if material_id is not None:
        await _require_owned_material(db, uid, material_id)
        mat_ids = [int(material_id)]
    from app.services.exam_pattern_map_service import build_exam_pattern_map

    return await build_exam_pattern_map(
        db,
        uid,
        folder_path=folder_path,
        material_ids=mat_ids,
        subject=subject,
        capability_tag=capability_tag,
    )


@router.post("/p1/pattern-interleaving")
async def create_p1_pattern_interleaving_drill(
    body: P1PatternInterleavingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Plan a mixed confusable pattern drill with method names hidden from the learner."""
    uid = int(current_user.id)
    if body.material_ids:
        for mid in body.material_ids:
            await _require_owned_material(db, uid, int(mid))
    from app.services.exam_pattern_map_service import plan_pattern_interleaving_practice

    return await plan_pattern_interleaving_practice(
        db,
        uid,
        folder_path=body.folder_path,
        material_ids=body.material_ids,
        subject=body.subject,
        pattern_keys=body.pattern_keys,
        max_items_per_pattern=body.max_items_per_pattern,
        max_total_items=body.max_total_items,
        user_requested=body.user_requested,
    )


@router.get("/p1/behavior-summary")
async def get_p1_behavior_coach_summary(
    skill_key: str | None = Query(default=None, max_length=120),
    discipline_scope: str = Query(default="general", max_length=80),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return P1 behavior suggestion, zero-jargon scaffold hint, exact UTC 48h retest & growth signals."""
    uid = int(current_user.id)
    from app.services.p1_behavior_coach_service import build_p1_behavior_summary

    raw = await build_p1_behavior_summary(
        db,
        uid,
        skill_key=skill_key,
        discipline_scope=discipline_scope,
    )
    return _project_p1_behavior_summary_for_ui(raw)


@router.post("/p1/behavior-feedback")
async def submit_p1_behavior_feedback(
    body: P1BehaviorFeedbackRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Persist learner behavior/scaffold feedback (dismiss, exclude evidence, opt-out, hint request)."""
    uid = int(current_user.id)
    from app.services.p1_behavior_coach_service import (
        build_p1_behavior_summary,
        record_behavior_feedback,
        record_scaffold_event,
    )

    if body.action == "opt_out_hint":
        await record_scaffold_event(
            db,
            uid,
            discipline_scope=body.discipline_scope,
            skill_key=body.skill_key,
            opt_out=True,
            declined=True,
            action="opt_out_hint",
        )
    elif body.action == "request_hint":
        await record_scaffold_event(
            db,
            uid,
            discipline_scope=body.discipline_scope,
            skill_key=body.skill_key,
            help_requested=True,
            hint_used=True,
            hint_exposure="on_demand",
            action="request_hint",
        )
    else:
        await record_behavior_feedback(
            db,
            uid,
            action=body.action,
            skill_key=body.skill_key,
            evidence_root_id=body.evidence_root_id,
            allowed_chapter_ids=body.allowed_chapter_ids,
            note=body.note,
        )

    await db.flush()
    raw = await build_p1_behavior_summary(
        db,
        uid,
        skill_key=body.skill_key,
        discipline_scope=body.discipline_scope,
    )
    return {
        "ok": True,
        "action": body.action,
        "summary": _project_p1_behavior_summary_for_ui(raw),
    }
