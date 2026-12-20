"""Durable active-practice attempts, isolated from formal review scheduling."""
import hashlib
import json
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import select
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
) -> dict | None:
    """Find up to ``max_materials`` sibling ``doc_role == 'exam'`` materials in the same folder.

    Returns a bounded excerpt (<= ``max_chars``) used as optional style & difficulty
    calibration when generating chapter quizzes, or ``None`` if no sibling exams exist.
    """
    material = await db.scalar(
        select(Material).where(Material.id == int(material_id), Material.user_id == int(uid))
    )
    if material is None:
        return None
    folder_path, _leaf, _display = parse_material_folder_parts(material.title)
    if not folder_path:
        return None

    candidates = list(
        (
            await db.scalars(
                select(Material).where(
                    Material.user_id == int(uid),
                    Material.id != int(material_id),
                    Material.doc_role == "exam",
                )
            )
        ).all()
    )
    if not candidates:
        return None

    prefix = folder_path + FOLDER_SEP
    same_dir: list[tuple[str, Material]] = []
    sub_dir: list[tuple[str, Material]] = []
    for cand in candidates:
        if not (cand.content or "").strip():
            continue
        cand_folder, _cleaf, cand_display = parse_material_folder_parts(cand.title)
        if cand_folder == folder_path:
            same_dir.append((cand_display, cand))
        elif cand_folder.startswith(prefix):
            sub_dir.append((cand_display, cand))

    same_dir.sort(key=lambda item: (natural_sort_key(item[0]), int(item[1].id)))
    sub_dir.sort(key=lambda item: (natural_sort_key(item[0]), int(item[1].id)))
    selected = (same_dir + sub_dir)[:max_materials]
    if not selected:
        return None

    sep = "\n\n"
    per_doc_budget = max(120, (max_chars - len(sep) * (len(selected) - 1)) // len(selected))
    chunks: list[str] = []
    titles: list[str] = []
    for display_name, cand in selected:
        titles.append(display_name)
        header = f"[{display_name}]\n"
        body_budget = max(40, per_doc_budget - len(header))
        snippet = (cand.content or "").strip()[:body_budget]
        chunks.append(header + snippet)

    excerpt = sep.join(chunks)[:max_chars]
    return {
        "folder_path": folder_path,
        "titles": titles,
        "excerpt": excerpt,
    }


async def get_sibling_exam_reference(
    db,
    uid: int,
    material_id: int,
    *,
    max_materials: int = 2,
    max_chars: int = 1200,
) -> dict | None:
    """Find up to ``max_materials`` sibling ``doc_role == 'exam'`` materials in the same folder.

    Returns a bounded excerpt (<= ``max_chars``) used as optional style & difficulty
    calibration when generating chapter quizzes, or ``None`` if no sibling exams exist.
    """
    material = await db.scalar(
        select(Material).where(Material.id == int(material_id), Material.user_id == int(uid))
    )
    if material is None:
        return None
    folder_path, _leaf, _display = parse_material_folder_parts(material.title)
    if not folder_path:
        return None

    candidates = list(
        (
            await db.scalars(
                select(Material).where(
                    Material.user_id == int(uid),
                    Material.id != int(material_id),
                    Material.doc_role == "exam",
                )
            )
        ).all()
    )
    if not candidates:
        return None

    prefix = folder_path + FOLDER_SEP
    same_dir: list[tuple[str, Material]] = []
    sub_dir: list[tuple[str, Material]] = []
    from app.services.doc_role_service import effective_role

    for cand in candidates:
        if not (cand.content or "").strip() or effective_role(cand) != "exam":
            continue
        cand_folder, _cleaf, cand_display = parse_material_folder_parts(cand.title)
        if cand_folder == folder_path:
            same_dir.append((cand_display, cand))
        elif cand_folder.startswith(prefix):
            sub_dir.append((cand_display, cand))

    same_dir.sort(key=lambda item: (natural_sort_key(item[0]), int(item[1].id)))
    sub_dir.sort(key=lambda item: (natural_sort_key(item[0]), int(item[1].id)))
    selected = (same_dir + sub_dir)[:max_materials]
    if not selected:
        return None

    sep = "\n\n"
    per_doc_budget = max(120, (max_chars - len(sep) * (len(selected) - 1)) // len(selected))
    chunks: list[str] = []
    titles: list[str] = []
    for display_name, cand in selected:
        titles.append(display_name)
        header = f"[{display_name}]\n"
        body_budget = max(40, per_doc_budget - len(header))
        snippet = (cand.content or "").strip()[:body_budget]
        chunks.append(header + snippet)

    excerpt = sep.join(chunks)[:max_chars]
    return {
        "folder_path": folder_path,
        "titles": titles,
        "excerpt": excerpt,
    }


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
        exam_reference = await get_sibling_exam_reference(db, uid, chapter.material_id)
        excerpt = body[:16000]
        source_payload = {
            "chapter_id": chapter_id, "chapter_title": chapter.title, "content": excerpt,
            "source_hash": body_hash,
            "source_excerpt_only": (len(body) > len(excerpt) or chapter.content_status == "partial"
                                    or partial_ocr),
            "concepts": linked, "followup": followup,
            "rubric_version": "chapter-quiz-v1",
        }
        if exam_reference:
            source_payload["exam_reference"] = exam_reference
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
    return await serialize(db, uid, row)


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
    return await serialize(db, uid, row)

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
