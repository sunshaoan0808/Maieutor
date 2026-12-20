"""Five-item chapter draw mode: knowledge cards, questions, or a mixed hand.

The durable session reuses ``chapter_quiz_attempts`` with ``mode="draw"`` so no
schema migration is required and challenge/question attempts stay untouched.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.config import settings

from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.concept import Concept, ConceptLink
from app.models.material import Chapter, Material
from app.models.session import StudySession
from app.services import chapter_challenge_service as challenge_service
from app.services.chapter_challenge_ai import (
    generate_challenge,
    is_outline_only_content,
)
from app.services.chapter_draw_ai import _prompt_key, build_mixed_items, generate_cards
from app.services.chapter_quiz_service import owned_chapter
from app.services.learning_event_service import record_learning_event
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db

LEASE_SECONDS = 180
logger = logging.getLogger(__name__)
RUBRIC_VERSION = "chapter-draw-v1"
OUTLINE_ONLY_DETAIL = "本章只有目录或提纲，缺少正文，暂时无法生成有效的抽卡内容。"
TOTAL_ITEMS = 5
DRAW_MODES = ("cards", "questions", "mixed")
_CARD = "card"


async def _provider(db, uid):
    return await challenge_service._provider(db, uid)


def _source_binding_ok(row, chapter_id: int, session_id: int | None, draw_mode: str) -> bool:
    source = row.source_json or {}
    return (
        source.get("mode") == "draw"
        and source.get("draw_mode") == draw_mode
        and row.chapter_id == chapter_id
        and row.study_session_id == session_id
    )


async def owned_draw(db, uid, draw_id: int):
    row = await db.scalar(
        select(ChapterQuizAttempt)
        .join(Chapter, Chapter.id == ChapterQuizAttempt.chapter_id)
        .join(Material)
        .where(
            ChapterQuizAttempt.id == draw_id,
            ChapterQuizAttempt.user_id == uid,
            Material.user_id == uid,
        )
        .execution_options(populate_existing=True)
    )
    if row is None or (row.source_json or {}).get("mode") != "draw":
        raise HTTPException(404, "Draw session not found")
    return row


def _prepare_card(card: dict) -> dict:
    prompt = card["prompt"]
    answer = card["answer"]
    return {
        "index": card["index"],
        "type": _CARD,
        "prompt": prompt,
        "question": prompt,
        "hint": card["hint"],
        "explanation": card["explanation"],
        "source_quote": card["source_quote"],
        "source_quote_type": card.get("source_quote_type", "verbatim"),
        "concept_id": card.get("concept_id"),
        "reference_answer": answer,
        "payload": {
            "back": answer,
            "hint": card["hint"],
            "explanation": card["explanation"],
            "source_quote": card["source_quote"],
            "source_quote_type": card.get("source_quote_type", "verbatim"),
        },
    }


def _prepare_items(items: list[dict], attempt_id: str) -> list[dict]:
    ordered = sorted(items, key=lambda item: item["index"])
    return [
        _prepare_card(item)
        if item["type"] == _CARD
        else challenge_service._prepare_question(item, attempt_id)
        for item in ordered
    ]


def serialize_draw(row) -> dict:
    records = row.answers_json or {}
    items_data = sorted(row.questions_json or [], key=lambda item: item["index"])
    show_items = row.status in ("ready", "completed")
    questions = []
    if show_items:
        for item in items_data:
            record = records.get(str(item["index"]))
            questions.append(challenge_service._question_display(row, item, record))
    results = []
    for item in items_data:
        record = records.get(str(item["index"]))
        if record:
            results.append(
                challenge_service._result_from_record(item["index"], record, item)
            )
    answered = sum(1 for result in results if result["completed"])
    summary = (row.grade_json or {}).get("summary") if row.status == "completed" else None
    source = row.source_json or {}
    target_count = int(source.get("target_count") or TOTAL_ITEMS)
    generation = {
        "total": target_count,
        "generated": len(items_data),
        "pending": bool(source.get("generation_pending")),
        "failed": bool(source.get("generation_failed")),
    }
    return {
        "id": row.id,
        "attempt_id": row.attempt_id,
        "mode": "draw",
        "draw_mode": source.get("draw_mode"),
        "chapter_id": row.chapter_id,
        "chapter_title": source.get("chapter_title"),
        "study_session_id": row.study_session_id,
        "status": row.status,
        "error_code": row.error_code,
        "questions": questions,
        "results": results,
        "progress": {"answered": answered, "total": TOTAL_ITEMS},
        "generation": generation,
        "summary": summary,
    }


async def _failure(db, uid, row_id, token, status):
    await db.rollback()
    await lock_user_mutation(db, uid)
    row = await owned_draw(db, uid, row_id)
    if row.lease_token == token:
        row.status = status
        row.error_code = "generation_unavailable"
        row.lease_token = None
        row.updated_at = utc_now_db()
    await db.commit()
    return serialize_draw(row)


_background_tasks: set[asyncio.Task] = set()
_background_session_factory = None


def set_background_session_factory(factory) -> None:
    """Tests inject their isolated SQLite session factory for background cards."""
    global _background_session_factory
    _background_session_factory = factory


async def wait_draw_background_tasks() -> None:
    """Test hook: wait for in-flight progressive card generation."""
    if _background_tasks:
        await asyncio.gather(*list(_background_tasks), return_exceptions=True)


def _source_with_avoid(source: dict, prompts: list[str]) -> dict:
    copy = dict(source)
    followup = dict(source.get("followup") or {})
    existing = list(followup.get("avoid_questions") or [])
    seen = {_prompt_key(str(p)) for p in existing}
    for prompt in prompts:
        key = _prompt_key(str(prompt))
        if key and key not in seen:
            existing.append(prompt)
            seen.add(key)
    followup["avoid_questions"] = existing
    copy["followup"] = followup
    return copy


async def _generate_remaining_cards(row_id: int, uid: int, token: str) -> None:
    factory = _background_session_factory
    if factory is None:
        from app.database import async_session_maker as factory

    try:
        async with factory() as bg:
            provider, language = await _provider(bg, uid)
            while True:
                current = await owned_draw(bg, uid, row_id)
                source = dict(current.source_json or {})
                if source.get("background_token") != token or not source.get("generation_pending"):
                    return
                existing = sorted(current.questions_json or [], key=lambda item: item["index"])
                target = int(source.get("target_count") or TOTAL_ITEMS)
                if len(existing) >= target:
                    await lock_user_mutation(bg, uid)
                    latest = await owned_draw(bg, uid, row_id)
                    latest_source = dict(latest.source_json or {})
                    if latest_source.get("background_token") == token:
                        latest_source["generation_pending"] = False
                        latest_source["background_token"] = None
                        latest.source_json = latest_source
                        await bg.commit()
                    return

                payload_source = _source_with_avoid(
                    source, [str(item.get("prompt") or "") for item in existing]
                )
                try:
                    cards = await generate_cards(
                        provider, payload_source, language, count=1, require_focus=False
                    )
                except Exception:
                    await _fail_remaining_cards(bg, uid, row_id, token, len(existing))
                    return
                card = dict(cards[0])
                card["index"] = len(existing)
                prepared = _prepare_card(card)

                await lock_user_mutation(bg, uid)
                latest = await owned_draw(bg, uid, row_id)
                latest_source = dict(latest.source_json or {})
                if latest_source.get("background_token") != token:
                    return
                items = sorted(latest.questions_json or [], key=lambda item: item["index"])
                if len(items) >= int(latest_source.get("target_count") or TOTAL_ITEMS):
                    latest_source["generation_pending"] = False
                    latest_source["background_token"] = None
                    latest.source_json = latest_source
                    await bg.commit()
                    return
                # Re-index against the row as it exists now so concurrent
                # retries/answers can never create duplicate indices.
                prepared["index"] = len(items)
                latest.questions_json = [*items, prepared]
                if len(items) + 1 >= int(latest_source.get("target_count") or TOTAL_ITEMS):
                    latest_source["generation_pending"] = False
                    latest_source["background_token"] = None
                    latest.status = "ready"
                latest.source_json = latest_source
                latest.updated_at = utc_now_db()
                await bg.commit()
    except Exception:
        # Provider setup can fail before any item is generated.
        try:
            async with factory() as bg:
                await _fail_remaining_cards(bg, uid, row_id, token, 0)
        except Exception:
            pass


async def _fail_remaining_cards(bg, uid: int, row_id: int, token: str, known_count: int) -> None:
    await lock_user_mutation(bg, uid)
    latest = await owned_draw(bg, uid, row_id)
    latest_source = dict(latest.source_json or {})
    if latest_source.get("background_token") != token:
        await bg.commit()
        return
    latest_source["generation_pending"] = False
    latest_source["generation_failed"] = True
    latest_source["background_token"] = None
    latest.source_json = latest_source
    count = max(known_count, len(latest.questions_json or []))
    if count == 0:
        latest.status = "generation_failed"
        latest.error_code = "generation_unavailable"
        latest.lease_token = None
    latest.updated_at = utc_now_db()
    await bg.commit()


def _spawn_remaining_cards(row_id: int, uid: int, token: str) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_generate_remaining_cards(row_id, uid, token))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _consume_pregen_cards(db, uid: int, chapter_id: int, want: int) -> list[dict]:
    rows = (
        await db.scalars(
            select(ChapterQuizAttempt)
            .where(
                ChapterQuizAttempt.user_id == uid,
                ChapterQuizAttempt.chapter_id == chapter_id,
                ChapterQuizAttempt.attempt_id.like(f"pg-{uid}-{chapter_id}-%"),
            )
            .order_by(ChapterQuizAttempt.id.desc())
        )
    ).all()
    for deck in rows:
        deck_source = dict(deck.source_json or {})
        if deck_source.get("mode") != "draw_pregen" or deck.status not in ("ready", "generating_failed"):
            continue
        cards = sorted(deck.questions_json or [], key=lambda item: item["index"])
        consumed = int(deck_source.get("consumed_count") or 0)
        available = cards[consumed : consumed + want]
        if not available:
            continue
        selected = []
        for index, item in enumerate(available):
            copy = dict(item)
            copy["index"] = index
            selected.append(copy)
        deck_source["consumed_count"] = consumed + len(selected)
        deck.source_json = deck_source
        return selected
    return []


async def pregen_draw_cards(db, uid: int, chapter_id: int, day: str | None = None) -> dict:
    """Generate one nightly pool of knowledge cards for a learner's chapter.

    Cards are stored as a ``mode="draw_pregen"`` attempt row. Starting a card
    draw consumes up to five cards from the newest pool before touching the
    model, which is what removes the on-demand generation wait.
    """
    from app.services.feedback_continuity import quiz_followup

    target = max(5, int(getattr(settings, "DRAW_PREGEN_CARDS", 15)))
    if day is None:
        from app.services.ai_budget_service import CST

        day = datetime.now(CST).strftime("%Y%m%d")
    chapter = await owned_chapter(db, uid, chapter_id)
    source_text, source_from_material = await challenge_service.resolve_chapter_source(db, chapter)
    if not source_text:
        return {"status": "skipped", "generated": 0, "reason": "no_source"}
    if is_outline_only_content(source_text):
        return {"status": "skipped", "generated": 0, "reason": "outline_only"}

    attempt_id = f"pg-{uid}-{chapter_id}-{day}"[:36]
    deck = await db.scalar(
        select(ChapterQuizAttempt).where(
            ChapterQuizAttempt.user_id == uid,
            ChapterQuizAttempt.attempt_id == attempt_id,
        )
    )
    if deck is not None and deck.status == "ready" and len(deck.questions_json or []) >= target:
        return {"status": "ready", "generated": len(deck.questions_json or []), "attempt_id": attempt_id}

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
    linked = [{"id": concept.id, "name": concept.name} for concept in concepts]
    followup = await quiz_followup(db, uid, chapter, linked)
    excerpt = source_text[: challenge_service.SOURCE_EXCERPT_CHARS]
    source_payload = {
        "mode": "draw_pregen",
        "draw_mode": "cards",
        "cards_in_round": TOTAL_ITEMS,
        "questions_in_round": 0,
        "attempt_id": attempt_id,
        "chapter_id": chapter_id,
        "chapter_title": chapter.title,
        "content": excerpt,
        "source_hash": hashlib.sha256(source_text.encode()).hexdigest(),
        "source_excerpt_only": len(source_text) > len(excerpt),
        "source_from_material": source_from_material,
        "concepts": linked,
        "followup": followup,
        "rubric_version": RUBRIC_VERSION,
        "target_count": target,
        "consumed_count": 0,
    }
    if deck is None:
        deck = ChapterQuizAttempt(
            user_id=uid,
            chapter_id=chapter_id,
            study_session_id=None,
            attempt_id=attempt_id,
            questions_json=[],
            answers_json={},
            wrong_question_ids_json={},
            source_json=source_payload,
            status="generating",
            lease_token=None,
        )
        db.add(deck)
        await db.commit()
        await db.refresh(deck)

    provider, language = await _provider(db, uid)
    from app.services.ai_budget_service import ensure_ai_budget

    prior_source = dict(deck.source_json or {})
    prior_consumed = int(prior_source.get("consumed_count") or 0)
    prepared: list[dict] = sorted(
        (dict(card) for card in (deck.questions_json or [])),
        key=lambda item: int(item.get("index", 0)),
    )
    prompts = [str(card.get("prompt") or "") for card in prepared]
    failed_batches = 0
    last_error: Exception | None = None
    try:
        while len(prepared) < target and failed_batches < 6:
            count = min(TOTAL_ITEMS, target - len(prepared))
            payload_source = _source_with_avoid(source_payload, prompts)
            await ensure_ai_budget(db, uid)
            try:
                cards = await generate_cards(
                    provider, payload_source, language, count=count, require_focus=not prepared
                )
            except Exception as exc:
                failed_batches += 1
                last_error = exc
                logger.warning(
                    "draw pregen batch failed user=%s chapter=%s prepared=%s/%s attempt=%s: %s",
                    uid, chapter_id, len(prepared), target, failed_batches, exc,
                )
                continue
            for card in cards:
                card = dict(card)
                card["index"] = len(prepared)
                prepared.append(_prepare_card(card))
                prompts.append(str(card.get("prompt") or ""))
            # Persist each successful batch so a restart/crash resumes instead of
            # paying for the same cards twice.
            deck.questions_json = list(prepared)
            deck.source_json = {**source_payload, "consumed_count": prior_consumed}
            deck.status = "generating"
            deck.error_code = None
            await db.commit()
        if len(prepared) < target:
            raise ValueError(
                f"Only generated {len(prepared)}/{target} cards after {failed_batches} failed batches"
            ) from last_error
        deck.questions_json = prepared
        deck.status = "ready"
        deck.error_code = None
        source_payload.update(generation_model=str(getattr(provider, "model", ""))[:200])
        source_payload["consumed_count"] = prior_consumed
        deck.source_json = source_payload
        await db.commit()
        return {"status": "ready", "generated": len(prepared), "attempt_id": attempt_id}
    except Exception as exc:
        deck.questions_json = prepared
        source_payload["generation_failed"] = True
        source_payload["consumed_count"] = prior_consumed
        deck.source_json = source_payload
        deck.status = "ready" if prepared else "generation_failed"
        deck.error_code = "partial_generation" if prepared else "generation_unavailable"
        await db.commit()
        return {
            "status": "partial" if prepared else "failed",
            "generated": len(prepared),
            "reason": type(exc).__name__,
            "attempt_id": attempt_id,
        }


async def _generate_draw_items(provider, source: dict, language: str) -> list[dict]:
    draw_mode = source["draw_mode"]
    if draw_mode == "cards":
        return await generate_cards(provider, source, language)
    if draw_mode == "questions":
        return await generate_challenge(provider, source, language)
    cards = await generate_cards(provider, source, language)
    questions = await generate_challenge(provider, source, language)
    rng = random.Random(f"{source.get('attempt_id')}:mix")
    return build_mixed_items(cards, questions, int(source["cards_in_round"]), rng)


async def start_draw(db, uid, chapter_id: int, attempt_id: str, draw_mode: str, session_id=None):
    if draw_mode not in DRAW_MODES:
        raise HTTPException(422, "Unsupported draw mode")
    chapter = await owned_chapter(db, uid, chapter_id)
    existing = await db.scalar(
        select(ChapterQuizAttempt).where(
            ChapterQuizAttempt.user_id == uid,
            ChapterQuizAttempt.attempt_id == attempt_id,
        )
    )
    if existing is not None:
        if not _source_binding_ok(existing, chapter_id, session_id, draw_mode):
            raise HTTPException(409, "Attempt ID is already bound to different practice")
        if existing.status not in ("generation_failed", "generating") or challenge_service.busy(existing):
            return serialize_draw(existing)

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
    source_text, source_from_material = await challenge_service.resolve_chapter_source(
        db, chapter
    )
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
        if not _source_binding_ok(row, chapter_id, session_id, draw_mode):
            raise HTTPException(409, "Attempt ID is already bound to different practice")
        if row.status not in ("generation_failed", "generating") or challenge_service.busy(row):
            return serialize_draw(row)
    else:
        if not source_text:
            if chapter.content_status == "scanned":
                raise HTTPException(422, "Scanned chapter needs OCR before a draw")
            raise HTTPException(422, "Chapter has no source content for a draw")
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
        excerpt = source_text[: challenge_service.SOURCE_EXCERPT_CHARS]
        if draw_mode == "cards":
            cards_in_round = 5
        elif draw_mode == "questions":
            cards_in_round = 0
        else:
            cards_in_round = random.Random(f"{attempt_id}:draw-cards").choice((2, 3))
        source_payload = {
            "mode": "draw",
            "draw_mode": draw_mode,
            "cards_in_round": cards_in_round,
            "questions_in_round": 5 - cards_in_round,
            "attempt_id": attempt_id,
            "chapter_id": chapter_id,
            "chapter_title": chapter.title,
            "content": excerpt,
            "source_hash": hashlib.sha256(source_text.encode()).hexdigest(),
            "source_excerpt_only": len(source_text) > len(excerpt),
            "source_from_material": source_from_material,
            "concepts": linked,
            "followup": followup,
            "rubric_version": RUBRIC_VERSION,
            "target_count": TOTAL_ITEMS,
            "generation_pending": False,
            "generation_failed": False,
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
        excerpt = source_text[: challenge_service.SOURCE_EXCERPT_CHARS]
        existing_source.update(
            content=excerpt,
            source_hash=hashlib.sha256(source_text.encode()).hexdigest(),
            source_excerpt_only=len(source_text) > len(excerpt),
            source_from_material=source_from_material,
        )
        row.source_json = existing_source

    existing_source.setdefault("target_count", TOTAL_ITEMS)
    existing_source.setdefault("generation_pending", False)
    existing_source.setdefault("generation_failed", False)

    # Cards first try the nightly pre-generated pool. The user gets a card
    # immediately; if only part of the hand exists, the rest is filled in
    # the background while they are already recalling/answering.
    if draw_mode == "cards" and not (row.questions_json or []):
        pregenerated = await _consume_pregen_cards(db, uid, chapter_id, TOTAL_ITEMS)
        if pregenerated:
            row.questions_json = pregenerated
            row.status = "ready"
            row.error_code = None
            row.lease_token = None
            pending = len(pregenerated) < TOTAL_ITEMS
            background_token = str(uuid4()) if pending else None
            existing_source.update(
                generation_pending=pending,
                generation_failed=False,
                background_token=background_token,
                generation_model="pregenerated",
            )
            row.source_json = existing_source
            row.updated_at = utc_now_db()
            await db.flush()
            row_id = row.id
            await db.commit()
            if background_token:
                _spawn_remaining_cards(row_id, uid, background_token)
            return serialize_draw(row)

    existing_source.update(generation_pending=False, generation_failed=False)
    row.source_json = existing_source
    row.status = "generating"
    row.error_code = None
    row.lease_token = str(uuid4())
    row.updated_at = utc_now_db()
    await db.flush()
    row_id, token, source = row.id, row.lease_token, dict(row.source_json)
    await db.commit()

    try:
        provider, language = await _provider(db, uid)
        model = str(getattr(provider, "model", type(provider).__name__))[:200]
        if draw_mode == "cards":
            cards = await generate_cards(provider, source, language, count=1)
            # Progressive cards: deliver the first card now, generate the
            # remaining four one at a time in the background.
            card = dict(cards[0])
            card["index"] = 0
            first_item = _prepare_card(card)
            background_token = str(uuid4())
            await lock_user_mutation(db, uid)
            row = await owned_draw(db, uid, row_id)
            if row.lease_token == token:
                row.questions_json = [first_item]
                row.status = "ready"
                row.lease_token = None
                row.source_json = {
                    **source,
                    "generation_model": model,
                    "target_count": TOTAL_ITEMS,
                    "generation_pending": True,
                    "generation_failed": False,
                    "background_token": background_token,
                }
                row.updated_at = utc_now_db()
            await db.commit()
            if row.lease_token is None and row.questions_json:
                _spawn_remaining_cards(row_id, uid, background_token)
            return serialize_draw(row)
        items = await _generate_draw_items(provider, source, language)
    except Exception as exc:
        if isinstance(exc, HTTPException) and exc.status_code == 402:
            # Budget gate must reach the UI so the learner can consent.
            await _failure(db, uid, row_id, token, "generation_failed")
            raise
        logger.exception("chapter draw generation failed for attempt %s", row_id)
        return await _failure(db, uid, row_id, token, "generation_failed")

    await lock_user_mutation(db, uid)
    row = await owned_draw(db, uid, row_id)
    if row.lease_token == token:
        row.questions_json = _prepare_items(items, row.attempt_id)
        row.status = "ready"
        row.lease_token = None
        row.source_json = {
            **source,
            "generation_model": model,
            "target_count": TOTAL_ITEMS,
            "generation_pending": False,
            "generation_failed": False,
        }
        row.updated_at = utc_now_db()
    await db.commit()
    return serialize_draw(row)


async def _finalize_draw(db, uid, row):
    items = {
        item["index"]: item
        for item in sorted(row.questions_json or [], key=lambda item: item["index"])
    }
    records = dict(row.answers_json or {})
    results = [
        challenge_service._result_from_record(index, records[str(index)], items[index])
        for index in range(TOTAL_ITEMS)
    ]
    score = round(sum(float(result.get("score") or 0) for result in results) / TOTAL_ITEMS, 1)
    correct_count = sum(1 for result in results if result["correct"])
    card_indexes = [index for index, item in items.items() if item["type"] == _CARD]
    question_indexes = [index for index, item in items.items() if item["type"] != _CARD]
    cards_total = len(card_indexes)
    cards_known = sum(1 for index in card_indexes if results[index]["correct"] is True)
    questions_total = len(question_indexes)
    questions_correct = sum(1 for index in question_indexes if results[index]["correct"] is True)
    source = dict(row.source_json or {})
    model = source.get("generation_model")
    await record_learning_event(
        db,
        uid,
        "practice.answered",
        source="chapter_quiz",
        chapter_id=row.chapter_id,
        session_id=str(row.study_session_id) if row.study_session_id else None,
        dedupe_key=f"chapter-draw:{row.attempt_id}",
        payload={
            "mode": "draw",
            "draw_mode": source.get("draw_mode"),
            "draw_attempt_id": row.id,
            "attempt_id": row.attempt_id,
            "score": score,
            "correct_count": correct_count,
            "total": TOTAL_ITEMS,
            "cards_total": cards_total,
            "cards_known": cards_known,
            "questions_total": questions_total,
            "questions_correct": questions_correct,
            "rubric_version": RUBRIC_VERSION,
            "model": model,
        },
    )
    mapping = dict(row.wrong_question_ids_json or {})
    for index in question_indexes:
        result = results[index]
        if not result.get("completed") or result.get("correct") is not False:
            continue
        key = str(index)
        wrong, _already_saved = await challenge_service._ensure_wrong_question(
            db,
            uid,
            row,
            items[index],
            result.get("concept_id"),
            existing_id=mapping.get(key),
            confidence=result.get("confidence"),
        )
        mapping[key] = int(wrong.id)
        records[key]["wrong_question_id"] = int(wrong.id)

    schedule = await challenge_service._chapter_schedule(db, uid, row.chapter_id)
    high_confidence_wrong = sum(
        1
        for index in question_indexes
        if results[index].get("correct") is False
        and results[index].get("confidence") == "certain"
    )
    summary = {
        "score": score,
        "correct_count": correct_count,
        "total": TOTAL_ITEMS,
        "high_confidence_wrong": high_confidence_wrong,
        "draw_mode": source.get("draw_mode"),
        "cards_total": cards_total,
        "cards_known": cards_known,
        "questions_total": questions_total,
        "questions_correct": questions_correct,
        "mastery_before": None,
        "mastery_after": None,
        "mastery_reason": None,
        "mastery": None,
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


async def answer_draw(
    db, uid, draw_id: int, index: int, answer=None, unknown: bool = False, known=None,
    confidence=None,
):
    confidence = challenge_service._normalize_confidence(confidence)
    await lock_user_mutation(db, uid)
    row = await owned_draw(db, uid, draw_id)
    if row.status not in ("ready", "completed"):
        raise HTTPException(409, "Draw session is not ready")
    items = sorted(row.questions_json or [], key=lambda item: item["index"])
    if not items:
        raise HTTPException(409, "Draw items are not ready")
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(items):
        raise HTTPException(422, "Invalid item index")
    item = next((entry for entry in items if entry["index"] == index), None)
    if item is None:
        raise HTTPException(422, "Invalid item index")
    records = dict(row.answers_json or {})
    mapping = dict(row.wrong_question_ids_json or {})

    if item["type"] == _CARD:
        if answer is not None or unknown or not isinstance(known, bool):
            raise HTTPException(422, "Card answer requires known")
        record = records.get(str(index))
        if record and record.get("completed"):
            if record.get("self_rated") and bool(record.get("correct")) is known:
                return {
                    "feedback": challenge_service._result_from_record(index, record, item),
                    "attempt": serialize_draw(row),
                }
            raise HTTPException(409, "Card already rated with a different result")
        label = "known" if known else "again"
        records[str(index)] = {
            "index": index,
            "attempts": 1,
            "completed": True,
            "correct": known,
            "score": 100 if known else 0,
            "user_answer": label,
            "first_answer": label,
            "final_answer": label,
            "wrong_question_id": None,
            "self_reported_unknown": False,
            "self_rated": True,
        }
        row.answers_json = records
        row.updated_at = utc_now_db()
        if all((records.get(str(i)) or {}).get("completed") for i in range(TOTAL_ITEMS)):
            await _finalize_draw(db, uid, row)
        await db.commit()
        record = dict((row.answers_json or {}).get(str(index)) or {})
        return {
            "feedback": challenge_service._result_from_record(index, record, item),
            "attempt": serialize_draw(row),
        }

    if not unknown and not isinstance(answer, str):
        raise HTTPException(422, "Answer must be a string")
    if unknown:
        record = records.get(str(index))
        if record and record.get("completed"):
            if record.get("self_reported_unknown"):
                return {
                    "feedback": challenge_service._result_from_record(index, record, item),
                    "attempt": serialize_draw(row),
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
        if all((records.get(str(i)) or {}).get("completed") for i in range(TOTAL_ITEMS)):
            await _finalize_draw(db, uid, row)
        await db.commit()
        record = dict((row.answers_json or {}).get(str(index)) or {})
        return {
            "feedback": challenge_service._result_from_record(index, record, item),
            "attempt": serialize_draw(row),
        }

    assert isinstance(answer, str)
    parsed = challenge_service._parse_answer(item, answer)
    record = records.get(str(index))
    if record and record.get("completed"):
        if not record.get("self_reported_unknown") and record.get("final_answer") == answer:
            return {
                "feedback": challenge_service._result_from_record(index, record, item),
                "attempt": serialize_draw(row),
            }
        raise HTTPException(409, "Question already completed with a different answer")
    if record:
        if record.get("first_answer") == answer:
            return {
                "feedback": challenge_service._result_from_record(index, record, item),
                "attempt": serialize_draw(row),
            }
        correct = challenge_service._is_correct(item, parsed, answer)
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
        correct = challenge_service._is_correct(item, parsed, answer)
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
    if all((records.get(str(i)) or {}).get("completed") for i in range(TOTAL_ITEMS)):
        await _finalize_draw(db, uid, row)
    await db.commit()
    record = dict((row.answers_json or {}).get(str(index)) or {})
    return {
        "feedback": challenge_service._result_from_record(index, record, item),
        "attempt": serialize_draw(row),
    }


async def save_draw_wrong(db, uid, draw_id: int, index: int):
    await lock_user_mutation(db, uid)
    row = await owned_draw(db, uid, draw_id)
    if row.status not in ("ready", "completed"):
        raise HTTPException(409, "Draw session is not ready")
    items = sorted(row.questions_json or [], key=lambda item: item["index"])
    if not isinstance(index, int) or isinstance(index, bool) or not items:
        raise HTTPException(422, "Invalid item index")
    item = next((entry for entry in items if entry["index"] == index), None)
    if item is None:
        raise HTTPException(422, "Invalid item index")
    if item["type"] == _CARD:
        raise HTTPException(422, "Knowledge cards cannot be saved as wrong questions")
    records = dict(row.answers_json or {})
    mapping = dict(row.wrong_question_ids_json or {})
    record = records.get(str(index)) or {}
    wrong, already_saved = await challenge_service._ensure_wrong_question(
        db,
        uid,
        row,
        item,
        record.get("concept_id", item.get("concept_id")),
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


async def save_draw_reflection(db, uid, draw_id: int, index: int, text: str):
    await lock_user_mutation(db, uid)
    row = await owned_draw(db, uid, draw_id)
    items = sorted(row.questions_json or [], key=lambda item: item["index"])
    cleaned = challenge_service.save_reflection_record(row, items, index, text)
    await db.commit()
    return {"saved": True, "self_explanation": cleaned}


async def get_draw(db, uid, draw_id: int):
    row = await owned_draw(db, uid, draw_id)
    chapter = await db.get(Chapter, row.chapter_id)
    chapter_source = ""
    if chapter is not None:
        chapter_source, _derived = await challenge_service.resolve_chapter_source(
            db, chapter
        )
    candidate = challenge_service._source_candidate(row, chapter_source)
    if candidate and is_outline_only_content(candidate):
        raise HTTPException(422, OUTLINE_ONLY_DETAIL)
    return serialize_draw(row)
