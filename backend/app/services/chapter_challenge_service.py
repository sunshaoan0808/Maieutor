"""Five-question interactive chapter challenge using the existing quiz attempt table."""
import hashlib
import json
import logging
import random
import re
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.ai.factory import AIProviderFactory
from app.i18n import language_instruction, user_locale
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.concept import Concept, ConceptLink
from app.models.material import Chapter, Material
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.session import StudySession
from app.services.background_runner import chapter_generation_runner
from app.services.chapter_challenge_ai import generate_challenge, is_outline_only_content
from app.services.chapter_mastery_service import get_chapter_mastery
from app.services.chapter_quiz_service import _next_review_at, owned_chapter
from app.services.chapter_text import resolve_chapter_text
from app.services.learner_model_service import record_evidence
from app.services.learning_event_service import record_learning_event
from app.services.review_schedule_identity import ensure_review_schedule
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db

LEASE_SECONDS = 180
RUBRIC_VERSION = "chapter-challenge-v1"
OUTLINE_ONLY_DETAIL = "本章只有目录或提纲，缺少正文，暂时无法生成有效的挑战题。"
TOTAL_QUESTIONS = 5
SOURCE_EXCERPT_CHARS = 60_000
CONFIDENCE_LEVELS = ("certain", "unsure", "guess")
HIGH_CONFIDENCE_REVIEW_DELAY = timedelta(minutes=30)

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


def _normalize_confidence(value):
    if value is None:
        return None
    if value not in CONFIDENCE_LEVELS:
        raise HTTPException(422, "Confidence must be certain, unsure, or guess")
    return value


def busy(row):
    return (
        row.status == "generating"
        and row.updated_at > utc_now_db() - timedelta(seconds=LEASE_SECONDS)
    )


async def owned_challenge(db, uid, challenge_id):
    row = await db.scalar(
        select(ChapterQuizAttempt)
        .join(Chapter, Chapter.id == ChapterQuizAttempt.chapter_id)
        .join(Material)
        .where(
            ChapterQuizAttempt.id == challenge_id,
            ChapterQuizAttempt.user_id == uid,
            Material.user_id == uid,
        )
        .execution_options(populate_existing=True)
    )
    if row is None or (row.source_json or {}).get("mode") != "challenge":
        raise HTTPException(404, "Challenge not found")
    return row


async def resolve_chapter_source(db, chapter) -> tuple[str, bool]:
    """Return usable chapter body text, falling back to the material body.

    A ``chapters.content`` value can be a long table of contents instead of the
    chapter body. In that case the real prose is resolved from the material.
    """
    own = (chapter.content or "").strip()
    if own and not is_outline_only_content(own):
        return own, False
    material_content = await db.scalar(
        select(Material.content).where(Material.id == chapter.material_id)
    )
    if not (material_content or "").strip():
        return own, False
    text, derived = resolve_chapter_text(
        material_content, chapter, force_material=True
    )
    text = (text or "").strip()
    return (text, derived) if text else (own, False)


def _source_candidate(row, chapter_source: str) -> str:
    stored = (row.source_json or {}).get("content")
    if isinstance(stored, str) and stored.strip():
        return stored.strip()
    return chapter_source


async def _provider(db, uid):
    provider = await AIProviderFactory.create_provider(db=db, scenario="review", user_id=uid)
    language = language_instruction(await user_locale(db, uid))
    await db.commit()
    return provider, language


async def _chapter_schedule(db, uid, chapter_id):
    return await db.scalar(
        select(ReviewSchedule).where(
            ReviewSchedule.user_id == uid,
            ReviewSchedule.item_type == "chapter",
            ReviewSchedule.item_id == chapter_id,
            ReviewSchedule.is_archived.is_(False),
            ReviewSchedule.status == "pending",
        )
    )


def _prepare_question(question: dict, attempt_id: str) -> dict:
    index = question["index"]
    kind = question["type"]
    prompt = question["prompt"]
    row = {
        "index": index,
        "type": kind,
        "prompt": prompt,
        "question": prompt,
        "hint": question["hint"],
        "explanation": question["explanation"],
        "source_quote": question["source_quote"],
        "source_quote_type": question.get("source_quote_type", "verbatim"),
        "concept_id": question.get("concept_id"),
    }
    rng = random.Random(f"{attempt_id}:{index}")

    if kind == "single_choice":
        options = list(question["options"])
        row.update(
            payload={"options": options},
            correct_index=question["correct_index"],
            reference_answer=options[question["correct_index"]],
        )
    elif kind == "fill_blank":
        accepted = list(question["accepted_answers"])
        row.update(
            payload={"sentence": question["sentence"]},
            accepted_answers=accepted,
            reference_answer=accepted[0],
        )
    elif kind == "ordering":
        steps = list(question["steps"])
        display = list(steps)
        rng.shuffle(display)
        correct_order = [display.index(step) for step in steps]
        if correct_order == list(range(len(steps))):
            display[0], display[1] = display[1], display[0]
            correct_order = [display.index(step) for step in steps]
        row.update(
            payload={"items": display},
            correct_order=correct_order,
            reference_answer=" \u2192 ".join(steps),
        )
    elif kind == "matching":
        pairs = list(question["pairs"])
        left = [pair["left"] for pair in pairs]
        right_values = [pair["right"] for pair in pairs]
        display = list(right_values)
        rng.shuffle(display)
        if all(display[i] == right_values[i] for i in range(len(right_values))):
            display = display[1:] + display[:1]
        positions = {value: pos for pos, value in enumerate(display)}
        correct_map = {str(i): positions[pair["right"]] for i, pair in enumerate(pairs)}
        row.update(
            payload={"left": left, "right": display},
            correct_map=correct_map,
            reference_answer="; ".join(
                f"{pair['left']} \u2192 {pair['right']}" for pair in pairs
            ),
        )
    elif kind == "spot_error":
        sentences = list(question["sentences"])
        row.update(
            payload={"sentences": sentences},
            wrong_index=question["wrong_index"],
            reference_answer=sentences[question["wrong_index"]],
        )
    return row


def _prepare_questions(questions: list[dict], attempt_id: str) -> list[dict]:
    return [
        _prepare_question(question, attempt_id)
        for question in sorted(questions, key=lambda item: item["index"])
    ]


def _retry_result(index: int, record: dict, question: dict) -> dict:
    return {
        "index": index,
        "attempts": int(record.get("attempts") or 1),
        "completed": False,
        "correct": None,
        "score": None,
        "hint": question.get("hint"),
        "user_answer": None,
        "reference_answer": None,
        "explanation": None,
        "source_quote": None,
        "concept_id": None,
        "wrong_question_id": None,
        "self_reported_unknown": False,
        "confidence": record.get("confidence"),
        "self_explanation": record.get("self_explanation"),
    }


def _result_from_record(index: int, record: dict, question: dict) -> dict:
    if not record.get("completed"):
        return _retry_result(index, record, question)
    return {
        "index": index,
        "attempts": int(record.get("attempts") or 1),
        "completed": True,
        "correct": bool(record.get("correct")),
        "score": record.get("score"),
        "hint": question.get("hint"),
        "user_answer": record.get("user_answer"),
        "reference_answer": question.get("reference_answer"),
        "explanation": question.get("explanation"),
        "source_quote": question.get("source_quote"),
        "source_quote_type": question.get("source_quote_type", "verbatim"),
        "concept_id": question.get("concept_id"),
        "wrong_question_id": record.get("wrong_question_id"),
        "self_reported_unknown": bool(record.get("self_reported_unknown")),
        "confidence": record.get("confidence"),
        "self_explanation": record.get("self_explanation"),
    }


def _question_display(row, question: dict, record: dict | None) -> dict:
    state = "unanswered"
    attempts = 0
    if record:
        attempts = int(record.get("attempts") or 0)
        state = "completed" if record.get("completed") else "retry"
    return {
        "index": question["index"],
        "type": question["type"],
        "prompt": question["prompt"],
        "payload": question.get("payload") or {},
        "state": state,
        "attempts": attempts,
    }


async def serialize_challenge(db, uid, row):
    records = row.answers_json or {}
    questions_data = sorted(row.questions_json or [], key=lambda item: item["index"])
    show_questions = row.status in ("ready", "completed")
    questions = []
    if show_questions:
        for question in questions_data:
            record = records.get(str(question["index"]))
            questions.append(_question_display(row, question, record))
    results = []
    for question in questions_data:
        record = records.get(str(question["index"]))
        if record:
            results.append(_result_from_record(question["index"], record, question))
    answered = sum(1 for result in results if result["completed"])
    summary = None
    if row.status == "completed":
        summary = (row.grade_json or {}).get("summary")
    return {
        "id": row.id,
        "attempt_id": row.attempt_id,
        "chapter_id": row.chapter_id,
        "chapter_title": (row.source_json or {}).get("chapter_title"),
        "study_session_id": row.study_session_id,
        "status": row.status,
        "error_code": row.error_code,
        "questions": questions,
        "results": results,
        "progress": {"answered": answered, "total": TOTAL_QUESTIONS},
        "summary": summary,
    }


async def _failure(db, uid, row_id, token, status):
    await db.rollback()
    await lock_user_mutation(db, uid)
    row = await owned_challenge(db, uid, row_id)
    if row.lease_token == token:
        row.status = status
        row.error_code = "generation_unavailable"
        row.lease_token = None
        row.updated_at = utc_now_db()
    await db.commit()
    return await serialize_challenge(db, uid, row)


async def _run_challenge_generation(row_id, uid, token, source):
    factory = _background_factory()
    try:
        async with factory() as bg:
            provider, language = await _provider(bg, uid)
            questions = await generate_challenge(provider, source, language)
            model = str(getattr(provider, "model", type(provider).__name__))[:200]
            await lock_user_mutation(bg, uid)
            row = await owned_challenge(bg, uid, row_id)
            if row.lease_token == token:
                row.questions_json = _prepare_questions(questions, row.attempt_id)
                row.status = "ready"
                row.lease_token = None
                row.source_json = {**source, "generation_model": model}
                row.updated_at = utc_now_db()
            await bg.commit()
    except Exception:
        logger.exception("chapter challenge generation failed for attempt %s", row_id)
        try:
            async with factory() as bg:
                await _failure(bg, uid, row_id, token, "generation_failed")
        except Exception:
            logger.exception(
                "chapter challenge failure persistence failed for attempt %s", row_id
            )


def _submit_challenge_generation(row_id, uid, token, source):
    chapter_generation_runner.submit(
        f"challenge:{row_id}",
        lambda: _run_challenge_generation(row_id, uid, token, source),
    )


async def start_challenge(db, uid, chapter_id, attempt_id, session_id=None):
    chapter = await owned_chapter(db, uid, chapter_id)
    existing = await db.scalar(
        select(ChapterQuizAttempt).where(
            ChapterQuizAttempt.user_id == uid,
            ChapterQuizAttempt.attempt_id == attempt_id,
        )
    )
    if existing is not None:
        if (
            (existing.source_json or {}).get("mode") != "challenge"
            or existing.chapter_id != chapter_id
            or existing.study_session_id != session_id
        ):
            raise HTTPException(409, "Attempt ID is already bound to different practice")
        if existing.status not in ("generation_failed", "generating") or busy(existing):
            return await serialize_challenge(db, uid, existing)

    if not (chapter.content or "").strip() and chapter.content_status != "scanned":
        from app.services.chapter_prep_service import schedule_chapter_prefetch
        from app.services.material_service import MaterialService

        try:
            await schedule_chapter_prefetch(
                db, int(chapter.material_id), int(chapter.id), user_id=int(uid)
            )
        except Exception:
            await db.rollback()
        try:
            await MaterialService(db).ensure_chapter_content(
                int(chapter.material_id), int(chapter.id), user_id=int(uid)
            )
        except TimeoutError as exc:
            raise HTTPException(504, "Chapter content extraction timed out") from exc
        except (RuntimeError, OSError, ValueError) as exc:
            raise HTTPException(422, "Chapter content extraction failed") from exc

    await lock_user_mutation(db, uid)
    chapter = await owned_chapter(db, uid, chapter_id)
    source_text, source_from_material = await resolve_chapter_source(db, chapter)
    if source_text and is_outline_only_content(source_text):
        raise HTTPException(422, OUTLINE_ONLY_DETAIL)
    if session_id is not None:
        session = await db.scalar(
            select(StudySession).where(
                StudySession.id == session_id,
                StudySession.user_id == uid,
                StudySession.chapter_id == chapter_id,
            )
        )
        if session is None:
            raise HTTPException(404, "Study session not found")

    row = await db.scalar(
        select(ChapterQuizAttempt).where(
            ChapterQuizAttempt.user_id == uid,
            ChapterQuizAttempt.attempt_id == attempt_id,
        )
    )
    if row:
        if (
            (row.source_json or {}).get("mode") != "challenge"
            or row.chapter_id != chapter_id
            or row.study_session_id != session_id
        ):
            raise HTTPException(409, "Attempt ID is already bound to different practice")
        if row.status not in ("generation_failed", "generating") or busy(row):
            return await serialize_challenge(db, uid, row)
    else:
        if not source_text:
            if chapter.content_status == "scanned":
                raise HTTPException(422, "Scanned chapter needs OCR before a challenge")
            raise HTTPException(422, "Chapter has no source content for a challenge")
        concepts = (
            await db.execute(
                select(Concept.id, Concept.name)
                .join(ConceptLink, ConceptLink.concept_id == Concept.id)
                .where(
                    Concept.user_id == uid,
                    ConceptLink.user_id == uid,
                    ConceptLink.target_type == "chapter",
                    ConceptLink.target_id == chapter_id,
                    Concept.review_status == "confirmed",
                )
            )
        ).all()
        from app.services.feedback_continuity import quiz_followup

        linked = [{"id": concept.id, "name": concept.name} for concept in concepts]
        followup = await quiz_followup(db, uid, chapter, linked)
        excerpt = source_text[:SOURCE_EXCERPT_CHARS]
        source_payload = {
            "mode": "challenge",
            "chapter_id": chapter_id,
            "chapter_title": chapter.title,
            "content": excerpt,
            "source_hash": hashlib.sha256(source_text.encode()).hexdigest(),
            "source_excerpt_only": len(source_text) > len(excerpt),
            "source_from_material": source_from_material,
            "concepts": linked,
            "followup": followup,
            "rubric_version": RUBRIC_VERSION,
        }
        row = ChapterQuizAttempt(
            user_id=uid,
            chapter_id=chapter_id,
            study_session_id=session_id,
            attempt_id=attempt_id,
            questions_json=[],
            answers_json={},
            wrong_question_ids_json={},
            source_json=source_payload,
        )
        db.add(row)

    assert row is not None
    existing_source = dict(row.source_json or {})
    stored_content = existing_source.get("content")
    if not (
        isinstance(stored_content, str) and stored_content.strip()
    ) or is_outline_only_content(stored_content):
        excerpt = source_text[:SOURCE_EXCERPT_CHARS]
        existing_source.update(
            content=excerpt,
            source_hash=hashlib.sha256(source_text.encode()).hexdigest(),
            source_excerpt_only=len(source_text) > len(excerpt),
            source_from_material=source_from_material,
        )
        row.source_json = existing_source

    row.status = "generating"
    row.error_code = None
    row.lease_token = str(uuid4())
    row.updated_at = utc_now_db()
    await db.flush()
    row_id, token, source = row.id, row.lease_token, dict(row.source_json)
    await db.commit()

    payload = await serialize_challenge(db, uid, row)
    await db.commit()
    _submit_challenge_generation(row_id, uid, token, source)
    return payload


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _parse_answer(question: dict, answer: str):
    kind = question["type"]
    if kind == "single_choice":
        try:
            value = int(answer.strip())
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Answer must be an option index") from exc
        count = len((question.get("payload") or {}).get("options") or [])
        if not 0 <= value < count:
            raise HTTPException(422, "Answer option index is out of range")
        return value
    if kind == "fill_blank":
        if not answer.strip():
            raise HTTPException(422, "Answer must not be empty")
        return _normalize_text(answer)
    if kind == "ordering":
        try:
            value = json.loads(answer)
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Answer must be a JSON array of indexes") from exc
        count = len((question.get("payload") or {}).get("items") or [])
        if (
            not isinstance(value, list)
            or any(isinstance(item, bool) or not isinstance(item, int) for item in value)
            or sorted(value) != list(range(count))
        ):
            raise HTTPException(422, "Answer must be a permutation of item indexes")
        return value
    if kind == "matching":
        try:
            value = json.loads(answer)
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Answer must be a JSON object") from exc
        payload = question.get("payload") or {}
        left = payload.get("left") or []
        right = payload.get("right") or []
        keys = {str(i) for i in range(len(left))}
        if not isinstance(value, dict) or set(value.keys()) != keys:
            raise HTTPException(422, "Answer must map every left item")
        values = []
        for key in sorted(keys, key=int):
            target = value[key]
            if isinstance(target, bool) or not isinstance(target, int):
                raise HTTPException(422, "Answer values must be right indexes")
            if not 0 <= target < len(right):
                raise HTTPException(422, "Answer right index is out of range")
            values.append(target)
        if sorted(values) != list(range(len(right))):
            raise HTTPException(422, "Answer must use each right item once")
        return {key: value[key] for key in keys}
    if kind == "spot_error":
        try:
            value = int(answer.strip())
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Answer must be a sentence index") from exc
        count = len((question.get("payload") or {}).get("sentences") or [])
        if not 0 <= value < count:
            raise HTTPException(422, "Answer sentence index is out of range")
        return value
    raise HTTPException(422, "Unsupported question type")


def _is_correct(question: dict, parsed, answer: str) -> bool:
    kind = question["type"]
    if kind == "single_choice":
        return parsed == question["correct_index"]
    if kind == "fill_blank":
        accepted = {
            _normalize_text(candidate)
            for candidate in (question.get("accepted_answers") or [])
        }
        return _normalize_text(answer) in accepted
    if kind == "ordering":
        return list(parsed) == list(question["correct_order"])
    if kind == "matching":
        return {str(key): value for key, value in parsed.items()} == {
            str(key): value for key, value in (question.get("correct_map") or {}).items()
        }
    if kind == "spot_error":
        return parsed == question["wrong_index"]
    return False


async def _ensure_wrong_question(
    db, uid, row, question_data, concept_id=None, existing_id=None, confidence=None
):
    confidence = _normalize_confidence(confidence)
    if existing_id is not None:
        wrong = await db.get(WrongQuestion, int(existing_id))
        if wrong is not None and int(wrong.user_id) == int(uid):
            if confidence and not wrong.answer_confidence:
                wrong.answer_confidence = confidence
            return wrong, True
        # Older challenge records stored Question.id rather than WrongQuestion.id.
        wrong = await db.scalar(
            select(WrongQuestion)
            .join(Question, Question.id == WrongQuestion.question_id)
            .where(WrongQuestion.user_id == uid, Question.id == int(existing_id))
        )
        if wrong is not None:
            if confidence and not wrong.answer_confidence:
                wrong.answer_confidence = confidence
            return wrong, True
    options = (
        (question_data.get("payload") or {}).get("options")
        if question_data["type"] == "single_choice"
        else None
    )
    question = Question(
        user_id=uid,
        chapter_id=row.chapter_id,
        question_type=question_data["type"],
        content=question_data["prompt"],
        options=options,
        answer=question_data.get("reference_answer"),
        explanation=question_data.get("explanation"),
    )
    db.add(question)
    await db.flush()
    concept_id = (
        await db.scalar(
            select(Concept.id).where(
                Concept.id == concept_id,
                Concept.user_id == uid,
            )
        )
        if concept_id is not None
        else None
    )
    next_review_at = (
        utc_now_db() + HIGH_CONFIDENCE_REVIEW_DELAY
        if confidence == "certain"
        else _next_review_at()
    )
    wrong = WrongQuestion(
        user_id=uid,
        question_id=question.id,
        first_wrong_at=utc_now_db(),
        last_wrong_at=utc_now_db(),
        wrong_count=1,
        mastery_status="not_mastered",
        next_review_at=next_review_at,
        concept_id=concept_id,
        answer_confidence=confidence,
    )
    db.add(wrong)
    await db.flush()
    from app.services.review_auto_tag_service import schedule_wrong_question_auto_tag

    schedule_wrong_question_auto_tag(int(wrong.id), int(uid))
    await ensure_review_schedule(
        db,
        user_id=uid,
        item_type="question",
        item_id=wrong.id,
        scheduled_date=next_review_at,
        interval_days=1,
        ease_factor=250,
        repetitions=0,
        status="pending",
    )
    return wrong, False


async def _finalize(db, uid, row):
    questions = {
        question["index"]: question
        for question in sorted(row.questions_json or [], key=lambda item: item["index"])
    }
    records = dict(row.answers_json or {})
    results = [
        _result_from_record(index, records[str(index)], questions[index])
        for index in range(TOTAL_QUESTIONS)
    ]
    score = round(sum(float(result.get("score") or 0) for result in results) / TOTAL_QUESTIONS, 1)
    correct_count = sum(1 for result in results if result["correct"])
    before = await get_chapter_mastery(db, uid, row.chapter_id)
    source = dict(row.source_json or {})
    model = source.get("generation_model")
    event = await record_learning_event(
        db,
        uid,
        "practice.answered",
        source="chapter_quiz",
        chapter_id=row.chapter_id,
        session_id=str(row.study_session_id) if row.study_session_id else None,
        dedupe_key=f"chapter-challenge:{row.attempt_id}",
        payload={
            "mode": "challenge",
            "challenge_attempt_id": row.id,
            "attempt_id": row.attempt_id,
            "score": score,
            "correct_count": correct_count,
            "total": TOTAL_QUESTIONS,
            "rubric_version": RUBRIC_VERSION,
            "model": model,
        },
    )
    grouped = {}
    for result in results:
        concept_id = result.get("concept_id")
        if concept_id is not None:
            grouped.setdefault(concept_id, []).append(result)
    for concept_id, items in grouped.items():
        valid = await db.scalar(
            select(Concept.id)
            .join(ConceptLink, ConceptLink.concept_id == Concept.id)
            .where(
                Concept.id == concept_id,
                Concept.user_id == uid,
                ConceptLink.user_id == uid,
                ConceptLink.target_type == "chapter",
                ConceptLink.target_id == row.chapter_id,
            )
        )
        if valid is None:
            continue
        await record_evidence(
            db,
            uid,
            concept_id,
            "answer",
            score=sum(float(item.get("score") or 0) for item in items)
            / (100 * len(items)),
            reliability=0.6,
            source_event_id=event["id"],
            source_type="chapter_quiz",
            source_id=f"chapter-challenge:{row.attempt_id}:concept:{concept_id}",
            dimension="recall",
            payload={
                "mode": "challenge",
                "items": [
                    {
                        "index": item["index"],
                        "score": item["score"],
                        "correct": item["correct"],
                    }
                    for item in items
                ],
                "challenge_attempt_id": row.id,
                "chapter_id": row.chapter_id,
                "model": model,
                "rubric_version": RUBRIC_VERSION,
            },
        )
    after = await get_chapter_mastery(db, uid, row.chapter_id)
    comparable = (
        before.get("model_version") == after.get("model_version")
        and before.get("estimate") is not None
        and after.get("estimate") is not None
    )
    mapping = dict(row.wrong_question_ids_json or {})
    for result in results:
        if not result.get("completed") or result.get("correct") is not False:
            continue
        key = str(result["index"])
        question_data = questions[result["index"]]
        wrong, _already_saved = await _ensure_wrong_question(
            db,
            uid,
            row,
            question_data,
            result.get("concept_id"),
            existing_id=mapping.get(key),
            confidence=result.get("confidence"),
        )
        mapping[key] = int(wrong.id)
        records[key]["wrong_question_id"] = int(wrong.id)

    schedule = await _chapter_schedule(db, uid, row.chapter_id)
    high_confidence_wrong = sum(
        1
        for result in results
        if result.get("correct") is False and result.get("confidence") == "certain"
    )
    summary = {
        "score": score,
        "correct_count": correct_count,
        "total": TOTAL_QUESTIONS,
        "high_confidence_wrong": high_confidence_wrong,
        "mastery_before": before.get("estimate") if comparable else None,
        "mastery_after": after.get("estimate") if comparable else None,
        "mastery_reason": after.get("reason"),
        "mastery": after,
        "next_review_at": (
            to_utc_iso(schedule.scheduled_date)
            if schedule and schedule.scheduled_date
            else None
        ),
        "wrong_question_ids": mapping,
    }
    row.answers_json = records
    row.wrong_question_ids_json = mapping
    row.grade_json = {"summary": summary}
    row.score = score
    row.status = "completed"
    row.submitted_at = utc_now_db()
    row.updated_at = utc_now_db()
    row.lease_token = None


async def answer_challenge(
    db, uid, challenge_id, index, answer=None, unknown=False, confidence=None
):
    confidence = _normalize_confidence(confidence)
    if not unknown and not isinstance(answer, str):
        raise HTTPException(422, "Answer must be a string")
    await lock_user_mutation(db, uid)
    row = await owned_challenge(db, uid, challenge_id)
    if row.status not in ("ready", "completed"):
        raise HTTPException(409, "Challenge is not ready")
    questions = sorted(row.questions_json or [], key=lambda item: item["index"])
    if not questions:
        raise HTTPException(409, "Challenge questions are not ready")
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(questions):
        raise HTTPException(422, "Invalid question index")
    question = next((item for item in questions if item["index"] == index), None)
    if question is None:
        raise HTTPException(422, "Invalid question index")
    mapping = dict(row.wrong_question_ids_json or {})
    if unknown:
        records = dict(row.answers_json or {})
        record = records.get(str(index))
        if record and record.get("completed"):
            if record.get("self_reported_unknown"):
                return {
                    "feedback": _result_from_record(index, record, question),
                    "attempt": await serialize_challenge(db, uid, row),
                }
            raise HTTPException(409, "Question already completed with an answer")
        records[str(index)] = {
            "index": index,
            "attempts": (int(record.get("attempts") or 1) + 1) if record else 1,
            "completed": True,
            "correct": False,
            "score": 0,
            "user_answer": "不会",
            "first_answer": record.get("first_answer") if record else "__unknown__",
            "final_answer": "__unknown__",
            "wrong_question_id": mapping.get(str(index)),
            "self_reported_unknown": True,
            "confidence": (record or {}).get("confidence") or confidence,
        }
        row.answers_json = records
        row.updated_at = utc_now_db()
        if all((records.get(str(i)) or {}).get("completed") for i in range(TOTAL_QUESTIONS)):
            await _finalize(db, uid, row)
        await db.commit()
        record = dict((row.answers_json or {}).get(str(index)) or {})
        return {
            "feedback": _result_from_record(index, record, question),
            "attempt": await serialize_challenge(db, uid, row),
        }

    assert isinstance(answer, str)
    parsed = _parse_answer(question, answer)
    records = dict(row.answers_json or {})
    record = records.get(str(index))
    if record and record.get("completed"):
        if not record.get("self_reported_unknown") and record.get("final_answer") == answer:
            return {
                "feedback": _result_from_record(index, record, question),
                "attempt": await serialize_challenge(db, uid, row),
            }
        raise HTTPException(409, "Question already completed with a different answer")
    if record:
        if record.get("first_answer") == answer:
            return {
                "feedback": _result_from_record(index, record, question),
                "attempt": await serialize_challenge(db, uid, row),
            }
        correct = _is_correct(question, parsed, answer)
        records[str(index)] = {
            **record,
            "attempts": 2,
            "completed": True,
            "correct": correct,
            "score": 60 if correct else 0,
            "user_answer": answer,
            "final_answer": answer,
            "wrong_question_id": mapping.get(str(index)),
            "self_reported_unknown": False,
            "confidence": record.get("confidence") or confidence,
        }
    else:
        correct = _is_correct(question, parsed, answer)
        if correct:
            records[str(index)] = {
                "index": index,
                "attempts": 1,
                "completed": True,
                "correct": True,
                "score": 100,
                "user_answer": answer,
                "first_answer": answer,
                "final_answer": answer,
                "wrong_question_id": mapping.get(str(index)),
                "self_reported_unknown": False,
                "confidence": confidence,
            }
        else:
            records[str(index)] = {
                "index": index,
                "attempts": 1,
                "completed": False,
                "correct": None,
                "score": None,
                "user_answer": None,
                "first_answer": answer,
                "final_answer": None,
                "wrong_question_id": mapping.get(str(index)),
                "self_reported_unknown": False,
                "confidence": confidence,
            }
    row.answers_json = records
    row.updated_at = utc_now_db()
    if all((records.get(str(i)) or {}).get("completed") for i in range(TOTAL_QUESTIONS)):
        await _finalize(db, uid, row)
    await db.commit()
    record = dict((row.answers_json or {}).get(str(index)) or {})
    return {
        "feedback": _result_from_record(index, record, question),
        "attempt": await serialize_challenge(db, uid, row),
    }


async def save_challenge_wrong(db, uid, challenge_id, index):
    await lock_user_mutation(db, uid)
    row = await owned_challenge(db, uid, challenge_id)
    if row.status not in ("ready", "completed"):
        raise HTTPException(409, "Challenge is not ready")
    questions = sorted(row.questions_json or [], key=lambda item: item["index"])
    if not isinstance(index, int) or isinstance(index, bool) or not questions:
        raise HTTPException(422, "Invalid question index")
    question = next((item for item in questions if item["index"] == index), None)
    if question is None:
        raise HTTPException(422, "Invalid question index")
    records = dict(row.answers_json or {})
    mapping = dict(row.wrong_question_ids_json or {})
    record = records.get(str(index)) or {}
    wrong, already_saved = await _ensure_wrong_question(
        db,
        uid,
        row,
        question,
        record.get("concept_id", question.get("concept_id")),
        existing_id=mapping.get(str(index)),
        confidence=record.get("confidence"),
    )
    mapping[str(index)] = int(wrong.id)
    if str(index) in records:
        records[str(index)]["wrong_question_id"] = int(wrong.id)
    row.answers_json = records
    row.wrong_question_ids_json = mapping
    if row.status == "completed":
        grade = dict(row.grade_json or {})
        summary = dict(grade.get("summary") or {})
        summary["wrong_question_ids"] = mapping
        grade["summary"] = summary
        row.grade_json = grade
    row.updated_at = utc_now_db()
    await db.commit()
    return {
        "saved": True,
        "already_saved": already_saved,
        "wrong_question_id": int(wrong.id),
        "question_id": int(wrong.question_id),
    }


def clean_reflection(text):
    if not isinstance(text, str):
        raise HTTPException(422, "Reflection must be a string")
    cleaned = " ".join(text.split())[:500]
    if not cleaned:
        raise HTTPException(422, "Reflection cannot be empty")
    return cleaned


def save_reflection_record(row, questions, index, text):
    if not isinstance(index, int) or isinstance(index, bool):
        raise HTTPException(422, "Invalid question index")
    by_index = {item["index"]: item for item in questions}
    if index not in by_index:
        raise HTTPException(422, "Invalid question index")
    records = dict(row.answers_json or {})
    record = records.get(str(index))
    if not record or not record.get("completed") or record.get("correct") is not True:
        raise HTTPException(409, "Reflection is only available after a correct answer")
    cleaned = clean_reflection(text)
    updated = dict(record)
    updated["self_explanation"] = cleaned
    records[str(index)] = updated
    row.answers_json = records
    row.updated_at = utc_now_db()
    return cleaned


async def save_challenge_reflection(db, uid, challenge_id, index, text):
    await lock_user_mutation(db, uid)
    row = await owned_challenge(db, uid, challenge_id)
    questions = sorted(row.questions_json or [], key=lambda item: item["index"])
    cleaned = save_reflection_record(row, questions, index, text)
    await db.commit()
    return {"saved": True, "self_explanation": cleaned}


async def get_challenge(db, uid, challenge_id):
    row = await owned_challenge(db, uid, challenge_id)
    chapter = await db.get(Chapter, row.chapter_id)
    chapter_source = ""
    if chapter is not None:
        chapter_source, _derived = await resolve_chapter_source(db, chapter)
    candidate = _source_candidate(row, chapter_source)
    if candidate and is_outline_only_content(candidate):
        raise HTTPException(422, OUTLINE_ONLY_DETAIL)
    return await serialize_challenge(db, uid, row)
