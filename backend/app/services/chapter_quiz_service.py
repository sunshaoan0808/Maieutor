"""Durable active-practice attempts, isolated from formal review scheduling."""
import hashlib
import json
import logging
import re
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import func, select
from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.i18n import language_instruction, user_locale
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.concept import Concept, ConceptLink
from app.models.material import Chapter, Material
from app.models.question import Question, WrongQuestion, ReviewSchedule
from app.models.session import StudySession
from app.ai.structured import IncompleteResponse
from app.services.background_runner import chapter_generation_runner
from app.services.chapter_quiz_ai import generate_quiz, grade_quiz
from app.services.anchor_case_service import build_anchor_case_quiz_snapshot
from app.services.chapter_source import chapter_source_text, looks_like_summary
from app.services.chapter_mastery_service import get_chapter_mastery
from app.services.folder_mindmap_service import (
    FOLDER_SEP,
    natural_sort_key,
    parse_material_folder_parts,
)
from app.services.learner_model_service import record_evidence
from app.services.learning_event_service import record_learning_event
from app.services.review_schedule_identity import ensure_review_schedule
from app.services.textbook_exercises import reading_source
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_now_db, to_utc_iso

LEASE_SECONDS = 180

logger = logging.getLogger(__name__)
_background_session_factory = None


def set_background_session_factory(factory) -> None:
    """Tests inject their isolated SQLite session factory for background generation."""
    global _background_session_factory
    _background_session_factory = factory


def _background_factory():
    if _background_session_factory is not None:
        return _background_session_factory
    from app.database import async_session_maker
    return async_session_maker


async def wait_generation_background_tasks(timeout: float = 30.0) -> None:
    """Test hook: wait for in-flight challenge/quiz generation tasks."""
    await chapter_generation_runner.drain(timeout)



def _next_review_at():
    """错题首次到期时间：次日 06:00（东八区），换算为 naive UTC。"""
    from zoneinfo import ZoneInfo
    from datetime import datetime, timedelta
    from app.utils.utc import to_db_utc
    cst = ZoneInfo("Asia/Shanghai")
    local_tomorrow = datetime.now(cst) + timedelta(days=1)
    next_six = local_tomorrow.replace(hour=6, minute=0, second=0, microsecond=0)
    return to_db_utc(next_six)


async def get_sibling_exam_reference(
    db,
    uid: int,
    material_id: int,
    *,
    max_materials: int = 2,
    max_chars: int = 1200,
    query_text: str = "",
) -> dict | None:
    """Find sibling exam materials and retrieve distilled playbooks + relevance-matched full items.

    Replaces naive head-only truncation so questions at the end of a long exam paper
    are still surfaced accurately when relevant to the current chapter.
    """
    from app.services.exam_distillation_service import retrieve_relevant_exam_context
    return await retrieve_relevant_exam_context(
        db,
        int(uid),
        int(material_id),
        query_text=query_text,
        max_chars=max_chars,
        max_files=max_materials,
    )


async def _select_representative_exercises(
    db,
    uid: int,
    material_id: int | None,
    chapter_id: int | None,
    exercises,
    *,
    limit: int = 12,
) -> list[dict]:
    """Select diverse, high-discrimination exercises across the FULL exercise set.

    Replaces the legacy ``exercises[:5]`` head truncation:
    - When Tier 0 ``QuestionSource`` + Tier 1 ``QuestionAnalysis(tier="tier1_scan")``
      rows exist, prioritizes ``novel_vs_sibling=True`` and diverse
      ``capability_tag`` / ``structural_signature`` items across the entire chapter
      (including tail items like Q9 or Q120) while excluding ``reserved`` and
      ``disputed`` items.
    - When Tier 1 hasn't run yet, performs deterministic structural diversity
      selection across ALL exercises so a condition-flipping exercise at the tail
      always wins over repetitive number-swap drills at the head.
    """
    from app.models.question_distillation import QuestionAnalysis, QuestionSource
    from app.services.targeted_practice_service import (
        DiversityCandidate,
        select_diverse_candidates,
    )

    def _norm_key(text: str) -> str:
        return re.sub(r"\s+", " ", str(text or "")).strip().casefold()

    raw_items: list[tuple[str, int | None]] = []
    for item in exercises or ():
        if isinstance(item, dict):
            prompt = str(item.get("question") or item.get("prompt") or "").strip()
            line = item.get("line")
        else:
            prompt = str(getattr(item, "prompt", None) or getattr(item, "question", "") or "").strip()
            line = getattr(item, "line", None)
        if prompt:
            raw_items.append((prompt, int(line) if line is not None else None))

    sources: list[QuestionSource] = []
    reserved_lines: set[int] = set()
    reserved_stems: set[str] = set()
    tier1_by_source: dict[int, QuestionAnalysis] = {}

    if db is not None and uid and (chapter_id is not None or material_id is not None):
        stmt = select(QuestionSource).where(
            QuestionSource.user_id == int(uid),
            QuestionSource.is_active.is_(True),
            QuestionSource.dispute_state != "disputed",
        )
        if chapter_id is not None:
            stmt = stmt.where(QuestionSource.chapter_id == int(chapter_id))
        else:
            stmt = stmt.where(QuestionSource.source_id == int(material_id))
        stmt = stmt.order_by(QuestionSource.line_no.asc(), QuestionSource.id.asc())
        all_sources = list((await db.scalars(stmt)).all())
        for src in all_sources:
            if src.usability_level == "reserved":
                if src.line_no is not None:
                    reserved_lines.add(int(src.line_no))
                reserved_stems.add(_norm_key(src.stem))
            else:
                sources.append(src)

        if sources:
            rev_by_id = {int(s.id): str(s.item_revision or "") for s in sources}
            t1_rows = list(
                (
                    await db.scalars(
                        select(QuestionAnalysis)
                        .where(
                            QuestionAnalysis.user_id == int(uid),
                            QuestionAnalysis.question_source_id.in_(list(rev_by_id.keys())),
                            QuestionAnalysis.tier == "tier1_scan",
                            QuestionAnalysis.status.notin_(("superseded", "disputed", "disabled")),
                        )
                        .order_by(QuestionAnalysis.updated_at.desc(), QuestionAnalysis.id.desc())
                    )
                ).all()
            )
            for row in t1_rows:
                sid = int(row.question_source_id)
                if sid not in tier1_by_source and str(row.item_revision or "") == rev_by_id.get(sid):
                    tier1_by_source[sid] = row

    source_by_stem: dict[str, QuestionSource] = {}
    source_by_line: dict[int, QuestionSource] = {}
    for src in sources:
        skey = _norm_key(src.stem)
        if skey and skey not in source_by_stem:
            source_by_stem[skey] = src
        if src.line_no is not None and int(src.line_no) not in source_by_line:
            source_by_line[int(src.line_no)] = src

    candidates: list[DiversityCandidate] = []
    matched_source_ids: set[int] = set()
    seen_stems: set[str] = set()

    for prompt, line in raw_items:
        skey = _norm_key(prompt)
        if not skey or skey in seen_stems:
            continue
        if skey in reserved_stems or (line is not None and line in reserved_lines):
            continue
        seen_stems.add(skey)
        matched_src = source_by_stem.get(skey)
        if matched_src is None and line is not None:
            cand_src = source_by_line.get(line)
            if cand_src is not None:
                matched_src = cand_src
        t1 = tier1_by_source.get(int(matched_src.id)) if matched_src is not None else None
        if matched_src is not None:
            matched_source_ids.add(int(matched_src.id))
        payload: dict = {"question": prompt, "line": line}
        if t1 is not None:
            if t1.capability_tag:
                payload["capability_tag"] = t1.capability_tag
            if t1.structural_signature:
                payload["structural_signature"] = t1.structural_signature
            payload["novel_vs_sibling"] = bool(t1.novel_vs_sibling)
        candidates.append(
            DiversityCandidate(
                index=len(candidates),
                payload=payload,
                text=(
                    f"{matched_src.shared_context or ''}\n{prompt}".strip()
                    if matched_src is not None
                    else prompt
                ),
                capability_tag=t1.capability_tag if t1 is not None else "",
                structural_signature=t1.structural_signature if t1 is not None else "",
                novel_vs_sibling=bool(t1.novel_vs_sibling) if t1 is not None else None,
                usability_level=str(matched_src.usability_level or "practice") if matched_src is not None else "practice",
            )
        )

    # Also surface active non-reserved QuestionSource items beyond legacy parser caps (e.g. Q81..Q120)
    for src in sources:
        if int(src.id) in matched_source_ids:
            continue
        prompt = str(src.stem or "").strip()
        skey = _norm_key(prompt)
        if not prompt or skey in seen_stems:
            continue
        seen_stems.add(skey)
        t1 = tier1_by_source.get(int(src.id))
        payload = {"question": prompt, "line": src.line_no}
        if t1 is not None:
            if t1.capability_tag:
                payload["capability_tag"] = t1.capability_tag
            if t1.structural_signature:
                payload["structural_signature"] = t1.structural_signature
            payload["novel_vs_sibling"] = bool(t1.novel_vs_sibling)
        candidates.append(
            DiversityCandidate(
                index=len(candidates),
                payload=payload,
                text=f"{src.shared_context or ''}\n{prompt}".strip(),
                capability_tag=t1.capability_tag if t1 is not None else "",
                structural_signature=t1.structural_signature if t1 is not None else "",
                novel_vs_sibling=bool(t1.novel_vs_sibling) if t1 is not None else None,
                usability_level=str(src.usability_level or "practice"),
            )
        )

    if not candidates:
        return []
    selected = select_diverse_candidates(candidates, target_goal="", limit=max(1, int(limit)))
    return [cand.payload for cand, _ in selected]


async def owned_chapter(db, uid, chapter_id):
    chapter = await db.scalar(select(Chapter).join(Material).where(
        Chapter.id == chapter_id, Material.user_id == uid).execution_options(populate_existing=True))
    if chapter is None:
        raise HTTPException(404, "Chapter not found")
    return chapter


async def owned_attempt(db, uid, row_id):
    row = await db.scalar(select(ChapterQuizAttempt).join(
        Chapter, Chapter.id == ChapterQuizAttempt.chapter_id).join(Material).where(
        ChapterQuizAttempt.id == row_id, ChapterQuizAttempt.user_id == uid, Material.user_id == uid)
        .execution_options(populate_existing=True))
    if row is None:
        raise HTTPException(404, "Quiz attempt not found")
    return row


async def serialize(db, uid, row):
    schedule = await db.scalar(select(ReviewSchedule).where(
        ReviewSchedule.user_id == uid, ReviewSchedule.item_type == "chapter",
        ReviewSchedule.item_id == row.chapter_id, ReviewSchedule.is_archived.is_(False),
        ReviewSchedule.status == "pending"))
    # Reference answers are disclosed only with a successful grade.
    questions = [{"index": q["index"], "question": q["question"]} for q in row.questions_json]
    return {
        "id": row.id, "attempt_id": row.attempt_id, "chapter_id": row.chapter_id,
        "study_session_id": row.study_session_id, "chapter_title": row.source_json.get("chapter_title"),
        "status": row.status, "questions": questions, "answers": row.answers_json,
        "result": row.grade_json, "score": row.score, "error_code": row.error_code,
        "wrong_question_ids": row.wrong_question_ids_json,
        "next_review_at": to_utc_iso(schedule.scheduled_date) if schedule and schedule.scheduled_date else None,
        "focus_concepts": (row.source_json.get("followup") or {}).get("focus_concepts", []),
        "created_at": to_utc_iso(row.created_at), "submitted_at": to_utc_iso(row.submitted_at) if row.submitted_at else None,
    }


def busy(row):
    return row.status in ("generating", "grading") and row.updated_at > utc_now_db() - timedelta(seconds=LEASE_SECONDS)


async def _provider(db, uid):
    language = language_instruction(await user_locale(db, uid))
    provider = await AIProviderFactory.create_provider(db=db, scenario="review", user_id=uid)
    try:
        # Release the lookup transaction before generation or grading.
        await db.commit()
    except BaseException:
        await close_provider_safely(provider)
        raise
    return provider, language


@asynccontextmanager
async def _quiz_provider(db, uid):
    provider, language = await _provider(db, uid)
    try:
        yield provider, language
    finally:
        await close_provider_safely(provider)


async def _failure(db, uid, row_id, token, status, error_code=None):
    await db.rollback()
    await lock_user_mutation(db, uid)
    row = await owned_attempt(db, uid, row_id)
    if row.lease_token == token:
        row.status = status
        row.error_code = error_code or ("generation_unavailable" if status == "generation_failed" else "grading_unavailable")
        row.lease_token = None
        row.updated_at = utc_now_db()
    await db.commit()
    return await serialize(db, uid, row)


async def _run_quiz_generation(row_id, uid, token, source):
    factory = _background_factory()
    try:
        async with factory() as bg:
            async with _quiz_provider(bg, uid) as (provider, language):
                questions = await generate_quiz(provider, source, language)
                model = str(getattr(provider, "model", type(provider).__name__))[:200]
            await lock_user_mutation(bg, uid)
            row = await owned_attempt(bg, uid, row_id)
            if row.lease_token == token:
                row.questions_json, row.status, row.lease_token = questions, "ready", None
                row.source_json = {**source, "generation_model": model}
                row.updated_at = utc_now_db()
            await bg.commit()
    except Exception as exc:
        logger.exception("chapter quiz generation failed for attempt %s", row_id)
        error_code = ("generation_ambiguous"
                      if isinstance(exc, (json.JSONDecodeError, IncompleteResponse))
                      else None)
        try:
            async with factory() as bg:
                await _failure(bg, uid, row_id, token, "generation_failed", error_code=error_code)
        except Exception:
            logger.exception(
                "chapter quiz failure persistence failed for attempt %s", row_id
            )


def _submit_quiz_generation(row_id, uid, token, source):
    chapter_generation_runner.submit(
        f"quiz:{row_id}",
        lambda: _run_quiz_generation(row_id, uid, token, source),
    )


async def start_quiz(db, uid, chapter_id, attempt_id, session_id=None):
    chapter = await owned_chapter(db, uid, chapter_id)
    existing_attempt = await db.scalar(select(ChapterQuizAttempt).where(
        ChapterQuizAttempt.user_id == uid, ChapterQuizAttempt.attempt_id == attempt_id,
    ))
    if existing_attempt is not None:
        if existing_attempt.chapter_id != chapter_id or existing_attempt.study_session_id != session_id:
            raise HTTPException(409, "Attempt ID is already bound to different practice")
        if existing_attempt.status not in ("generation_failed", "generating") or busy(existing_attempt):
            return await serialize(db, uid, existing_attempt)
    if ((not (chapter.content or "").strip() and chapter.content_status != "scanned")
            or looks_like_summary(chapter.content)):
        from app.services.chapter_prep_service import schedule_chapter_prefetch
        from app.services.material_service import MaterialService
        try:
            await schedule_chapter_prefetch(db, int(chapter.material_id), int(chapter.id), user_id=int(uid))
        except Exception:
            await db.rollback()
        try:
            await MaterialService(db).ensure_chapter_content(int(chapter.material_id), int(chapter.id), user_id=int(uid))
        except TimeoutError as exc:
            raise HTTPException(504, "章节正文提取超时，请稍后重试") from exc
        except (RuntimeError, OSError, ValueError) as exc:
            raise HTTPException(422, "章节正文提取失败，请检查原文件或稍后重试") from exc
    # Preparation commits separately; acquire the quiz mutation lock afterwards.
    await lock_user_mutation(db, uid)
    chapter = await owned_chapter(db, uid, chapter_id)
    if session_id is not None:
        session = await db.scalar(select(StudySession).where(
            StudySession.id == session_id, StudySession.user_id == uid, StudySession.chapter_id == chapter_id))
        if session is None:
            raise HTTPException(404, "Study session not found")
    row = await db.scalar(select(ChapterQuizAttempt).where(
        ChapterQuizAttempt.user_id == uid, ChapterQuizAttempt.attempt_id == attempt_id))
    if row:
        if row.chapter_id != chapter_id or row.study_session_id != session_id:
            raise HTTPException(409, "Attempt ID is already bound to different practice")
        if row.status not in ("generation_failed", "generating") or busy(row):
            return await serialize(db, uid, row)
    material = await db.get(Material, chapter.material_id)
    body = await chapter_source_text(db, material, chapter)
    sanitized_ocr = ((material.file_type or "").lower().lstrip(".") == "pdf"
                     and (chapter.content or "").startswith("[P.") and bool(body.strip()))
    partial_ocr = False
    if sanitized_ocr:
        from app.services.pdf_ocr_service import ocr_projection_status
        partial_ocr = ocr_projection_status(
            body, page_start=chapter.page_start or 1,
            page_end=chapter.page_end or chapter.page_start,
        ) != "extracted"
    from app.services.chapter_source import source_slice
    recovered_legacy = (looks_like_summary(chapter.content) and bool(body.strip())
                        and body == source_slice(material, chapter))
    if not body.strip() or (body != chapter.content and not sanitized_ocr and not recovered_legacy):
        if chapter.content_status == "scanned" or (chapter.content or "").startswith("[P."):
            raise HTTPException(422, "该章节缺少可用扫描页，请先执行视觉识别（OCR）后再生成测验")
        raise HTTPException(422, "Chapter has no source content for a quiz")
    body_hash = hashlib.sha256(body.encode()).hexdigest()
    if row:
        if row.source_json.get("source_hash") != body_hash:
            raise HTTPException(409, "章节正文已更新，请重新发起测验")
    else:
        if not (chapter.content or "").strip():
            if chapter.content_status == "scanned":
                raise HTTPException(422, "该章节为纯图片扫描页，请先执行视觉识别（OCR）后再生成测验")
            raise HTTPException(422, "Chapter has no source content for a quiz")
        concepts = (await db.execute(select(Concept.id, Concept.name).join(
            ConceptLink, ConceptLink.concept_id == Concept.id).where(
            Concept.user_id == uid, ConceptLink.user_id == uid,
            ConceptLink.target_type == "chapter", ConceptLink.target_id == chapter_id,
            Concept.review_status == "confirmed"))).all()
        from app.services.feedback_continuity import quiz_followup
        linked = [{"id": c.id, "name": c.name} for c in concepts]
        followup = await quiz_followup(db, uid, chapter, linked)
        exam_reference = await get_sibling_exam_reference(
            db, uid, chapter.material_id,
            max_chars=2400,
            query_text=f"{chapter.title}\n{body[:2000]}",
        )
        from app.services.anchor_case_service import build_anchor_case_quiz_snapshot
        anchor_case_snapshot = await build_anchor_case_quiz_snapshot(
            db, user_id=uid, chapter_id=chapter_id, allow_auto_create=True
        )
        from app.services.teaching_policy_service import resolve_spiral_pass_stage
        completed_passes = int(
            (
                await db.scalar(
                    select(func.count(ChapterQuizAttempt.id)).where(
                        ChapterQuizAttempt.user_id == uid,
                        ChapterQuizAttempt.chapter_id == chapter_id,
                        ChapterQuizAttempt.status == "completed",
                    )
                )
            )
            or 0
        )
        spiral_info = resolve_spiral_pass_stage(completed_passes)
        excerpt = body
        source_payload = {
            "chapter_id": chapter_id, "chapter_title": chapter.title, "content": excerpt,
            "source_hash": body_hash,
            "source_excerpt_only": (len(body) > len(excerpt) or chapter.content_status == "partial"
                                    or partial_ocr),
            "concepts": linked, "followup": followup,
            "completed_passes": completed_passes,
            "spiral_stage": spiral_info["stage"],
            "rubric_version": "chapter-quiz-v1",
        }
        from app.services.textbook_exercises import reading_source
        exercises, _ = await reading_source(db, uid, chapter.material_id, chapter_id)
        selected_exercises = await _select_representative_exercises(
            db, uid, chapter.material_id, chapter_id, exercises, limit=12,
        )
        if selected_exercises:
            source_payload["textbook_exercises"] = selected_exercises
        if exam_reference:
            source_payload["exam_reference"] = exam_reference
        from app.services.material_distillation_service import (
            content_hash as _distill_content_hash,
            format_chapter_distillation_for_prompt,
            get_verified_chapter_distillation,
        )
        distilled = await get_verified_chapter_distillation(
            db, uid, chapter_id, expected_source_hash=_distill_content_hash(body),
        )
        if distilled:
            source_payload["distillation_id"] = distilled["id"]
            source_payload["distilled_knowledge"] = format_chapter_distillation_for_prompt(distilled)
        if anchor_case_snapshot:
            source_payload["anchor_case"] = anchor_case_snapshot
        try:
            from app.services.learner_dna_distillation_service import (
                build_learner_dna_prompt_block,
                get_learner_dna,
            )
            dna_info = await get_learner_dna(db, uid)
            dna_independent = str(
                await build_learner_dna_prompt_block(db, uid, independent=True) or ""
            ).strip()[:700]
            dna_payload = (
                dna_info.get("dna")
                if isinstance(dna_info, dict) and isinstance(dna_info.get("dna"), dict)
                else {}
            )
            voice = (
                dna_payload.get("voice_and_boundaries")
                if isinstance(dna_payload.get("voice_and_boundaries"), dict)
                else {}
            )
            preferred_tone = str(voice.get("preferred_tone") or "").strip()[:180]
            avoid = [
                str(item).strip()[:80]
                for item in (voice.get("avoid") or [])[:5]
                if str(item).strip()
            ]
            mental_model_risks: list[str] = []
            for item in (dna_payload.get("mental_model_shifts") or [])[:4]:
                if not isinstance(item, dict):
                    continue
                habit = str(item.get("current_habit") or "").strip()[:160]
                if not habit:
                    continue
                scope = str(item.get("scope") or "").strip()[:80]
                mental_model_risks.append(f"{habit}（{scope}）" if scope else habit)
            learner_diagnostic_profile: dict = {}
            if dna_independent:
                learner_diagnostic_profile["independent_dna_block"] = dna_independent
            if mental_model_risks:
                learner_diagnostic_profile["mental_model_risks"] = mental_model_risks
            if preferred_tone:
                learner_diagnostic_profile["preferred_tone"] = preferred_tone
            if avoid:
                learner_diagnostic_profile["avoid"] = avoid
            if learner_diagnostic_profile:
                source_payload["learner_diagnostic_profile"] = learner_diagnostic_profile
        except Exception:
            pass
        row = ChapterQuizAttempt(user_id=uid, chapter_id=chapter_id, study_session_id=session_id,
            attempt_id=attempt_id, questions_json=[], answers_json={}, wrong_question_ids_json={},
            source_json=source_payload)
        db.add(row)
    row.status, row.error_code, row.lease_token, row.updated_at = "generating", None, str(uuid4()), utc_now_db()
    await db.flush()
    row_id, token, source = row.id, row.lease_token, dict(row.source_json)
    await db.commit()
    payload = await serialize(db, uid, row)
    await db.commit()
    _submit_quiz_generation(row_id, uid, token, source)
    return payload


def validate_answers(answers, *, complete=False):
    if any(key not in ("0", "1", "2") or not isinstance(value, str) or len(value) > 500 for key, value in answers.items()):
        raise HTTPException(422, "Answers must use indexes 0,1,2 and at most 500 characters")
    if complete and (set(answers) != {"0", "1", "2"} or any(not v.strip() for v in answers.values())):
        raise HTTPException(422, "Answer all three questions")
    return dict(answers)


async def save_answers(db, uid, row_id, answers):
    answers = validate_answers(answers)
    await lock_user_mutation(db, uid)
    row = await owned_attempt(db, uid, row_id)
    if row.status != "ready":
        if row.answers_json != answers:
            raise HTTPException(409, "Submitted answers are fixed for this attempt")
    else:
        row.answers_json = answers
        row.updated_at = utc_now_db()
    await db.flush()
    return await serialize(db, uid, row)


async def submit_quiz(db, uid, row_id, answers):
    answers = validate_answers(answers, complete=True)
    await lock_user_mutation(db, uid)
    row = await owned_attempt(db, uid, row_id)
    if row.status in ("grading", "grading_failed", "completed"):
        if row.answers_json != answers:
            raise HTTPException(409, "Same attempt cannot submit different answers")
        if row.status == "completed" or busy(row):
            return await serialize(db, uid, row)
    elif row.status != "ready":
        raise HTTPException(409, "Quiz questions are not ready")
    row.answers_json, row.status, row.error_code = answers, "grading", None
    row.lease_token, row.updated_at = str(uuid4()), utc_now_db()
    token, source, questions = row.lease_token, dict(row.source_json), list(row.questions_json)
    await db.commit()  # Preserve the actual answers even if the model fails.
    try:
        async with _quiz_provider(db, uid) as (provider, language):
            grade = await grade_quiz(provider, source, questions, answers, language)
            model = str(getattr(provider, "model", type(provider).__name__))[:200]
    except Exception:
        return await _failure(db, uid, row_id, token, "grading_failed")
    await lock_user_mutation(db, uid)
    row = await owned_attempt(db, uid, row_id)
    if row.lease_token != token:
        return await serialize(db, uid, row)
    # The model supplies both the short-answer key and the grade. Retain its
    # per-item feedback for follow-up, without scoring the learner's concepts.
    assessment = {"assessment_source": "chapter_quiz_ai", "hint_exposure": "unknown",
                  "verification": "unverified"}
    await record_learning_event(db, uid, "practice.answered", source="chapter_quiz",
        chapter_id=row.chapter_id, session_id=str(row.study_session_id) if row.study_session_id else None,
        dedupe_key=f"chapter-quiz:{row.attempt_id}",
        payload={**assessment, "quiz_attempt_id": row.id, "attempt_id": row.attempt_id, "score": grade["score"],
                 "items": grade["items"], "model": model, "rubric_version": source["rubric_version"]})
    progress = await get_chapter_mastery(db, uid, row.chapter_id)
    from app.services.feedback_continuity import quiz_comparison
    grade["comparison"] = quiz_comparison(source, grade, model)
    grade.update({**assessment, "mastery_before": None, "mastery_after": None,
                  "mastery_reason": "ai_feedback_only", "mastery": progress,
                  "progress_before": progress, "progress_after": progress,
                  "chapter_title": source["chapter_title"],
                  "next_steps": [{"index": i["index"], "concept_id": i.get("concept_id"),
                                  "question": i["question"], "reference_answer": i["reference_answer"]}
                                 for i in grade["items"] if i["verdict"] != "correct"]})
    row.grade_json, row.score, row.status = grade, grade["score"], "completed"
    row.source_json = {**source, "grading_model": model}
    row.submitted_at, row.updated_at, row.lease_token = utc_now_db(), utc_now_db(), None
    
    # 自动落错题：verdict != correct 的题目写入 WrongQuestion + ReviewSchedule
    mapping = dict(row.wrong_question_ids_json)
    for item in grade["items"]:
        if item.get("verdict") != "correct":
            await _persist_wrong_item(db, uid, row, item, mapping)
    row.wrong_question_ids_json = mapping
    
    await db.commit()
    result = await serialize(db, uid, row)
    try:
        from app.services.learner_dna_distillation_service import maybe_queue_learner_dna_distillation
        queued_dna = await maybe_queue_learner_dna_distillation(db, uid, reason="chapter_quiz")
        if queued_dna:
            await db.commit()
    except Exception:
        try:
            await db.rollback()
        except Exception:
            pass
    return result


async def _persist_wrong_item(db, uid, row, item, mapping):
    """把一道错题落成 WrongQuestion + ReviewSchedule，并回填映射。

    幂等：同一 attempt 里同一 index 只会落一条（靠 row.wrong_question_ids_json）。"""
    index = item["index"]
    if str(index) in mapping:
        return
    question = Question(user_id=uid, chapter_id=row.chapter_id, question_type="short_answer",
        content=item["question"], answer=item["reference_answer"], explanation=item["explanation"])
    db.add(question)
    await db.flush()
    concept_id = await db.scalar(select(Concept.id).where(Concept.id == item.get("concept_id"), Concept.user_id == uid)) if item.get("concept_id") else None
    next_review_at = _next_review_at()
    wrong = WrongQuestion(user_id=uid, question_id=question.id, first_wrong_at=utc_now_db(),
        last_wrong_at=utc_now_db(), wrong_count=1, mastery_status="not_mastered",
        next_review_at=next_review_at, concept_id=concept_id)
    db.add(wrong)
    await db.flush()
    await ensure_review_schedule(db, user_id=uid, item_type="question", item_id=wrong.id,
        scheduled_date=next_review_at, interval_days=1, ease_factor=250, repetitions=0, status="pending")
    mapping[str(index)] = wrong.id


async def add_wrong_answers(db, uid, row_id, indexes):
    await lock_user_mutation(db, uid)
    row = await owned_attempt(db, uid, row_id)
    if row.status != "completed":
        raise HTTPException(409, "Complete grading before adding mistakes")
    if any(i not in (0, 1, 2) for i in indexes):
        raise HTTPException(422, "Invalid question index")
    mapping = dict(row.wrong_question_ids_json)
    items = {i["index"]: i for i in row.grade_json["items"]}
    for index in sorted(set(indexes)):
        item = items[index]
        if item["verdict"] == "correct":
            raise HTTPException(422, "Only partial or incorrect answers can be added")
        if str(index) in mapping:
            continue
        question = Question(user_id=uid, chapter_id=row.chapter_id, question_type="short_answer",
            content=item["question"], answer=item["reference_answer"], explanation=item["explanation"])
        db.add(question)
        await db.flush()
        # Explicit user action creates the wrong-book entry, never alters chapter due.
        concept_id = await db.scalar(select(Concept.id).where(Concept.id == item.get("concept_id"), Concept.user_id == uid)) if item.get("concept_id") else None
        wrong = WrongQuestion(user_id=uid, question_id=question.id, first_wrong_at=utc_now_db(),
            last_wrong_at=utc_now_db(), wrong_count=1, mastery_status="not_mastered",
            next_review_at=utc_now_db() + timedelta(days=1), concept_id=concept_id,
            tags_source="auto")
        db.add(wrong)
        await db.flush()
        from app.services.review_auto_tag_service import schedule_wrong_question_auto_tag
        schedule_wrong_question_auto_tag(int(wrong.id), int(uid))
        await ensure_review_schedule(db, user_id=uid, item_type="question", item_id=wrong.id,
            scheduled_date=wrong.next_review_at, interval_days=1, ease_factor=250, repetitions=0, status="pending")
        mapping[str(index)] = wrong.id
    row.wrong_question_ids_json = mapping
    await db.flush()
    result = await serialize(db, uid, row)
    try:
        from app.services.learner_dna_distillation_service import maybe_queue_learner_dna_distillation
        async with db.begin_nested():
            await maybe_queue_learner_dna_distillation(db, uid, reason="wrong_question")
    except Exception:
        pass
    return result
