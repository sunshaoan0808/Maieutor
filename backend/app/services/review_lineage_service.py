"""Phase 4 T4.1: Concept lineage bar, two-step variant review, and honest mastery state.

Provides:
  1. ``build_concept_lineage`` — resolves prerequisites -> current -> downstream/confusable
     concepts with 1-sentence relation explanations (SQL ConceptGraph first, graceful
     fallback to chapter outline + ChapterLearningState so every review task has lineage).
  2. ``build_two_step_variant_review`` — generates:
       - Step 1: Lineage recall prompt ("先用一句话说清它和前置/易混概念的区别或联系")
       - Step 2: Fresh scenario-shifted variant question (never repeating original wording
         verbatim), with an explicit hint so the learner can opt into hints honestly.
  3. Self-grading schedules recall, but never verifies the answer to a variant.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.ai.structured import ensure_complete_response, parse_structured_json
from app.config import settings
from app.i18n import language_instruction, t, user_locale
from app.models.concept import Concept, ConceptEdge, ConceptLink
from app.models.goal import Goal
from app.models.material import Chapter, ChapterLearningState, Material
from app.models.outcome import GoalOutcomePolicy
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.services.learning_closure import is_spoiler_leak
from app.services.outcome_question_service import OBJECTIVE_QUESTION_TYPES, _OBJECTIVE_MODES, outcome_question_revision
from app.services.outcome_service import normalized_objective_answer
from app.services.review_scheduler import ScheduleResult, apply_review
from app.services.transfer_verification_service import record_transfer_exposure
from app.utils.error_safety import safe_exception_summary
from app.utils.prompt_safety import wrap_untrusted_context
from app.utils.sync import _canonical_json
from app.utils.utc import to_utc_iso

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecallResult:
    verification: str
    effective_quality: int
    schedule: ScheduleResult

    def feedback(self, locale: str) -> dict[str, str]:
        if self.verification == "assisted":
            label = t("借助提示或答案练习", locale)
        elif self.verification == "self_rated":
            label = t("已自评", locale)
        else:
            label = t("待独立验证", locale)
        return {"honest_status": self.verification, "honest_status_label": label}


def apply_recall_rating(
    task: ReviewSchedule, now: datetime, *, quality: int, user_answer: str | None,
    used_hint: bool | None, answer_revealed_before_attempt: bool | None,
) -> RecallResult:
    """A self-rating is not a server-graded answer.

    Never compare a generated variant to the original question's answer key.
    Unverified practice cannot promote *or erase* a prior mastery decision.
    """
    answered = bool((user_answer or "").strip())
    assisted = used_hint is True or (answered and answer_revealed_before_attempt is True)
    verification = "assisted" if assisted else "unverified" if answered else "self_rated"
    effective_quality = min(quality, 3) if assisted else quality
    schedule = apply_review(task, effective_quality, now, due_attr="scheduled_date")
    retest_at = now + timedelta(days=2)
    if assisted or (effective_quality < 4 and schedule.due_at > retest_at):
        task.scheduled_date = retest_at
        task.interval_days = 2
        schedule = replace(schedule, due_at=retest_at, interval_days=2)
    task.completed_at = now
    task.status = "pending"
    return RecallResult(verification, effective_quality, schedule)


async def _resolve_primary_concept(
    db: AsyncSession,
    *,
    user_id: int,
    concept_id: int | None = None,
    chapter_id: int | None = None,
    knowledge_point: str | None = None,
) -> Concept | None:
    if concept_id is not None:
        concept = await db.scalar(
            select(Concept).where(Concept.id == int(concept_id), Concept.user_id == int(user_id))
        )
        if concept is not None:
            return concept

    kp = (knowledge_point or "").strip()
    if kp:
        exact = await db.scalar(
            select(Concept).where(
                Concept.user_id == int(user_id),
                or_(Concept.name == kp, Concept.name_normalized == kp.lower()),
            )
        )
        if exact is not None:
            return exact

    if chapter_id is not None:
        linked = await db.scalar(
            select(Concept)
            .join(ConceptLink, ConceptLink.concept_id == Concept.id)
            .where(
                Concept.user_id == int(user_id),
                ConceptLink.user_id == int(user_id),
                ConceptLink.target_type == "chapter",
                ConceptLink.target_id == int(chapter_id),
            )
            .order_by(ConceptLink.id.asc())
            .limit(1)
        )
        if linked is not None:
            return linked

    return None


async def build_concept_lineage(
    db: AsyncSession,
    *,
    user_id: int,
    concept_id: int | None = None,
    chapter_id: int | None = None,
    knowledge_point: str | None = None,
    content_fallback: str | None = None,
) -> dict[str, Any]:
    """Return upstream prerequisites, current focus node, and downstream/confusable nodes."""
    chapter: Chapter | None = None
    if chapter_id is not None:
        chapter = await db.scalar(
            select(Chapter)
            .join(Material, Chapter.material_id == Material.id)
            .where(Chapter.id == int(chapter_id), Material.user_id == int(user_id))
        )

    primary = await _resolve_primary_concept(
        db,
        user_id=user_id,
        concept_id=concept_id,
        chapter_id=chapter_id,
        knowledge_point=knowledge_point,
    )

    current_name = (
        primary.name
        if primary is not None
        else ((knowledge_point or "").strip() or (chapter.title if chapter else "") or (content_fallback or "")[:40] or "核心知识点")
    )
    current_desc = (
        (primary.description or "").strip()
        if primary is not None
        else f"位于「{chapter.title}」中的核心理解节点" if chapter else "当前正在复测的核心知识点"
    )

    prerequisites: list[dict[str, Any]] = []
    related_or_next: list[dict[str, Any]] = []
    seen_pre: set[str] = set()
    seen_rel: set[str] = set()

    if primary is not None:
        edges = list(
            (
                await db.scalars(
                    select(ConceptEdge).where(
                        ConceptEdge.user_id == int(user_id),
                        or_(
                            ConceptEdge.from_concept_id == primary.id,
                            ConceptEdge.to_concept_id == primary.id,
                        ),
                    )
                )
            ).all()
        )
        neighbor_ids = {
            int(e.from_concept_id) if int(e.to_concept_id) == int(primary.id) else int(e.to_concept_id)
            for e in edges
        }
        neighbor_map: dict[int, Concept] = {}
        if neighbor_ids:
            neighbors = list(
                (
                    await db.scalars(
                        select(Concept).where(
                            Concept.user_id == int(user_id),
                            Concept.id.in_(neighbor_ids),
                        )
                    )
                ).all()
            )
            neighbor_map = {int(c.id): c for c in neighbors}

        for edge in edges:
            if edge.edge_type == "prerequisite_of" and int(edge.to_concept_id) == int(primary.id):
                pre = neighbor_map.get(int(edge.from_concept_id))
                if pre and pre.name not in seen_pre and pre.id != primary.id:
                    seen_pre.add(pre.name)
                    pre_desc = (pre.description or "").strip()[:140]
                    hint = (
                        f"「{pre.name}」是理解「{current_name}」的前置基础：{pre_desc}"
                        if pre_desc
                        else f"「{pre.name}」是理解「{current_name}」的前置基础，决定了它的成立条件或机制来源。"
                    )
                    prerequisites.append(
                        {
                            "id": int(pre.id),
                            "name": pre.name,
                            "relation_type": "prerequisite",
                            "relation_hint": hint,
                        }
                    )
            elif edge.edge_type == "prerequisite_of" and int(edge.from_concept_id) == int(primary.id):
                nxt = neighbor_map.get(int(edge.to_concept_id))
                if nxt and nxt.name not in seen_rel and nxt.id != primary.id:
                    seen_rel.add(nxt.name)
                    nxt_desc = (nxt.description or "").strip()[:140]
                    hint = (
                        f"掌握「{current_name}」后延伸到下游概念「{nxt.name}」：{nxt_desc}"
                        if nxt_desc
                        else f"掌握「{current_name}」之后，才能顺利迁移到下游概念「{nxt.name}」。"
                    )
                    related_or_next.append(
                        {
                            "id": int(nxt.id),
                            "name": nxt.name,
                            "relation_type": "next",
                            "relation_hint": hint,
                        }
                    )
            else:
                other_id = (
                    int(edge.from_concept_id)
                    if int(edge.to_concept_id) == int(primary.id)
                    else int(edge.to_concept_id)
                )
                other = neighbor_map.get(other_id)
                if other and other.name not in seen_rel and other.id != primary.id:
                    seen_rel.add(other.name)
                    other_desc = (other.description or "").strip()[:140]
                    hint = (
                        f"「{other.name}」与「{current_name}」关联/易混：{other_desc}"
                        if other_desc
                        else f"「{other.name}」与「{current_name}」属于同组关联/易混概念，注意区分适用边界。"
                    )
                    related_or_next.append(
                        {
                            "id": int(other.id),
                            "name": other.name,
                            "relation_type": "related",
                            "relation_hint": hint,
                        }
                    )

    # Graceful fallback from chapter siblings & ChapterLearningState when concept graph edges are sparse
    if chapter is not None and (not prerequisites or not related_or_next):
        siblings = list(
            (
                await db.scalars(
                    select(Chapter)
                    .where(Chapter.material_id == chapter.material_id)
                    .order_by(Chapter.order_index.asc(), Chapter.id.asc())
                )
            ).all()
        )
        idx = next((i for i, ch in enumerate(siblings) if ch.id == chapter.id), -1)
        if not prerequisites and idx > 0:
            prev_ch = siblings[idx - 1]
            if prev_ch.title and prev_ch.title != current_name:
                prerequisites.append(
                    {
                        "id": None,
                        "name": prev_ch.title[:48],
                        "relation_type": "prerequisite",
                        "relation_hint": f"前置章节「{prev_ch.title}」为本章「{current_name}」提供了铺垫背景与基础定义。",
                    }
                )
        if not related_or_next and idx >= 0 and idx + 1 < len(siblings):
            next_ch = siblings[idx + 1]
            if next_ch.title and next_ch.title != current_name:
                related_or_next.append(
                    {
                        "id": None,
                        "name": next_ch.title[:48],
                        "relation_type": "next",
                        "relation_hint": f"后续章节「{next_ch.title}」会继续延伸「{current_name}」的应用与边界。",
                    }
                )

        # Pull unresolved confusions from Phase 3 ChapterLearningState as confusable anchors
        state = await db.scalar(
            select(ChapterLearningState).where(
                ChapterLearningState.user_id == int(user_id),
                ChapterLearningState.chapter_id == chapter.id,
            )
        )
        if state and isinstance(state.unresolved_confusions, list):
            for entry in state.unresolved_confusions[:2]:
                topic = str(entry.get("topic") or "").strip() if isinstance(entry, dict) else ""
                if topic and topic != current_name and topic not in seen_rel:
                    seen_rel.add(topic)
                    related_or_next.append(
                        {
                            "id": None,
                            "name": topic[:48],
                            "relation_type": "related",
                            "relation_hint": f"你在上次学习本章时对「{topic}」存在易混点，复测时重点厘清它与「{current_name}」的边界。",
                        }
                    )

    pre_label = prerequisites[0]["name"] if prerequisites else None
    rel_label = related_or_next[0]["name"] if related_or_next else None
    if pre_label and rel_label:
        lineage_prompt = f"先用一句话说清：「{current_name}」为什么建立在「{pre_label}」之上，以及它和「{rel_label}」的关键区别是什么？"
    elif pre_label:
        lineage_prompt = f"先用一句话说清：「{current_name}」依赖前置概念「{pre_label}」的哪一点？"
    elif rel_label:
        lineage_prompt = f"先用一句话说清：「{current_name}」和关联/易混概念「{rel_label}」有什么联系或边界区别？"
    else:
        lineage_prompt = f"先用一句话说清：「{current_name}」在整章知识脉络里扮演什么角色，容易和什么概念搞混？"

    return {
        "current": {
            "id": int(primary.id) if primary else None,
            "name": current_name,
            "description": current_desc,
        },
        "prerequisites": prerequisites[:3],
        "related_or_next": related_or_next[:3],
        "lineage_prompt": lineage_prompt,
    }


def _fallback_variant_question(
    *,
    original_question: str,
    knowledge_point: str,
    chapter_title: str | None,
) -> dict[str, Any]:
    """Deterministic scenario-transfer variant that NEVER repeats the original prompt verbatim."""
    topic = (knowledge_point or chapter_title or "这个核心概念").strip()
    orig_excerpt = re.sub(r"\s+", " ", (original_question or "").strip())[:90]
    scenario_question = (
        f"【换情境迁移】假设你在新的真实项目或考题场景中遇到与「{topic}」相关的异常/决策问题"
        f"（不再照搬原题），请自己举一个新例子，说明你会先排查什么、核心判断依据是什么？"
    )
    if scenario_question.strip() == (original_question or "").strip():
        scenario_question = f"【新场景复测】请换一个不同于原题的例子，独立说明「{topic}」的判断边界与原因。"
    hint = (
        f"思路提示：回想「{topic}」成立的前置条件和最容易踩坑的直觉误区"
        + (f"（原题关键词：{orig_excerpt[:36]}…）" if orig_excerpt else "")
    )
    return {
        "id": 1,
        "type": "short_answer",
        "is_variant": True,
        "question": scenario_question,
        "options": None,
        "hint": hint,
        "reference_answer": f"检查自己的例子：是否说明了「{topic}」的适用条件、判断依据和条件改变时的结果？",
        "explanation": None,
        "original_question_excerpt": orig_excerpt,
    }


def _extract_json_obj(raw: str) -> dict[str, Any]:
    parsed = parse_structured_json(raw)
    if not isinstance(parsed, dict):
        raise ValueError("expected JSON object")
    return parsed


def _review_cipher() -> Fernet:
    # A short key must not be guessable from the public prompt or a plain digest.
    key = hmac.digest(settings.SECRET_KEY.encode(), b"chapter-review-v1", "sha256")
    return Fernet(base64.urlsafe_b64encode(key))


def _review_scope(task: ReviewSchedule, chapter: Chapter, material: Material) -> dict:
    return {
        "user": task.user_id, "task": task.id, "chapter": chapter.id, "material": material.id,
        "due": to_utc_iso(task.scheduled_date) if task.scheduled_date else None,
        "last_review": to_utc_iso(task.last_review_at) if task.last_review_at else None,
        "revision": hashlib.sha256(_canonical_json([
            chapter.title, chapter.content, material.content_hash, material.file_hash,
        ]).encode()).hexdigest(),
    }


def _text(value: Any, limit: int) -> str:
    return value.strip() if isinstance(value, str) and 0 < len(value) <= limit and '\x00' not in value else ''


def _choice(options: Any, answer: str, *, max_options: int = 12) -> tuple[list[str], str] | None:
    """Resolve a bank label once; submissions must match a full displayed option."""
    if not isinstance(options, list) or not 2 <= len(options) <= max_options or not answer:
        return None
    choices = [_text(option, 500) for option in options]
    labels, values, matches = set(), set(), []
    expected = normalized_objective_answer(answer)
    for i, option in enumerate(choices):
        label = re.match(r"^([A-Za-z])[.、:：)）．]\s*(.*)$", option)
        key = label[1].upper() if label else chr(65 + i)
        text = normalized_objective_answer(label[2] if label else option)
        if not text or key in labels or text in values:
            return None
        labels.add(key)
        values.add(text)
        if expected in (key.casefold(), text, normalized_objective_answer(option)):
            matches.append(option)
    if len(matches) != 1:
        return None
    return choices, matches[0]


async def _chapter_bank(db, uid, chapter, material, reserved, *, ids: list[int] | None = None) -> list[dict]:
    # Match the trust boundary of outcome_questions: a configured objective
    # source, not any Question row (e.g. the coach's own suggested answer).
    policy = select(GoalOutcomePolicy.id).join(Goal, Goal.id == GoalOutcomePolicy.goal_id).where(
        Goal.user_id == uid, GoalOutcomePolicy.user_id == uid,
        GoalOutcomePolicy.source_material_id == material.id, GoalOutcomePolicy.mode.in_(_OBJECTIVE_MODES),
    )
    query = select(Question).where(
        Question.user_id == uid, Question.chapter_id == chapter.id,
        Question.question_type.in_(OBJECTIVE_QUESTION_TYPES), Question.answer.is_not(None),
        ~select(WrongQuestion.id).where(WrongQuestion.question_id == Question.id, or_(
            WrongQuestion.retracted_at.is_not(None), WrongQuestion.source_conversation_id.is_not(None),
        )).exists(),
    ).order_by(Question.id)
    if ids is not None:
        policy = policy.with_for_update(read=True)
        query = query.where(Question.id.in_(ids)).with_for_update(read=True).execution_options(populate_existing=True)
    if not await db.scalar(policy.limit(1)):
        return []
    result, seen = [], set()
    for q in await db.scalars(query.limit(100)):
        prompt, key = _text(q.content, 4000), _text(q.answer, 1000)
        if not prompt or not key or prompt.casefold() in seen or reserved.overlaps(q):
            continue
        options = None
        if q.question_type == 'choice':
            choice = _choice(q.options, key)
            if not choice:
                continue
            options, key = choice
        elif q.options:
            continue
        seen.add(prompt.casefold())
        result.append({
            'id': q.id, 'type': q.question_type, 'question': prompt, 'options': options,
            'reference_answer': key, 'revision': outcome_question_revision(
                uid, material.id, material.content_hash, material.file_hash, q),
        })
        if len(result) == 3:
            break
    return result


def _practice_questions(raw: Any, protected: list[str]) -> list[dict]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
        raise ValueError('missing practice questions')
    questions, seen = [], set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        prompt = _text(item.get('question'), 4000)
        if not prompt or prompt.casefold() in seen:
            continue
        options = None
        if item.get('type') == 'choice':
            choice = _choice(item.get('options'), _text(item.get('correct_answer'), 1000), max_options=6)
            if not choice:
                continue
            options, reference = choice
        elif item.get('type') == 'short_answer' and not item.get('options'):
            reference = _text(item.get('reference_answer'), 2000)
            if not reference:
                continue
        else:
            continue
        if is_spoiler_leak('\n'.join([prompt, *(options or []), reference]), protected):
            continue
        seen.add(prompt.casefold())
        # Never copy model-supplied identity, provenance or grading policy.
        questions.append({'id': len(questions) + 1, 'type': item['type'], 'question': prompt,
                          'options': options, 'is_variant': True, 'reference_answer': reference})
    if not questions:
        raise ValueError('no usable practice questions')
    return questions


def _chapter_content(scope, lineage, summary, questions, source):
    criterion = 'exact_answer_key_v1' if source == 'question_bank' else 'self_rating'
    snapshot = {'scope': scope, 'source': source, 'criterion': criterion, 'questions': questions}
    token = _review_cipher().encrypt(_canonical_json(snapshot).encode()).decode('ascii')
    public = [{key: q[key] for key in ('id', 'type', 'question', 'options', 'is_variant') if key in q}
              for q in questions]
    return {
        'item_type': 'chapter', 'concept_lineage': lineage,
        'lineage_step': {'prompt': lineage['lineage_prompt'], 'current_concept': lineage['current']['name']},
        'source': source, 'criterion': criterion, 'review_token': token,
        'summary': summary, 'variant_question': public[0], 'questions': public,
    }


async def assess_chapter_review(db: AsyncSession, task: ReviewSchedule, chapter: Chapter, material: Material,
                                token: str, answers: list[dict], attempt_id: str) -> dict:
    """Resolve only issued questions, under the same owner lock as scheduling."""
    from app.services.classroom_interleaving_service import reserved_question_content

    stale = HTTPException(409, '复习题目、题源或排期已变更，请重新打开复习。')
    try:
        encoded = token.encode('ascii')
        if base64.urlsafe_b64encode(base64.urlsafe_b64decode(encoded)) != encoded:
            raise stale
        payload = json.loads(_review_cipher().decrypt(encoded, ttl=86400))
    except (InvalidToken, ValueError):
        raise stale from None
    if payload['scope'] != _review_scope(task, chapter, material):
        raise stale
    questions = payload['questions']
    by_id = {a['question_id']: a['answer'] for a in answers}
    ids = [q['id'] for q in questions]
    if len(by_id) != len(answers) or set(by_id) != set(ids):
        raise HTTPException(422, '请按本轮题号完整作答，每题只回答一次。')
    uid = task.user_id
    graded = payload['source'] == 'question_bank' and payload['criterion'] == 'exact_answer_key_v1'
    reserved = await reserved_question_content(db, uid)
    if graded:
        live = await _chapter_bank(db, uid, chapter, material, reserved, ids=ids)
        if live != questions:
            raise stale
    elif payload['source'] == 'free_ai' and any(is_spoiler_leak(
        '\n'.join([q['question'], *(q['options'] or []), q['reference_answer']]), reserved.protected,
    ) for q in questions):
        raise stale
    items = []
    for q in questions:
        answer = by_id[q['id']]
        if q['type'] == 'choice' and answer not in q['options']:
            raise HTTPException(422, '选择题须提交本题的完整选项。')
        items.append({**q, 'user_answer': answer,
                      'correct': answer.strip() == q['reference_answer'] if graded else None})
    result = {'assessment_source': payload['source'], 'criterion': payload['criterion'], 'items': items,
              'verification': 'unverified', 'schedule_updated': graded}
    locale = await user_locale(db, uid)
    if not graded:
        return {**result, 'score': None, 'quality': None, 'next_review_date': None, 'expected_due_at': payload['scope']['due'],
                'feedback': t('没有可核验的答案键。请对照资料自评；本次作答未改变排期。', locale)}
    for q in questions:
        await record_transfer_exposure(db, uid, question_id=q['id'], revision=q['revision'],
            prompt_text=q['question'], solution_exposed=True, source='chapter_review',
            dedupe_key=f"chapter-review:{attempt_id}:{q['id']}")
    correct = sum(item['correct'] for item in items)
    score = round(100 * correct / len(items))
    quality = next((level for cutoff, level in ((90, 5), (80, 4), (60, 3), (40, 2), (20, 1)) if score >= cutoff), 0)
    return {**result, 'score': score, 'quality': quality,
            'feedback': t('按题库答案核对，答对 {correct}/{total} 题。', locale, correct=correct, total=len(items))}


async def build_two_step_variant_review(
    db: AsyncSession,
    *,
    user_id: int,
    task: ReviewSchedule,
    provider: Any = None,
) -> dict[str, Any]:
    """Generate two-step lineage + scenario-shifted variant review payload for question or chapter tasks."""
    locale = await user_locale(db, int(user_id))

    if task.item_type == "question":
        wq = await db.scalar(
            select(WrongQuestion).where(
                WrongQuestion.id == int(task.item_id),
                WrongQuestion.user_id == int(user_id),
                WrongQuestion.retracted_at.is_(None),
            )
        )
        if wq is None:
            raise LookupError("错题不存在")
        question = await db.scalar(
            select(Question).where(Question.id == wq.question_id, Question.user_id == int(user_id))
        )
        chapter = (
            await db.scalar(select(Chapter).where(Chapter.id == question.chapter_id))
            if question and question.chapter_id
            else None
        )
        lineage = await build_concept_lineage(
            db,
            user_id=user_id,
            concept_id=wq.concept_id,
            chapter_id=question.chapter_id if question else None,
            knowledge_point=wq.knowledge_point,
            content_fallback=question.content if question else None,
        )
        original_text = (question.content if question else "") or ""
        kp = (wq.knowledge_point or lineage["current"]["name"] or "核心知识点").strip()

        variant = _fallback_variant_question(
            original_question=original_text,
            knowledge_point=kp,
            chapter_title=chapter.title if chapter else None,
        )

        # Try LLM to craft a rich concrete scenario-shifted variant (non-fatal fallback)
        active_provider = provider
        owns_provider = False
        try:
            if active_provider is None:
                from app.ai.factory import AIProviderFactory

                active_provider = await AIProviderFactory.create_provider(
                    db=db, scenario="review", user_id=int(user_id)
                )
                owns_provider = True
            source_block = wrap_untrusted_context(
                "原始错题与概念",
                f"核心概念：{kp}\n原题：{original_text}\n原解析：{(question.explanation if question else '') or ''}",
                source=f"wrong_question:{wq.id}",
            )
            prompt = (
                "你是严谨的间隔复测出题教练。请基于下方原题背后的同一核心概念，出一道【换了全新具体情境的变式题】"
                "（严禁照搬原题题干或只换几个同义词，必须更换业务场景/案例/参数，检验学习者是否真正迁移掌握）。\n"
                f"{source_block}\n"
                "仅输出合法 JSON：\n"
                '{"question":"新情境变式题干","type":"choice|short_answer","options":["A. ...","B. ...","C. ..."],'
                '"correct_answer":"A（若是choice）","hint":"一条不直接剧透答案的启发式提示",'
                '"reference_answer":"标准核心结论与判断理由","explanation":"为什么这样判断"}'
            )
            from app.services.silent_ai_policy import call_silent_chat

            raw_reply = await call_silent_chat(
                active_provider,
                [{"role": "user", "content": prompt}],
                system_prompt=language_instruction(locale),
                temperature=None,
                base_max_tokens=1200,
                reasoning_max_tokens=2400,
                timeout=45.0,
            )
            ensure_complete_response(active_provider)
            parsed = _extract_json_obj(str(raw_reply))
            cand_q = str(parsed.get("question") or "").strip()
            if cand_q and cand_q != original_text.strip():
                q_type = "choice" if parsed.get("type") == "choice" and isinstance(parsed.get("options"), list) and len(parsed.get("options")) >= 2 else "short_answer"
                variant = {
                    "id": 1,
                    "type": q_type,
                    "is_variant": True,
                    "question": cand_q,
                    "options": [str(o) for o in parsed.get("options", [])[:4]] if q_type == "choice" else None,
                    "correct_answer": str(parsed.get("correct_answer") or "").strip() or None,
                    "hint": str(parsed.get("hint") or variant["hint"]).strip(),
                    "reference_answer": str(parsed.get("reference_answer") or parsed.get("correct_answer") or variant["reference_answer"]).strip(),
                    "explanation": str(parsed.get("explanation") or variant["explanation"] or "").strip() or None,
                    "original_question_excerpt": re.sub(r"\s+", " ", original_text.strip())[:90],
                }
        except Exception as exc:
            logger.debug("Variant question LLM generation fell back deterministically: %s", safe_exception_summary(exc))
        finally:
            if owns_provider:
                from app.ai.base import close_provider_safely

                await close_provider_safely(active_provider)

        return {
            "item_type": "question",
            "concept_lineage": lineage,
            "lineage_step": {
                "prompt": lineage["lineage_prompt"],
                "current_concept": lineage["current"]["name"],
            },
            "variant_question": variant,
            "summary": [lineage["current"]["description"]],
            "questions": [variant],
        }

    from app.services.classroom_interleaving_service import reserved_question_content

    # Prefer the learner's configured chapter bank, without asking a model to
    # rephrase its question or rewrite the answer key.
    row = (await db.execute(
        select(Chapter, Material).options(load_only(Material.id, Material.content_hash, Material.file_hash))
        .join(Material, Chapter.material_id == Material.id)
        .where(Chapter.id == int(task.item_id), Material.user_id == int(user_id))
    )).first()
    if row is None or task.user_id != user_id or task.item_type != 'chapter':
        raise LookupError("章节不存在")
    chapter, material = row
    title = chapter.title
    scope = _review_scope(task, chapter, material)

    lineage = await build_concept_lineage(
        db,
        user_id=user_id,
        chapter_id=chapter.id,
        knowledge_point=chapter.title,
        content_fallback=chapter.title,
    )

    reserved = await reserved_question_content(db, user_id)
    bank = await _chapter_bank(db, user_id, chapter, material, reserved)
    summary = [t("复习章节：{title}", locale, title=title), lineage["lineage_prompt"]]
    if bank:
        return _chapter_content(scope, lineage, summary, bank, 'question_bank')

    chapter_block = wrap_untrusted_context(
        "章节内容",
        f"章节标题：{chapter.title}\n章节内容：\n{(chapter.content or '（无详细内容）')[:6000]}",
        source=f"chapter:{chapter.id}",
    )
    prompt = f"""你是一位专业的学习教练。用户正在进行跨日脉络+变式复测：

{chapter_block}

请生成：
1. 该章节的核心知识点脉络总结（3-4条，每条一句话）
2. 2-3道换情境变式练习题。选择题须有2-6个不同选项和唯一参考答案，简答题须有参考答案。不要在题干或总结中揭晓答案。

返回 JSON 格式：
{{
  "summary": ["知识点1", "知识点2", "知识点3"],
  "questions": [
    {{
      "type": "choice",
      "question": "新情境选择题题干",
      "options": ["A. 选项1", "B. 选项2", "C. 选项3", "D. 选项4"],
      "correct_answer": "A"
    }},
    {{
      "type": "short_answer",
      "question": "新情境简答题题干",
      "reference_answer": "参考答案"
    }}
  ]
}}"""

    active_provider = provider
    owns_provider = False
    try:
        if not (chapter.content or '').strip() or is_spoiler_leak(chapter.content[:6000], reserved.protected):
            raise ValueError('no usable chapter text')
        if active_provider is None:
            from app.ai.factory import AIProviderFactory

            active_provider = await AIProviderFactory.create_provider(
                db=db, scenario="review", user_id=int(user_id)
            )
            owns_provider = True
            # The content route only reads. Scope, lineage and prompt are now detached.
            await db.rollback()
        from app.services.silent_ai_policy import call_silent_chat

        response = await call_silent_chat(
            active_provider,
            [{"role": "user", "content": prompt}],
            system_prompt=language_instruction(locale),
            temperature=None,
            base_max_tokens=2000,
            reasoning_max_tokens=4000,
            timeout=60.0,
        )
        ensure_complete_response(active_provider)
        data = _extract_json_obj(response)
        questions = _practice_questions(data.get('questions'), reserved.protected)
        points = data.get('summary')
        if isinstance(points, list):
            valid = [_text(point, 500) for point in points[:4]]
            summary = list(dict.fromkeys(p for p in valid if p and not is_spoiler_leak(p, reserved.protected))) or summary
        return _chapter_content(scope, lineage, summary, questions, 'free_ai')
    except Exception as exc:
        logger.warning("AI 章节变式复测内容生成降级: %s", safe_exception_summary(exc))
        fallback_q = _fallback_variant_question(
            original_question="",
            knowledge_point=title,
            chapter_title=title,
        )
        return _chapter_content(scope, lineage, summary, [fallback_q], 'self_recall')
    finally:
        if owns_provider:
            from app.ai.base import close_provider_safely

            await close_provider_safely(active_provider)
