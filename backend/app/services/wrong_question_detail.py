"""Enrich wrong-question tool results with the original attempt details.

Chapter challenges store the option/item payload, the correct key and every
submitted answer in ``chapter_quiz_attempts``.  ``questions`` / ``wrong_questions``
only keep the stem (and a flat ``options`` list for single choice), so building
tool output from those tables alone makes the coach ask the user to paste the
options again.  This module joins the source attempt back in without exposing
another user's rows.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from app.models.chapter_quiz import ChapterQuizAttempt


def _decode_answer(raw: Any, question_data: dict) -> Any:
    """Turn a stored machine answer into readable text for the model."""
    if raw is None:
        return None
    if raw in ("__unknown__", "不会"):
        return "不会" if raw == "__unknown__" else str(raw)
    kind = question_data.get("type") or ""
    payload = question_data.get("payload") or {}
    value = raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            value = raw
    try:
        if kind == "single_choice":
            index = int(value)
            options = payload.get("options") or []
            return options[index] if 0 <= index < len(options) else str(raw)
        if kind == "ordering" and isinstance(value, list):
            items = payload.get("items") or []
            if all(isinstance(i, int) and 0 <= i < len(items) for i in value):
                return " → ".join(items[i] for i in value)
        if kind == "matching" and isinstance(value, dict):
            left = payload.get("left") or []
            right = payload.get("right") or []
            parts = []
            for key in sorted(value, key=lambda x: int(x)):
                li, ri = int(key), int(value[key])
                if 0 <= li < len(left) and 0 <= ri < len(right):
                    parts.append(f"{left[li]} → {right[ri]}")
            if parts:
                return "; ".join(parts)
        if kind == "spot_error":
            index = int(value)
            sentences = payload.get("sentences") or []
            return sentences[index] if 0 <= index < len(sentences) else str(raw)
    except (TypeError, ValueError, KeyError):
        pass
    return raw if isinstance(raw, str) else str(raw)


def _correct_answer_text(question_data: dict) -> str | None:
    kind = question_data.get("type") or ""
    payload = question_data.get("payload") or {}
    if kind == "ordering":
        items = payload.get("items") or []
        order = question_data.get("correct_order")
        if isinstance(order, list) and all(
            isinstance(i, int) and 0 <= i < len(items) for i in order
        ):
            return " → ".join(items[i] for i in order)
    if kind == "spot_error":
        sentences = payload.get("sentences") or []
        index = question_data.get("wrong_index")
        if isinstance(index, int) and 0 <= index < len(sentences):
            return sentences[index]
    if kind == "matching":
        left = payload.get("left") or []
        right = payload.get("right") or []
        mapping = question_data.get("correct_map") or {}
        if mapping:
            parts = []
            for key in sorted(mapping, key=lambda x: int(x)):
                li, ri = int(key), int(mapping[key])
                if 0 <= li < len(left) and 0 <= ri < len(right):
                    parts.append(f"{left[li]} → {right[ri]}")
            if parts:
                return "; ".join(parts)
    if kind == "single_choice":
        options = payload.get("options") or []
        index = question_data.get("correct_index")
        if isinstance(index, int) and 0 <= index < len(options):
            return options[index]
    return question_data.get("reference_answer")


async def _attempt_index(db, user_id: int, pairs) -> dict[int, tuple[ChapterQuizAttempt, str]]:
    """Map WrongQuestion.id (and legacy Question.id) to its source attempt row."""
    by_legacy_id: dict[int, int] = {}
    for wrong, question in pairs:
        by_legacy_id[int(wrong.id)] = int(wrong.id)
        # Older challenge rows stored Question.id in wrong_question_ids_json.
        by_legacy_id.setdefault(int(question.id), int(wrong.id))
    targets = set(by_legacy_id)
    if not targets:
        return {}
    rows = (
        await db.execute(
            select(
                ChapterQuizAttempt.id,
                ChapterQuizAttempt.wrong_question_ids_json,
            )
            .where(
                ChapterQuizAttempt.user_id == user_id,
                ChapterQuizAttempt.status == "completed",
            )
            .order_by(ChapterQuizAttempt.id.desc())
            .limit(500)
        )
    ).all()
    matches: dict[int, tuple[int, str]] = {}
    for attempt_id, mapping in rows:
        if not isinstance(mapping, dict):
            continue
        for index_key, raw_id in mapping.items():
            try:
                raw_int = int(raw_id)
            except (TypeError, ValueError):
                continue
            if raw_int in targets:
                wrong_id = by_legacy_id[raw_int]
                # Prefer a direct WrongQuestion.id match over a legacy Question.id.
                if wrong_id not in matches or raw_int == wrong_id:
                    matches[wrong_id] = (int(attempt_id), str(index_key))
    if not matches:
        return {}
    attempts = {
        int(row.id): row
        for row in (
            await db.scalars(
                select(ChapterQuizAttempt).where(
                    ChapterQuizAttempt.id.in_({aid for aid, _ in matches.values()})
                )
            )
        ).all()
    }
    result: dict[int, tuple[ChapterQuizAttempt, str]] = {}
    for wrong_id, (attempt_id, index_key) in matches.items():
        attempt = attempts.get(attempt_id)
        if attempt is not None:
            result[wrong_id] = (attempt, index_key)
    return result


async def build_wrong_question_details(db, user_id: int, pairs) -> list[dict[str, Any]]:
    """Return wrong questions with source options/items, answers and analysis."""
    pairs = list(pairs)
    attempt_index = await _attempt_index(db, user_id, pairs)
    results: list[dict[str, Any]] = []
    for wrong, question in pairs:
        item: dict[str, Any] = {
            "id": wrong.id,
            "question": (question.content or "")[:1500],
            "knowledge_point": wrong.knowledge_point,
            "mastery_status": wrong.mastery_status,
            "next_review_at": wrong.next_review_at.isoformat()
            if wrong.next_review_at
            else None,
        }
        source = attempt_index.get(int(wrong.id))
        if source is not None:
            attempt, index_key = source
            questions = attempt.questions_json or []
            index = int(index_key)
            question_data = next(
                (q for q in questions if int(q.get("index", -1)) == index), None
            )
            if question_data is not None:
                payload = question_data.get("payload") or {}
                record = (attempt.answers_json or {}).get(str(index)) or {}
                kind = question_data.get("type")
                item.update(
                    {
                        "question_type": kind,
                        "options": payload.get("options"),
                        "items": payload.get("items"),
                        "left": payload.get("left"),
                        "right": payload.get("right"),
                        "sentences": payload.get("sentences"),
                        "sentence": payload.get("sentence"),
                        "correct_order": question_data.get("correct_order"),
                        "correct_map": question_data.get("correct_map"),
                        "correct_index": question_data.get("correct_index"),
                        "accepted_answers": question_data.get("accepted_answers"),
                        "wrong_index": question_data.get("wrong_index"),
                        "reference_answer": _correct_answer_text(question_data)
                        or question.answer,
                        "user_answer": record.get("user_answer"),
                        "user_answer_text": _decode_answer(
                            record.get("user_answer"), question_data
                        ),
                        "first_answer": record.get("first_answer"),
                        "first_answer_text": _decode_answer(
                            record.get("first_answer"), question_data
                        ),
                        "attempts": record.get("attempts"),
                        "confidence": record.get("confidence"),
                        "self_reported_unknown": record.get("self_reported_unknown"),
                        "self_explanation": record.get("self_explanation"),
                        "explanation": question_data.get("explanation")
                        or question.explanation,
                        "source_attempt_id": attempt.attempt_id,
                        "question_index": index,
                    }
                )
        else:
            # Legacy wrong questions outside the 3-minute challenge path.
            item.update(
                {
                    "question_type": question.question_type,
                    "options": question.options,
                    "reference_answer": question.answer,
                    "explanation": question.explanation,
                }
            )
        results.append({key: value for key, value in item.items() if value is not None})
    return results
