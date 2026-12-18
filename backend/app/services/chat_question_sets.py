"""Create and replay practice questions from verified, account-owned material."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import inspect
import json
import logging
import re
from typing import Annotated, Any, Awaitable, Callable, Literal, Sequence
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.i18n import t
from app.models.anki import AnkiCard
from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.chat_ui_block import ChatUIBlock
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.services.chat_artifact_scope import ChatArtifactScope
from app.services.coach_answer_feedback import (
    COACH_L1_EVIDENCE_TIER,
    build_open_scope_key,
)
from app.services.learning_event_service import (
    record_learning_event,
    record_review_completed_event,
    record_review_scheduled_event,
)
from app.services.learning_session_context import LearningScopeNotFound, build_learning_session_context
from app.services.outcome_attempt_service import submit_attempt, submit_first_party_retest
from app.services.outcome_question_service import outcome_questions, question_concepts, scoped_question_chapter
from app.services.outcome_service import policy_for, retest_readiness
from app.services.review_attempts import completed_opportunity
from app.services.review_equivalence import claim_review_opportunity_once, update_review_opportunity_receipt
from app.services.review_lineage_service import apply_recall_rating
from app.services.review_scheduler import apply_review
from app.services.tool_registry import PresentQuestionSetArguments, presentation_argument_refinement
from app.services.transfer_verification_service import display_key, record_transfer_exposure
from app.utils.mutation_lock import lock_user_mutation
from app.utils.sync import _canonical_json
from app.utils.utc import to_db_utc, to_utc, to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

_QSET_SUBMITTED_EVENT = "classroom.question_set.submitted"
_QSET_SOURCE = "chat_question_sets"
_L1_FEEDBACK_SOURCE = "coach_practice_feedback"

QuestionBindingKind = Literal["free_ai", "summary_cited", "anki_card", "wrong_question", "formal_outcome"]
QuestionHintExposure = Literal["none", "light", "heavy", "solution_revealed", "unknown"]

PromptText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
OptionText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class QuestionPrompt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int = Field(gt=0)
    text: PromptText
    format: Literal["free_text", "single_choice", "boolean"] = "free_text"
    options: list[OptionText] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def _validate_format_options(self) -> QuestionPrompt:
        if self.format == "single_choice" and len(self.options) < 2:
            raise ValueError("single_choice requires at least 2 options")
        if self.format == "boolean" and not self.options:
            self.options = ["正确", "错误"]
        return self


class QuestionSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    material_id: int = Field(gt=0)
    chapter_id: int = Field(gt=0)
    question_id: int = Field(gt=0)
    revision: str = Field(pattern=r"^[0-9a-f]{16}$")


class QuestionSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    block_id: UUID
    kind: Literal["question_set"] = "question_set"
    title: str = Field(min_length=1, max_length=80)
    questions: list[QuestionPrompt] = Field(min_length=1, max_length=5)
    source_refs: list[QuestionSource] = Field(default_factory=list, max_length=5)
    action: Literal["append_to_draft"] = "append_to_draft"

    @model_validator(mode="after")
    def _validate_refs(self) -> QuestionSet:
        if self.source_refs and len(self.source_refs) != len(self.questions):
            raise ValueError("source_refs must be empty or match questions length")
        return self


class QuestionItemBinding(BaseModel):
    """Server-authoritative item binding stored in ChatUIBlock.payload (never client-supplied)."""
    model_config = ConfigDict(extra="forbid")
    kind: QuestionBindingKind = "free_ai"
    card_id: int | None = Field(default=None, gt=0)
    wrong_question_id: int | None = Field(default=None, gt=0)
    review_schedule_id: int | None = Field(default=None, gt=0)
    goal_id: int | None = Field(default=None, gt=0)
    task_id: int | None = Field(default=None, gt=0)
    retest_id: int | None = Field(default=None, gt=0)
    question_id: int | None = Field(default=None, gt=0)
    material_id: int | None = Field(default=None, gt=0)
    chapter_id: int | None = Field(default=None, gt=0)
    concept_id: int | None = Field(default=None, gt=0)
    question_revision: str | None = Field(default=None, max_length=64)
    content_revision: str | None = Field(default=None, max_length=64)
    interleave_unit_id: str | None = Field(default=None, max_length=80)
    due_marker: str | None = Field(default=None, max_length=80)
    requires_self_rating: bool = False
    answer_revealed: bool = False
    hint_exposure: QuestionHintExposure = "unknown"


class QuestionPromptV2(QuestionPrompt):
    model_config = ConfigDict(extra="forbid")
    binding: QuestionItemBinding | None = None
    binding_kind: QuestionBindingKind | None = None
    requires_self_rating: bool = False

    @model_validator(mode="after")
    def _sync_binding_flags(self) -> QuestionPromptV2:
        if self.binding is not None:
            self.binding_kind = self.binding.kind
            if self.binding.kind in ("anki_card", "wrong_question"):
                self.requires_self_rating = True
                self.binding.requires_self_rating = True
            else:
                self.requires_self_rating = bool(self.requires_self_rating or self.binding.requires_self_rating)
        return self


class QuestionSetV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[2] = 2
    block_id: UUID
    kind: Literal["question_set"] = "question_set"
    title: str = Field(min_length=1, max_length=80)
    questions: list[QuestionPromptV2] = Field(min_length=1, max_length=5)
    source_refs: list[QuestionSource] = Field(default_factory=list, max_length=5)
    action: Literal["submit_inline", "append_to_draft"] = "submit_inline"

    @model_validator(mode="after")
    def _validate_v2(self) -> QuestionSetV2:
        if len({q.id for q in self.questions}) != len(self.questions):
            raise ValueError("question ids must be unique")
        if self.source_refs and len(self.source_refs) != len(self.questions):
            raise ValueError("source_refs must be empty or match questions length")
        return self

    def public_dump(self) -> dict[str, Any]:
        """Strip server-only bindings before sending UI payload to clients."""
        data = self.model_dump(mode="json")
        if any(q.binding and q.binding.interleave_unit_id for q in self.questions):
            data["natural_interleave"] = True
        for q in data.get("questions", []):
            q.pop("binding", None)
        return data


class QuestionSetItemSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question_id: int = Field(gt=0)
    attempt_id: str = Field(min_length=1, max_length=128)
    answer_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    self_rating: int | None = Field(default=None, ge=0, le=5)
    used_hint: bool | None = None
    hint_exposure: QuestionHintExposure | None = None
    answer_revealed_before_attempt: bool | None = None
    recall_difficulty: Literal["easy", "hard", "forgot"] | None = None


class QuestionSetIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: int = Field(gt=0)
    message_id: int = Field(gt=0)
    block_id: UUID
    version: int = Field(ge=1, le=2)


class SubmitQuestionSetRequest(QuestionSetIdentity):
    items: list[QuestionSetItemSubmission] = Field(min_length=1, max_length=5)


class DisplayQuestionRequest(QuestionSetIdentity):
    question_id: int = Field(gt=0)
    # Visibility of a particular returned feedback block, not the original question.
    feedback_attempt_id: str | None = Field(default=None, min_length=1, max_length=128)


class CreateQuestionSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    goal_id: int | None = Field(default=None, gt=0)
    task_id: int | None = Field(default=None, gt=0)


async def blocks_for_messages(
    db: AsyncSession, user_id: int, conversation_id: int, message_ids: list[int], *, with_practice=False,
) -> dict[int, list[dict]]:
    blocks: dict[int, list[dict]] = defaultdict(list)
    if not settings.CHAT_QUESTION_SETS_ENABLED or not message_ids:
        return blocks
    rows = await db.scalars(select(ChatUIBlock).where(
        ChatUIBlock.user_id == user_id, ChatUIBlock.conversation_id == conversation_id,
        ChatUIBlock.source_message_id.in_(message_ids),
    ).order_by(ChatUIBlock.block_id))
    for row in rows:
        if row.version not in (1, 2) or not isinstance(row.payload, dict):
            continue
        kind = row.payload.get("kind")
        if row.version == 1 and kind == 'teaching_demo':
            from app.services.teaching_demo import valid_demo
            spec = row.payload.get('spec')
            if row.payload.get('block_id') == row.block_id and row.payload.get('version') == 1 and valid_demo(spec):
                blocks[row.source_message_id].append(dict(kind=kind, version=1, block_id=row.block_id, spec=spec))
            continue
        if row.version == 1 and kind == "mindmap":
            from app.services.chat_mindmaps import MindmapBlock
            try:
                mm = MindmapBlock.model_validate(row.payload)
            except ValidationError:
                continue
            if str(mm.block_id) == row.block_id:
                blocks[row.source_message_id].append(mm.model_dump(mode="json"))
            continue
        if row.version == 2:
            try:
                block_v2 = QuestionSetV2.model_validate(row.payload)
            except ValidationError:
                continue
            if str(block_v2.block_id) == row.block_id:
                blocks[row.source_message_id].append(block_v2.public_dump())
            continue
        try:
            block = QuestionSet.model_validate(row.payload)
        except ValidationError:
            continue
        if str(block.block_id) == row.block_id:
            blocks[row.source_message_id].append(block.model_dump(mode="json"))
    if with_practice:
        visible = {(mid, block['block_id']): block for mid, group in blocks.items() for block in group
                   if block.get('kind') == 'question_set' and block.get('action') == 'submit_inline'}
        if visible:
            await _restore_practice_feedback(db, user_id, conversation_id, visible)
    return blocks


async def _restore_practice_feedback(db, uid, conversation_id, visible):
    """Hydrate only owned, submitted classroom work. Do not put feedback in model history."""
    data = LearningEvent.event_data
    receipts = await db.scalars(select(data).where(
        LearningEvent.user_id == uid, LearningEvent.event_type == _QSET_SUBMITTED_EVENT,
        LearningEvent.source == _QSET_SOURCE, data['conversation_id'].as_integer() == conversation_id,
        data['message_id'].as_integer().in_({mid for mid, _ in visible}),
    ).order_by(LearningEvent.id.desc()).limit(250))
    latest = {}
    for entry in receipts:
        key = (entry.get('message_id'), entry.get('block_id'))
        receipt = entry.get('receipt') or {}
        if key in visible and receipt.get('route') == 'l1_coach_feedback':
            latest.setdefault((key, entry.get('question_id')), receipt)
    if not latest:
        return
    answers = await db.execute(select(LearningEvent.id, data).where(
        LearningEvent.user_id == uid, LearningEvent.event_type == 'practice.answered',
        LearningEvent.source == _L1_FEEDBACK_SOURCE,
        LearningEvent.id.in_([r.get('learning_event_id') for r in latest.values()])))
    originals = dict(answers.all())
    for (key, qid), receipt in latest.items():
        original = originals.get(receipt.get('learning_event_id')) or {}
        if (original.get('revoked') or original.get('retracted') or original.get('conversation_id') != conversation_id
                or original.get('block_id') != key[1] or original.get('block_question_id') != qid
                or original.get('attempt_id') != receipt.get('attempt_id')):
            continue
        visible[key].setdefault('saved_practice', []).append({
            'question_id': qid, 'attempt_id': receipt['attempt_id'], 'answer': original['user_answer'],
            'feedback_text': receipt.get('feedback_text') or '原答已保存，可继续讨论你的判断依据。',
        })


async def free_practice_prompts(db, user_id: int, conversation_id: int, message_id: int) -> list[str]:
    """Only visible, AI-authored exercises. Never replay a bank or scheduled review as chat."""
    blocks = await blocks_for_messages(db, user_id, conversation_id, [message_id])
    return ["\n".join([q["text"], *q.get("options", [])])
            for block in blocks.get(message_id, []) if block.get("kind") == "question_set"
            for q in block["questions"] if q.get("binding_kind") == "free_ai"]


async def create_question_set(db: AsyncSession, user_id: int, conversation_id: int, request: CreateQuestionSet) -> int:
    await lock_user_mutation(db, user_id)
    conversation = await db.scalar(select(ChatConversation).where(
        ChatConversation.user_id == user_id, ChatConversation.id == conversation_id,
    ).with_for_update())
    if conversation is None:
        raise HTTPException(404, "对话不存在")
    if conversation.is_archived:
        raise HTTPException(409, "请先恢复该对话")

    existing = await db.get(ChatUIBlock, (conversation_id, str(request.request_id)))
    if existing is not None:
        return existing.source_message_id

    try:
        context = await build_learning_session_context(
            db, user_id, goal_id=request.goal_id, task_id=request.task_id, include_preferences=False,
        )
    except LearningScopeNotFound as exc:
        raise HTTPException(404, "学习目标或任务不存在") from exc
    goal_summary = context["goal_summary"]
    if not goal_summary or goal_summary["status"] != "active":
        raise HTTPException(409, "请在学习路线图里选择一个进行中的目标")
    if (context.get('teaching_move') or {}).get('move') == 'independent_check':
        from app.services.learning_focus_service import open_verifications
        if await open_verifications(db, user_id, utc_now_db(), goal_id=goal_summary['id'], task_id=request.task_id):
            raise HTTPException(409, '请先在原入口完成独立核验。')
    goal = await db.get(Goal, goal_summary["id"])
    active_task = context["active_task"]
    task = await db.get(Task, active_task["id"]) if active_task else None
    policy = await policy_for(db, user_id, goal.id)
    material_id = (policy.source_material_id if policy else None) or goal.material_id
    query = (
        select(Question, Material.id.label("material_id"))
        .join(Chapter, Chapter.id == Question.chapter_id)
        .join(Material, Material.id == Chapter.material_id)
        .where(Question.user_id == user_id, Material.user_id == user_id,
               Question.question_type.in_(("short_answer", "essay")),
               func.length(func.trim(Question.content)).between(1, 1200))
    )
    chapter_id = await scoped_question_chapter(db, user_id, task, goal, policy)
    if chapter_id is not None:
        query = query.where(Question.chapter_id == chapter_id)
    if material_id is not None:
        query = query.where(Material.id == material_id)
    elif chapter_id is None:
        raise HTTPException(409, "请先给目标关联带有练习题的学习资料")

    from app.services.classroom_interleaving_service import reserved_question_content

    reserved = await reserved_question_content(db, user_id)
    candidates = (await db.execute(query.order_by(Question.id).limit(16))).all()
    rows = [(q, mid) for q, mid in candidates if q.content.strip() and not reserved.overlaps(q)][:4]
    if not rows:
        raise HTTPException(409, "关联资料里还没有可用的简答题")
    result = await create_submittable_question_set(
        db, user_id, conversation_id,
        block_id=request.request_id,
        title="独立练习",
        questions=[QuestionPromptV2(id=q.id, text=q.content, binding=QuestionItemBinding(
            kind="summary_cited", material_id=mid, chapter_id=q.chapter_id, question_id=q.id,
            goal_id=goal.id, task_id=task.id if task else None, content_revision=_content_revision(q),
        )) for q, mid in rows],
        source_refs=[
            QuestionSource(material_id=mid, chapter_id=q.chapter_id, question_id=q.id,
                           revision=sha256(q.content.encode()).hexdigest()[:16])
            for q, mid in rows
        ],
    )
    return result["message_id"]


def coach_question_block_id(user_id: int, conversation_id: int, turn_id: str) -> UUID:
    """One practice slot per owned turn, shared by bank, native and text candidates."""
    return uuid5(NAMESPACE_URL, _canonical_json(["coach-question-set", user_id, conversation_id, turn_id]))


def _refine(error: str, message: str) -> dict[str, str]:
    return {"status": "needs_refinement", "error": error, "message": message}


def _option_error(index: int, fmt: str, options: list[str]) -> dict[str, str] | None:
    path = f"questions[{index}].options"
    if fmt == "free_text" and options:
        return _refine("unexpected_options", f"{path}：free_text 简答不能带选项，请核对 format。")
    if fmt == "single_choice" and not 2 <= len(options) <= 6:
        return _refine("invalid_option_count", f"{path}：single_choice 单选请提供 2–6 个不同的完整选项。")
    if fmt == "boolean" and options and len(options) != 2:
        return _refine("invalid_option_count", f"{path}：boolean 判断请提供正误两项，或省略 options 使用默认正误项。")
    seen: dict[str, int] = {}
    for i, option in enumerate(options):
        # QuestionSetCard renders the letter separately; compare the visible choices.
        label = re.sub(rf"^{chr(65 + i)}[.、:：)）．]\s*", "", option, flags=re.I) if fmt == "single_choice" else option
        key = " ".join(label.split()).casefold()
        if not key or len(option) > 240:
            return _refine("invalid_option", f"{path}[{i}]：第 {i + 1} 个选项请填写 1–240 字非空内容。")
        if key in seen:
            return _refine("duplicate_option", f"{path}[{i}]：与第 {seen[key] + 1} 个选项重复，请改为不同内容。")
        seen[key] = i
    return None


def _coach_prompts(
    candidate: PresentQuestionSetArguments, expected_format: str | None, expected_count: int | None,
) -> list[QuestionPromptV2] | dict[str, str]:
    from app.services.question_action import QuestionAction, validate_question_values

    if not candidate.title.strip():
        return _refine("invalid_title", "title：请提供非空标题或省略此字段。")
    if expected_count is not None and len(candidate.questions) != expected_count:
        return _refine("question_count_mismatch", f"questions：请按要求一次提供 {expected_count} 道题，单卡限 1–5 题。")
    questions = []
    for i, item in enumerate(candidate.questions):
        path = f"questions[{i}]"
        text = item.text.strip()
        if not text:
            return _refine("invalid_text", f"{path}.text：请填写非空题干。")
        fmt = item.format
        options = [opt.strip() for opt in item.options]
        if "format" not in item.model_fields_set and options:
            if expected_format != "single_choice":
                return _refine("format_required", f"{path}.format：有选项时请明确指定 single_choice 或 boolean。")
            fmt = "single_choice"
        if expected_format is not None and fmt != expected_format:
            return _refine("format_mismatch", f"{path}.format：请按要求指定 {expected_format} 并提供匹配的选项。")
        if error := _option_error(i, fmt, options):
            return error
        questions.append({"text": text, "format": fmt, "options": options})
    # Native chat tools can be called outside an explicit action. Enforce the
    # same content rules (answer markers, repeated stems, true/false pairs).
    try:
        validated = validate_question_values(
            {"title": candidate.title, "questions": questions},
            QuestionAction(format=expected_format, count=len(questions)),
        )
    except ValueError as exc:
        return _refine("invalid_question_content", str(exc))
    return [QuestionPromptV2(id=i, **item, binding=QuestionItemBinding(kind="free_ai"))
            for i, item in enumerate(validated["questions"], 1)]


async def _stored_coach_questions(
    db: AsyncSession, user_id: int, conversation_id: int, message_id: int, block_id: UUID,
) -> QuestionSetV2 | None:
    row = await db.get(ChatUIBlock, (conversation_id, str(block_id)))
    if row is None:
        return None
    if row.user_id != user_id or row.source_message_id != message_id or row.version != 2:
        raise ValueError("question_set_identity_conflict")
    try:
        block = QuestionSetV2.model_validate(row.payload)
    except ValidationError as exc:
        raise ValueError("question_set_identity_conflict") from exc
    if (block.block_id != block_id or block.action != "submit_inline"
            or any(q.binding_kind not in (None, "free_ai", "summary_cited") or _option_error(i, q.format, q.options)
                   for i, q in enumerate(block.questions))):
        raise ValueError("question_set_identity_conflict")
    return block


async def _protected_question_error(db: AsyncSession, user_id: int, prompts: list[QuestionPromptV2]) -> dict | None:
    from app.services.classroom_interleaving_service import reserved_question_content
    from app.services.learning_closure import is_spoiler_leak

    protected = (await reserved_question_content(db, user_id)).protected
    for i, prompt in enumerate(prompts):
        if (any(prompt.text.casefold() == value.strip().casefold() for value in protected)
                or is_spoiler_leak("\n".join([prompt.text, *prompt.options]), protected)):
            return _refine("reserved_question", f"questions[{i}]：请另拟一道同主题练习，不要复用保留题或解答。")
    return None


async def create_coach_question_set(
    user_id: int,
    conversation_id: int | None,
    turn_id: str,
    values: dict,
    *,
    sessionmaker=None,
    expected_format: str | None = None,
    expected_count: int | None = None,
    conversion_message_id: int | None = None,
    scope: ChatArtifactScope | None = None,
) -> dict:
    """Attach an AI-authored interactive question form card to the active assistant reply."""
    if not settings.CHAT_QUESTION_SETS_ENABLED:
        return {"status": "disabled"}
    if not conversation_id or not turn_id or user_id <= 0:
        raise ValueError("owned_chat_turn_required")
    block_id = coach_question_block_id(user_id, conversation_id, turn_id)

    if sessionmaker is None:
        from app.database import async_session_maker
        sessionmaker = async_session_maker

    async with sessionmaker() as db:
        await lock_user_mutation(db, user_id)
        conv = await db.scalar(select(ChatConversation).where(
            ChatConversation.id == conversation_id, ChatConversation.user_id == user_id,
        ))
        if conv is None or conv.is_archived:
            raise ValueError("conversation_not_available")
        assistant = await db.scalar(select(ChatMessage).where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.turn_id == turn_id,
            ChatMessage.role == "assistant",
        ).order_by(ChatMessage.id.desc()))
        if assistant is None:
            raise ValueError("assistant_message_not_found")
        if conversion_message_id is not None:
            # Re-check under the mutation lock. A history edit between the offer
            # lookup and this transaction must invalidate the conversion.
            from app.services.question_action import allows_text_card_offer, text_card_candidate
            turn = await db.get(ChatTurn, turn_id)
            original = await db.scalar(select(ChatMessage.content).where(
                ChatMessage.conversation_id == conversation_id, ChatMessage.turn_id == turn_id,
                ChatMessage.role == 'user', ChatMessage.status == 'completed'))
            if (not turn or turn.user_id != user_id or turn.conversation_id != conversation_id
                    or turn.status != 'completed' or assistant.status != 'completed'
                    or not original or not allows_text_card_offer(original)
                    or assistant.id != conversion_message_id
                    or json.loads(turn.context_diagnostics or '{}').get('question_card_offer')
                    != sha256(assistant.content.encode()).hexdigest()
                    or text_card_candidate(assistant.content) != values):
                raise HTTPException(409, '这条消息不能转换为练习题卡')
            other = await db.scalar(select(ChatUIBlock.block_id).where(
                ChatUIBlock.user_id == user_id, ChatUIBlock.conversation_id == conversation_id,
                ChatUIBlock.source_message_id == assistant.id, ChatUIBlock.block_id != str(block_id)))
            if other:
                raise HTTPException(409, '这条消息不能转换为练习题卡')
        existing = await _stored_coach_questions(db, user_id, conversation_id, assistant.id, block_id)
        if existing is not None:
            if ((expected_count is not None and len(existing.questions) != expected_count)
                    or (expected_format and any(q.format != expected_format for q in existing.questions))):
                return {"status": "conflict", "error": "question_set_target_conflict",
                        "message": "本轮已有不同题型或题数的题卡，请保留原题与原答，另起一轮出题。"}
            title, prompts = existing.title, existing.questions
        else:
            try:
                candidate = PresentQuestionSetArguments.model_validate(values)
            except ValidationError as exc:
                return presentation_argument_refinement("present_question_set", exc)
            prompts = _coach_prompts(candidate, expected_format, expected_count)
            if isinstance(prompts, dict):
                return prompts
            if error := await _protected_question_error(db, user_id, prompts):
                return error
            title = candidate.title.strip()
            if scope is not None:
                await scope.verify(db, conv)
            for prompt in prompts:
                prompt.binding.material_id = scope.material_id if scope is not None else conv.material_id
                prompt.binding.chapter_id = scope.chapter_id if scope is not None else conv.chapter_id
            await create_submittable_question_set(db, user_id, conversation_id, title=title, questions=prompts,
                                                  source_message_id=assistant.id, block_id=block_id)
            await db.commit()

    return {
        "status": "presented",
        "block_id": str(block_id),
        "title": title,
        "question_count": len(prompts),
        "instruction": "本轮题卡已生成。正文仅简短引导作答，不再重复出题、增加追问或透露答案。",
    }


def _content_revision(source: Question | AnkiCard) -> str:
    fields = ([source.front, source.back, source.concept_id] if isinstance(source, AnkiCard)
              else [source.question_type, source.content, source.options, source.answer])
    return sha256(_canonical_json([source.id, source.chapter_id, *fields]).encode()).hexdigest()


async def _owned_question(db: AsyncSession, uid: int, question_id: int) -> Question:
    question = await db.scalar(select(Question).join(Chapter, Chapter.id == Question.chapter_id)
                               .join(Material, Material.id == Chapter.material_id)
                               .where(Question.id == question_id, Question.user_id == uid, Material.user_id == uid)
                               .execution_options(populate_existing=True))
    if question is None:
        raise HTTPException(404, "题源不存在")
    return question


async def _verify_and_snapshot_binding(
    db: AsyncSession,
    user_id: int,
    binding: QuestionItemBinding,
    prompt: QuestionPromptV2,
) -> QuestionItemBinding:
    """Validate ownership and capture immutable server snapshots for v2 item bindings."""
    uid = int(user_id)
    data = binding.model_dump()

    if binding.kind == 'summary_cited' and binding.question_id and binding.content_revision and binding.task_id:
        # A local practice card can carry a task without a goal. Resolve both
        # and the concept through the actual bank, never the model's labels.
        task_goal = (await db.execute(select(Task, Goal).join(Goal, Goal.id == Task.goal_id).where(
            Task.id == binding.task_id, Goal.user_id == uid))).one_or_none()
        if not task_goal or binding.goal_id not in (None, task_goal.Goal.id):
            raise HTTPException(404, '绑定的学习任务不存在')
        task, goal = task_goal
        sources = await outcome_questions(db, uid, task, goal, await policy_for(db, uid, goal.id),
                                          question_id=binding.question_id)
        if sources:
            source = sources[0]
            if (_content_revision(source.question) != binding.content_revision
                    or source.question.content.strip() != prompt.text):
                raise HTTPException(409, '原题已更新，请重新出题')
            concepts = await question_concepts(db, uid, source)
            data.update(goal_id=goal.id, material_id=source.material_id, chapter_id=source.question.chapter_id,
                        question_revision=source.revision, concept_id=concepts[0] if len(concepts) == 1 else None)
        else:
            data.update(concept_id=None, question_revision=None)
    if binding.kind in ("free_ai", "summary_cited"):
        return QuestionItemBinding.model_validate(data)

    if binding.kind == "anki_card":
        if binding.card_id is None:
            raise HTTPException(422, "anki_card binding requires card_id")
        card = await db.scalar(
            select(AnkiCard).where(
                AnkiCard.id == int(binding.card_id),
                AnkiCard.user_id == uid,
                AnkiCard.retracted_at.is_(None),
            )
        )
        if card is None:
            raise HTTPException(404, "绑定的记忆卡不存在")
        if prompt.text != card.front.strip() or prompt.options:
            raise HTTPException(409, "复习题面与记忆卡不一致")
        data["content_revision"] = _content_revision(card)
        data["due_marker"] = to_utc_iso(card.due_at)
        if data.get("chapter_id") is None and card.chapter_id is not None:
            data["chapter_id"] = int(card.chapter_id)
        if data.get("concept_id") is None and card.concept_id is not None:
            data["concept_id"] = int(card.concept_id)
        data["requires_self_rating"] = True
        return QuestionItemBinding.model_validate(data)

    if binding.kind == "wrong_question":
        if binding.wrong_question_id is None:
            raise HTTPException(422, "wrong_question binding requires wrong_question_id")
        wrong = await db.scalar(
            select(WrongQuestion).where(
                WrongQuestion.id == int(binding.wrong_question_id),
                WrongQuestion.user_id == uid,
                WrongQuestion.retracted_at.is_(None),
            )
        )
        if wrong is None:
            raise HTTPException(404, "绑定的错题不存在")
        review = await db.scalar(
            select(ReviewSchedule).where(
                ReviewSchedule.user_id == uid,
                ReviewSchedule.item_type == "question",
                ReviewSchedule.item_id == int(wrong.id),
            )
        )
        if review is None or review.is_archived or review.status != "pending":
            raise HTTPException(409, "错题没有可用复习计划")
        question = await _owned_question(db, uid, wrong.question_id)
        original = _bank_prompt(prompt.id, question)
        if prompt.text != original.text or (prompt.options and prompt.options != original.options):
            raise HTTPException(409, "错题题面或选项与题源不一致")
        prompt.format, prompt.options = original.format, original.options
        data["chapter_id"] = question.chapter_id
        data["content_revision"] = _content_revision(question)
        data["review_schedule_id"] = int(review.id)
        data["due_marker"] = to_utc_iso(review.scheduled_date)
        data["question_id"] = int(wrong.question_id)
        if data.get("concept_id") is None and wrong.concept_id is not None:
            data["concept_id"] = int(wrong.concept_id)
        data["requires_self_rating"] = True
        return QuestionItemBinding.model_validate(data)

    # formal_outcome: verify goal, task, optional retest, and live outcome question revision.
    if binding.goal_id is None or binding.task_id is None or binding.question_id is None:
        raise HTTPException(422, "formal_outcome binding requires goal_id, task_id, and question_id")
    goal = await db.scalar(select(Goal).where(Goal.id == int(binding.goal_id), Goal.user_id == uid))
    if goal is None:
        raise HTTPException(404, "绑定的学习目标不存在")
    task = await db.scalar(select(Task).where(Task.id == int(binding.task_id), Task.goal_id == goal.id))
    if task is None:
        raise HTTPException(404, "绑定的学习任务不存在")
    if binding.retest_id is not None:
        retest = await db.scalar(
            select(OutcomeRetest).where(
                OutcomeRetest.id == int(binding.retest_id),
                OutcomeRetest.user_id == uid,
                OutcomeRetest.goal_id == goal.id,
                OutcomeRetest.task_id == task.id,
            )
        )
        if retest is None:
            raise HTTPException(404, "绑定的复测不存在")
        if (retest.status != "scheduled" or retest.question_id != binding.question_id
                or not (await retest_readiness(db, retest))["ready"]):
            raise HTTPException(409, "复测尚未开放或题源不匹配")
    policy = await policy_for(db, uid, goal.id)
    sources = await outcome_questions(
        db, uid, task, goal, policy, question_id=int(binding.question_id),
    )
    if not sources:
        raise HTTPException(404, "绑定的正式题源不存在")
    source = sources[0]
    if binding.question_revision and binding.question_revision != source.revision:
        raise HTTPException(409, "题源版本已更新，请刷新题目")
    if binding.retest_id and (retest.source_ref or {}).get("revision") != source.revision:
        raise HTTPException(409, "复测题源版本已更新")
    original = _bank_prompt(prompt.id, source.question)
    if prompt.text != original.text or (prompt.options and prompt.options != original.options):
        raise HTTPException(409, "正式题题面或选项与题源不一致")
    prompt.format, prompt.options = original.format, original.options
    data["question_revision"] = source.revision
    data["material_id"] = int(source.material_id)
    data["chapter_id"] = int(source.question.chapter_id)
    concepts = await question_concepts(db, uid, source)
    data["concept_id"] = concepts[0] if len(concepts) == 1 else None
    return QuestionItemBinding.model_validate(data)


def _bank_prompt(local_id: int, question: Question) -> QuestionPrompt:
    options = question.options if question.question_type == "choice" else None
    if options and (not isinstance(options, list) or not all(isinstance(o, str) for o in options)):
        raise HTTPException(409, "题源选项不适合展示")
    try:
        return QuestionPrompt(id=local_id, text=question.content,
                              format="single_choice" if options else "free_text", options=options or [])
    except ValidationError as exc:
        raise HTTPException(409, "题源不适合在题卡中完整展示") from exc


def _question_set_result(block: QuestionSetV2, conversation_id: int, message_id: int) -> dict[str, Any]:
    return {
        "block_id": str(block.block_id),
        "message_id": int(message_id),
        "conversation_id": int(conversation_id),
        "version": 2,
        "block": block.public_dump(),
    }


async def create_submittable_question_set(
    db: AsyncSession,
    user_id: int,
    conversation_id: int,
    *,
    title: str,
    questions: Sequence[QuestionPromptV2 | dict[str, Any]],
    source_refs: Sequence[QuestionSource | dict[str, Any]] = (),
    source_message_id: int | None = None,
    block_id: UUID | None = None,
    action: Literal["submit_inline", "append_to_draft"] = "submit_inline",
) -> dict[str, Any]:
    """Create a server-authoritative v2 question set block supporting one-click inline submit."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)
    conversation = await db.scalar(
        select(ChatConversation).where(
            ChatConversation.user_id == uid,
            ChatConversation.id == int(conversation_id),
        )
    )
    if conversation is None:
        raise HTTPException(404, "对话不存在")
    if conversation.is_archived:
        raise HTTPException(409, "请先恢复该对话")

    verified_prompts: list[QuestionPromptV2] = []
    chapter_task = None
    checked_chapter = False
    for raw_q in questions:
        prompt = raw_q.model_copy(deep=True) if isinstance(raw_q, QuestionPromptV2) else QuestionPromptV2.model_validate(raw_q)
        if prompt.binding is not None:
            binding = prompt.binding
            if (binding.kind == 'summary_cited' and not binding.task_id and not binding.goal_id
                    and binding.chapter_id and conversation.chapter_id == binding.chapter_id
                    and conversation.material_id == binding.material_id and binding.question_id):
                # A chapter by itself is not a goal. Only use a unique active
                # task explicitly bound to this exact classroom and book.
                if not checked_chapter:
                    from app.services.learning_handoff_service import HandoffError, resolve_handoff_scope

                    checked_chapter = True
                    try:
                        linked, _ = await resolve_handoff_scope(db, uid, conversation_id=conversation.id)
                    except HandoffError:
                        linked = None
                    if linked:
                        tasks = list(await db.scalars(select(Task.id).where(
                            Task.goal_id == linked.id, Task.chapter_id == binding.chapter_id,
                            Task.status == 'in_progress').limit(2)))
                        if len(tasks) == 1:
                            chapter_task = tasks[0]
                binding.task_id = chapter_task
            snap = await _verify_and_snapshot_binding(db, uid, prompt.binding, prompt)
            prompt = prompt.model_copy(update={"binding": snap})._sync_binding_flags()
        verified_prompts.append(prompt)

    parsed_refs = [
        ref if isinstance(ref, QuestionSource) else QuestionSource.model_validate(ref)
        for ref in source_refs
    ]
    bid = block_id or uuid4()
    block = QuestionSetV2(
        version=2,
        block_id=bid,
        title=title.strip()[:80] or "随堂练习",
        questions=verified_prompts,
        source_refs=parsed_refs,
        action=action,
    )

    if source_message_id is not None:
        message = await db.scalar(
            select(ChatMessage).where(
                ChatMessage.id == int(source_message_id),
                ChatMessage.conversation_id == int(conversation_id),
                ChatMessage.role == "assistant",
            )
        )
        if message is None:
            raise HTTPException(404, "来源消息不存在")
        if message.turn_id and bid == coach_question_block_id(uid, conversation_id, message.turn_id):
            # A local bank selection can race the tool path. Only ordinary inline
            # practice may use this slot; formal/review bindings have their own flow.
            if not settings.CHAT_QUESTION_SETS_ENABLED:
                raise HTTPException(404, "题卡功能未开启")
            if action != "submit_inline" or any(
                q.binding_kind not in (None, "free_ai", "summary_cited") for q in block.questions
            ):
                raise HTTPException(409, "本轮练习题卡不能替代正式核验或到期复习")
            existing = await _stored_coach_questions(db, uid, conversation_id, message.id, bid)
            if existing is not None:
                return _question_set_result(existing, conversation_id, message.id)
            for i, prompt in enumerate(block.questions):
                if error := _option_error(i, prompt.format, prompt.options):
                    raise HTTPException(422, error["message"])
    else:
        fallback = f"**{block.title}**\n\n" + "\n\n".join(
            f"{idx}. {q.text}" for idx, q in enumerate(block.questions, 1)
        )
        message = ChatMessage(conversation_id=int(conversation_id), role="assistant", content=fallback)
        db.add(message)
        await db.flush()

    db.add(
        ChatUIBlock(
            conversation_id=int(conversation_id),
            block_id=str(block.block_id),
            user_id=uid,
            source_message_id=int(message.id),
            version=2,
            payload=block.model_dump(mode="json"),
        )
    )
    conversation.updated_at = utc_now_db()
    await db.flush()

    return _question_set_result(block, conversation_id, message.id)


def _attempt_dedupe_key(attempt_id: str) -> str:
    clean = attempt_id.strip()
    raw = f"qset_attempt:{clean}"
    if len(raw) <= 160:
        return raw
    return f"qset_attempt:sha256:{sha256(clean.encode('utf-8')).hexdigest()[:32]}"


def _submission_fingerprint(
    request: SubmitQuestionSetRequest,
    item: QuestionSetItemSubmission,
) -> str:
    canonical = _canonical_json({
        "conversation_id": int(request.conversation_id),
        "message_id": int(request.message_id),
        "block_id": str(request.block_id),
        "version": int(request.version),
        "question_id": int(item.question_id),
        "answer_text": item.answer_text.strip(),
        "self_rating": item.self_rating,
        **item.model_dump(exclude_none=True, exclude={"question_id", "attempt_id", "answer_text", "self_rating"}),
    })
    return sha256(canonical.encode("utf-8")).hexdigest()


def _merge_hint_state(
    binding: QuestionItemBinding | None,
    item: QuestionSetItemSubmission,
) -> tuple[QuestionHintExposure, bool | None, bool]:
    """Monotonically merge server-recorded help/reveal with client declarations.

    Client can only declare MORE assistance; it can never downgrade a server-recorded
    hint, answer reveal, or unknown help state to ``"none"``.
    """
    server_revealed = bool(binding.answer_revealed) if binding is not None else False
    client_revealed = item.answer_revealed_before_attempt is True
    server_hint: QuestionHintExposure = binding.hint_exposure if binding is not None else "unknown"
    client_hint: QuestionHintExposure | None = item.hint_exposure

    answer_revealed = (
        server_revealed
        or client_revealed
        or server_hint == "solution_revealed"
        or client_hint == "solution_revealed"
    )
    if answer_revealed:
        return "solution_revealed", True, True

    if server_hint == "heavy" or client_hint == "heavy":
        return "heavy", True, False
    if server_hint == "light" or client_hint == "light" or item.used_hint is True:
        return "light", True, False
    if server_hint == "none" and client_hint in (None, "none") and item.used_hint is not True:
        return "none", False, False
    return "unknown", None, False


async def _claim_original_due(db: AsyncSession, uid: int, binding: QuestionItemBinding,
                              source: AnkiCard | ReviewSchedule, aid: str, now: datetime) -> dict:
    is_card = isinstance(source, AnkiCard)
    kind = "anki_card" if is_card else "review_schedule"
    due = source.due_at if is_card else source.scheduled_date
    marker = binding.due_marker
    if not marker or (not is_card and source.id != binding.review_schedule_id):
        raise HTTPException(409, "复习机会已失效，请刷新")
    if (not due or due > now or to_utc_iso(due) != marker
            or (not is_card and (source.is_archived or source.status != "pending"))):
        # Only a completed claim for this exact opportunity can be replayed. Never
        # create a claim for a future, rescheduled, or archived item.
        old = await completed_opportunity(db, uid, kind, source.id, marker)
        if old:
            return old
        raise HTTPException(409, "复习尚未到期或计划已改变，请刷新")
    return await claim_review_opportunity_once(db, uid, opportunity_kind=kind, opportunity_id=source.id,
                                               due_marker=marker, source=_QSET_SOURCE, attempt_id=aid,
                                               occurred_at=now)


def _display_id(identity: QuestionSetIdentity, qid: int) -> str:
    return str(uuid5(identity.block_id, f"{identity.conversation_id}:{identity.message_id}:{qid}"))


async def _record_execution(db: AsyncSession, uid: int, identity: QuestionSetIdentity,
                            message: ChatMessage, prompt: QuestionPromptV2, *, now: datetime,
                            attempt_id: str | None = None, hint: str | None = None) -> tuple[str, str]:
    """One execution per visible question. Promote a receipt only on a committed answer."""
    binding = prompt.binding or QuestionItemBinding()
    key = f"qset:{identity.conversation_id}:{identity.block_id}:{prompt.id}"
    unit = binding.interleave_unit_id or str(identity.block_id)
    entry = "classroom"
    scope = build_open_scope_key(goal_id=binding.goal_id, material_id=binding.material_id,
                                 chapter_id=binding.chapter_id, conversation_id=identity.conversation_id)
    common = dict(conversation_id=identity.conversation_id, message_id=message.id, turn_id=message.turn_id,
                  block_id=str(identity.block_id), question_id=prompt.id, unit_id=unit, entry=entry)
    await record_learning_event(db, uid, "classroom.unit.started", source=_QSET_SOURCE,
                                payload=common, dedupe_key=f"qset:{identity.conversation_id}:{unit}",
                                goal_id=binding.goal_id, occurred_at=now)
    event = await record_learning_event(
        db, uid, "teaching.execution.receipt", source=_QSET_SOURCE, dedupe_key=key, occurred_at=now,
        goal_id=binding.goal_id, material_id=binding.material_id, chapter_id=binding.chapter_id,
        payload={**common, "receipt_id": key, "scope_key": scope, "decision_version": "v1.2",
                 "strategy": "natural_interleave" if binding.interleave_unit_id else "question_set",
                 "action_id": key, "goal_id": binding.goal_id, "capability_id": binding.concept_id,
                 "difficulty_band": "unknown", "planned_in_prompt": False,
                 "question_displayed": True, "reply_completed": message.status == "completed",
                 "stream_interrupted": message.status != "completed", "execution_evidence_verified": True,
                 "hint_exposure": "solution_revealed" if binding.answer_revealed else binding.hint_exposure,
                 "answer_revealed_before_attempt": binding.answer_revealed, "learner_attempted": False},
    )
    if attempt_id and not event["payload"].get("learner_attempted"):
        row = await db.get(LearningEvent, event["id"])
        row.event_data = {**row.event_data, "learner_attempted": True, "attempt_id": attempt_id,
                          "attempted_at": to_utc_iso(now), "hint_exposure": hint,
                          "answer_revealed_before_attempt": hint == "solution_revealed"}
    return unit, entry


async def record_question_display(db: AsyncSession, uid: int, request: DisplayQuestionRequest) -> dict:
    await lock_user_mutation(db, uid)
    block, message = await _load_question_set(db, uid, request)
    prompt = next((p for p in block.questions if p.id == request.question_id), None)
    if not isinstance(prompt, QuestionPromptV2) or block.action != "submit_inline":
        raise HTTPException(404, "题目不存在")
    now = utc_now_db()
    if request.feedback_attempt_id:
        # A delayed/repeated visibility acknowledgement cannot replace the
        # original display time or promote a different card/answer/version.
        row = await db.scalar(select(LearningEvent).where(
            LearningEvent.user_id == uid, LearningEvent.event_type == _QSET_SUBMITTED_EVENT,
            LearningEvent.source == _QSET_SOURCE,
            LearningEvent.dedupe_key == _attempt_dedupe_key(request.feedback_attempt_id)))
        data = row.event_data if row else {}
        receipt = data.get('receipt') or {}
        identity = request.model_dump(mode='json', exclude={'feedback_attempt_id'})
        if (message.status != 'completed' or not row or data.get('revoked') or data.get('retracted')
                or not all(data.get(k) == v for k, v in identity.items())
                or data.get('attempt_id') != request.feedback_attempt_id
                or receipt.get('attempt_id') != request.feedback_attempt_id or receipt.get('committed') is not True
                or receipt.get('status') != 'submitted' or not receipt.get('feedback_text')
                or data.get('feedback_delivered') is not True):
            raise HTTPException(404, '讲评不存在')
        if not data.get('feedback_shown_at'):
            row.event_data = {**data, 'feedback_shown_at': to_utc_iso(now),
                              'feedback_digest': sha256(receipt['feedback_text'].encode()).hexdigest()}
        await db.commit()
        return {'ok': True}
    await _record_execution(db, uid, request, message, prompt, now=now)
    binding = prompt.binding or QuestionItemBinding()
    did = _display_id(request, prompt.id)
    await record_transfer_exposure(
        db, uid, goal_id=binding.goal_id, task_id=binding.task_id, prompt_text=prompt.text,
        capability_ids=[binding.concept_id] if binding.concept_id else [], question_id=binding.question_id,
        revision=binding.question_revision, retest_id=binding.retest_id, observed_at=now,
        solution_exposed=binding.answer_revealed or binding.hint_exposure == "solution_revealed",
        hint_exposure=binding.hint_exposure, source=_QSET_SOURCE,
        dedupe_key=display_key(binding.task_id, did) if binding.task_id else f"qset-display:{did}",
    )
    await db.commit()
    return {"ok": True}


def _default_item_feedback(receipt: dict[str, Any], locale: str = 'zh-CN') -> str:
    route = receipt.get("route")
    if route == "formal_outcome":
        if receipt.get("passed") is True:
            credited = receipt.get("credited_review_event_ids") or []
            if credited:
                return t("独立核验通过，已同步核销 {count} 项等价到期复习。", locale, count=len(credited))
            return t("独立核验通过，结果已记入正式能力记录。", locale)
        if receipt.get("passed") is False:
            return t("与题库标准答案不一致，请核对关键判断并重试或查看补学建议。", locale)
        return t("作答已提交，当前处于待核验状态（含提示或非客观题不授予独立通过）。", locale)
    if route in ("ordinary_anki_card", "ordinary_wrong_question"):
        if receipt.get("already_scheduled"):
            return t("该复习机会已调度完成，本次保留原到期计划，不重复更新。", locale)
        return t("已完成本项复习并按你的自评更新下次复习间隔。", locale)
    return t("本题只作随堂练习。", locale)


def _bank_choice_feedback(question: Question, prompt: QuestionPrompt, answer: str) -> dict:
    """Only a unique keyed selection can use the bank's public explanation."""
    from app.services.outcome_question_service import public_explanation
    from app.services.outcome_service import objective_answer_matches

    if (prompt.format != 'single_choice' or prompt.options != question.options or not question.answer
            or question.question_type not in ('choice', 'single_choice')):
        return {}
    explanation = (public_explanation(question) or '').strip()
    if not explanation or len(explanation) > 500:
        return {}
    probe = Question(question_type='choice', options=prompt.options, answer=question.answer)
    expected = [opt for opt in prompt.options if objective_answer_matches(probe, opt)]
    # Match exactly what the UI renders, including its normalized prefix for legacy banks.
    selected = []
    for i, opt in enumerate(prompt.options):
        letter = chr(65 + i)
        label = re.sub(rf'^{letter}[.、:：)）．]\s*', '', opt, flags=re.I)
        if answer in (opt, label, f'{letter}. {label}', letter):
            selected.append(opt)
    if len(expected) != 1 or len(selected) != 1:
        return {}
    return dict(choice_match=expected == selected, bank_explanation=explanation)


def _targeted_feedback(data: dict, locale: str = 'zh-CN') -> str:
    answer = data["user_answer"][:100]
    if data.get('choice_match') is not None and data.get('bank_explanation'):
        verdict = t("这次选对了。" if data['choice_match'] else "这次选择与题库答案不符。", locale)
        return t("第 {question_index} 题：你答「{answer}」。{comparison} {feedback}", locale,
                 question_index=data['question_index'], answer=answer,
                 comparison=verdict + data['bank_explanation'], feedback=_default_item_feedback(data, locale))
    if data["reference"]:
        comparison = t("请对照原题要点：{reference}", locale, reference=data['reference'][:240])
    elif data["options"]:
        comparison = t("对照题干的限定条件，检查你的选项与其他选项的关键差别。", locale)
    else:
        comparison = t("回看「{question}」，检查这句话是否说明了成立条件和理由。", locale,
                       question=data['question'][:80])
    return t("第 {question_index} 题：你答「{answer}」。{comparison} {feedback}", locale,
             question_index=data['question_index'], answer=answer, comparison=comparison,
             feedback=_default_item_feedback(data, locale))


def coach_feedback_generator(db: AsyncSession, uid: int, locale: str = 'zh-CN'):
    """Lazy: provider lookup and network I/O both happen after the answers have committed."""
    async def generate(data: dict) -> str:
        from app.services.practice_coaching import review_answer

        if data["route"] == "formal_outcome" or (data.get('choice_match') is not None and data.get('bank_explanation')):
            return _targeted_feedback(data, locale)
        try:
            result = await review_answer(db, uid, question=data['question'], user_answer=data['user_answer'],
                                         reference=data['reference'], options=data['options'])
        except ValueError:
            await db.rollback()
            return _targeted_feedback(data, locale)
        data['teaching_move'] = result['move']
        return t("第 {question_index} 题：{feedback} {status}", locale,
                 question_index=data['question_index'], feedback=result['feedback'],
                 status=_default_item_feedback(data, locale))
    return generate


async def _load_question_set(db: AsyncSession, uid: int, request: QuestionSetIdentity):
    if not settings.CHAT_QUESTION_SETS_ENABLED:
        raise HTTPException(404, "题卡功能未开启")
    row = (await db.execute(select(ChatUIBlock, ChatMessage, ChatConversation.is_archived)
                            .join(ChatConversation, ChatConversation.id == ChatUIBlock.conversation_id)
                            .join(ChatMessage, ChatMessage.id == ChatUIBlock.source_message_id)
                            .where(ChatUIBlock.conversation_id == request.conversation_id,
                                   ChatUIBlock.user_id == uid, ChatConversation.user_id == uid,
                                   ChatUIBlock.block_id == str(request.block_id),
                                   ChatMessage.id == request.message_id, ChatMessage.role == "assistant",
                                   ChatMessage.conversation_id == request.conversation_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "题卡不存在或无权访问")
    stored, message, archived = row
    if archived or stored.version != request.version:
        raise HTTPException(409, "对话已归档或题卡版本不匹配")
    try:
        block = (QuestionSetV2 if stored.version == 2 else QuestionSet).model_validate(stored.payload)
    except ValidationError as exc:
        raise HTTPException(409, "题卡数据已失效") from exc
    if block.block_id != request.block_id:
        raise HTTPException(409, "题卡标识不一致")
    return block, message


async def submit_question_set_answers(
    db: AsyncSession,
    user_id: int,
    request: SubmitQuestionSetRequest,
    *,
    now: datetime | None = None,
    feedback_generator: Callable[[dict[str, Any]], Awaitable[str] | str] | None = None,
    locale: str = 'zh-CN',
) -> dict[str, Any]:
    """One-click versioned inline QuestionSet submission with 3-way dispatch & fault isolation.

    Security & correctness invariants:
    - Reconstructs question prompts & item bindings STRICTLY from server-stored
      ``ChatUIBlock`` / ``ChatMessage`` keyed by ``(user_id, conversation_id, message_id,
      block_id, version)``. Never trusts client-supplied answer keys or bindings.
    - Per-item idempotency by ``attempt_id``: exact retry returns cached receipt without
      double scoring/scheduling; reusing ``attempt_id`` with a different answer/card raises 409.
    - Supports partial submission (unanswered questions remain untouched).
    - 3-way dispatch (D19):
        1. Free/AI/summary-cited -> L1 coach feedback ONLY (never L2 or FSRS).
        2. Bound ordinary due AnkiCard / WrongQuestion -> existing scheduling with explicit
           user self-rating (never fabricated) and anti-double-schedule guard.
        3. Bound formal first-party outcome question -> server verifies revision, attempt
           identity, hint/reveal state, and actual unlock date via ``outcome_attempt_service``
           + ``review_equivalence``.
    - Phase-1 domain commit completes BEFORE Phase-2 feedback generation, so feedback
      generation failures NEVER roll back committed submissions or trigger double-submit.
    """
    uid = int(user_id)

    seen_qids: set[int] = set()
    seen_aids: set[str] = set()
    for item in request.items:
        if item.question_id in seen_qids:
            raise HTTPException(422, f"同一请求中包含重复题号 #{item.question_id}")
        seen_qids.add(item.question_id)
        aid = item.attempt_id.strip()
        if not aid:
            raise HTTPException(422, "attempt_id 不能为空")
        if aid in seen_aids:
            raise HTTPException(422, f"同一请求中包含重复作答编号 {aid}")
        seen_aids.add(aid)

    await lock_user_mutation(db, uid)

    parsed_block, source_message = await _load_question_set(db, uid, request)

    prompts_by_id: dict[int, tuple[int, QuestionPrompt | QuestionPromptV2]] = {
        int(q.id): (idx, q) for idx, q in enumerate(parsed_block.questions)
    }
    for item in request.items:
        if int(item.question_id) not in prompts_by_id:
            raise HTTPException(404, f"题目 #{item.question_id} 不在该题卡中")

    # Pre-check per-item idempotency & conflicts across the entire batch before mutating.
    replayed_by_qid: dict[int, dict[str, Any]] = {}
    replayed_event_ids: list[int] = []
    fingerprints_by_qid: dict[int, str] = {}
    for item in request.items:
        fp = _submission_fingerprint(request, item)
        fingerprints_by_qid[int(item.question_id)] = fp
        existing = await db.scalar(
            select(LearningEvent)
            .where(
                LearningEvent.user_id == uid,
                LearningEvent.event_type == _QSET_SUBMITTED_EVENT,
                LearningEvent.dedupe_key == _attempt_dedupe_key(item.attempt_id),
            )
            .order_by(LearningEvent.id.asc())
            .limit(1)
        )
        if existing is not None:
            edata = existing.event_data if isinstance(existing.event_data, dict) else {}
            if edata.get("fingerprint") != fp:
                raise HTTPException(409, "同一作答尝试编号不能提交不同答案或题卡")
            cached = dict(edata.get("receipt") or {})
            cached["idempotent_replay"] = True
            replayed_by_qid[int(item.question_id)] = cached
            replayed_event_ids.append(existing.id)

    now_db = to_db_utc(now) if now is not None else utc_now_db()
    now_utc = to_utc(now_db)

    results: list[dict[str, Any]] = []
    newly_committed: list[tuple[int, int, dict[str, Any]]] = []  # (results_idx, receipt_event_id, receipt)
    feedback_inputs: dict[int, dict[str, Any]] = {}

    async def commit_item(item: QuestionSetItemSubmission) -> None:
        qid = int(item.question_id)
        if qid in replayed_by_qid:
            results.append(replayed_by_qid[qid])
            return

        idx, prompt = prompts_by_id[qid]
        binding: QuestionItemBinding | None = prompt.binding if isinstance(prompt, QuestionPromptV2) else None
        if binding is None:
            inferred_kind: QuestionBindingKind = "summary_cited" if parsed_block.source_refs else "free_ai"
            binding = QuestionItemBinding(kind=inferred_kind)

        effective_hint, used_hint, answer_revealed = _merge_hint_state(binding, item)
        clean_answer = item.answer_text.strip()
        aid = item.attempt_id.strip()
        reference = ""
        bank_feedback = {}

        # ---------------- Route 1: Free AI / Summary-cited -> L1 ONLY ----------------
        if binding.kind in ("free_ai", "summary_cited"):
            bank_ref = None
            if binding.kind == "summary_cited" and binding.question_id and binding.content_revision:
                question = await _owned_question(db, uid, binding.question_id)
                if (binding.content_revision != _content_revision(question)
                        or prompt.text != question.content.strip()):
                    raise HTTPException(409, "原题已更新，请重新出题")
                reference = question.answer or ""
                bank_feedback = _bank_choice_feedback(question, prompt, clean_answer)
                if bank_feedback and binding.question_revision and binding.concept_id and binding.goal_id:
                    bank_ref = dict(question_id=question.id, revision=binding.question_revision,
                                    difficulty=question.difficulty, task_id=binding.task_id,
                                    explanation_digest=sha256(bank_feedback['bank_explanation'].encode()).hexdigest())
                    if effective_hint == 'none':
                        from app.services.transfer_verification_service import observed_practice_help

                        # The learner may have continued chatting before submitting.
                        # Never infer unaided work from the original card alone.
                        later_reply = await db.scalar(select(ChatMessage.id).where(
                            ChatMessage.conversation_id == request.conversation_id,
                            ChatMessage.role == 'assistant', ChatMessage.id > request.message_id).limit(1))
                        help_state = await observed_practice_help(
                            db, uid, binding.task_id, bank_ref, _display_id(request, qid), now=now_db)
                        if later_reply or help_state != 'none':
                            effective_hint, used_hint = ('heavy', True) if help_state == 'assisted' else ('unknown', None)
            scope_key = build_open_scope_key(
                goal_id=binding.goal_id,
                material_id=binding.material_id,
                chapter_id=binding.chapter_id,
                conversation_id=int(request.conversation_id),
            )
            l1_payload = {
                "conversation_id": int(request.conversation_id),
                "question_message_id": int(request.message_id),
                "block_id": str(request.block_id),
                "block_version": int(request.version),
                "block_question_id": qid,
                "question": prompt.text,
                "user_answer": clean_answer,
                "attempt_id": aid,
                "observed_at": to_utc_iso(now_utc),
                "evaluated_at": to_utc_iso(now_utc),
                "concept_id": binding.concept_id,
                "chapter_id": binding.chapter_id,
                "material_id": binding.material_id,
                "goal_id": binding.goal_id,
                "scope_key": scope_key,
                "binding_kind": binding.kind,
                **({'bank_ref': bank_ref, 'selection_correct': bank_feedback['choice_match']} if bank_ref else {}),
                'is_independent': False,
                "assessment_source": "classroom_question_set",
                "evidence_tier": COACH_L1_EVIDENCE_TIER,
                "verification": "unverified",
                "hint_exposure": effective_hint,
                "answer_revealed_before_attempt": answer_revealed,
                "revoked": False,
                "does_not_alter_l2_or_fsrs": True,
            }
            l1_event = await record_learning_event(
                db,
                uid,
                "practice.answered",
                source=_L1_FEEDBACK_SOURCE,
                payload=l1_payload,
                goal_id=binding.goal_id,
                material_id=binding.material_id,
                chapter_id=binding.chapter_id,
                dedupe_key=f"qset_l1:{aid}"[:160],
                occurred_at=now_db,
            )
            receipt: dict[str, Any] = {
                "question_id": qid,
                "question_index": idx + 1,
                "attempt_id": aid,
                "status": "submitted",
                "committed": True,
                "idempotent_replay": False,
                "route": "l1_coach_feedback",
                "binding_kind": binding.kind,
                "evidence_tier": COACH_L1_EVIDENCE_TIER,
                "verification": "unverified",
                "hint_exposure": effective_hint,
                "l2_credited": False,
                "schedule_updated": False,
                "already_scheduled": False,
                "learning_event_id": int(l1_event["id"]),
            }

        # ---------------- Route 2A: Bound ordinary due AnkiCard ----------------
        elif binding.kind == "anki_card":
            if item.self_rating is None:
                results.append({
                    "question_id": qid,
                    "question_index": idx + 1,
                    "attempt_id": aid,
                    "status": "needs_self_rating",
                    "committed": False,
                    "idempotent_replay": False,
                    "route": "ordinary_anki_card",
                    "binding_kind": "anki_card",
                    "requires_self_rating": True,
                    "l2_credited": False,
                    "schedule_updated": False,
                    "already_scheduled": False,
                    "feedback_status": "ready",
                    "feedback_text": "请先选择本张卡片的自评熟悉度，再更新复习间隔（系统不会代填评分）。",
                })
                return

            card = await db.scalar(
                select(AnkiCard)
                .execution_options(populate_existing=True)
                .where(
                    AnkiCard.id == int(binding.card_id),
                    AnkiCard.user_id == uid,
                    AnkiCard.retracted_at.is_(None),
                )
            )
            if card is None:
                raise HTTPException(404, "绑定的记忆卡不存在")
            if binding.content_revision != _content_revision(card) or prompt.text != card.front.strip():
                raise HTTPException(409, "记忆卡已更新，请刷新")
            reference = card.back
            scheduled_for = card.due_at
            claim = await _claim_original_due(db, uid, binding, card, aid, now_db)
            if not claim["claimed"]:
                next_due_iso = str(
                    claim["receipt"].get("next_due_at")
                    or (to_utc_iso(card.due_at) if card.due_at is not None else to_utc_iso(now_db))
                )
                receipt = {
                    "question_id": qid,
                    "question_index": idx + 1,
                    "attempt_id": aid,
                    "status": "submitted",
                    "committed": True,
                    "idempotent_replay": False,
                    "route": "ordinary_anki_card",
                    "binding_kind": "anki_card",
                    "card_id": int(card.id),
                    "self_rating": int(item.self_rating),
                    "hint_exposure": effective_hint,
                    "l2_credited": False,
                    "schedule_updated": False,
                    "already_scheduled": True,
                    "next_due_at": next_due_iso,
                    "opportunity_claim_event_id": int(claim["event_id"]),
                    "review_event_id": claim["receipt"].get("review_event_id"),
                }
            else:
                assisted = bool(used_hint or answer_revealed)
                effective_quality = min(int(item.self_rating), 3) if assisted else int(item.self_rating)
                verification = "assisted" if assisted else "self_rated"
                schedule = apply_review(card, effective_quality, now_db, due_attr="due_at")
                await db.flush()
                completed = await record_review_completed_event(
                    db,
                    uid,
                    entity_type="anki_card",
                    entity_id=int(card.id),
                    scheduled_for=scheduled_for,
                    source=_QSET_SOURCE,
                    quality=int(item.self_rating),
                    effective_quality=effective_quality,
                    verification=verification,
                    used_hint=used_hint,
                    answer_revealed_before_attempt=answer_revealed,
                    user_answer=clean_answer[:500],
                    item_type="anki_card",
                    item_id=int(card.id),
                    next_due_at=schedule.due_at,
                    scheduler=schedule.algorithm,
                    concept_id=card.concept_id,
                    occurred_at=now_db,
                )
                await record_review_scheduled_event(
                    db,
                    uid,
                    entity_type="anki_card",
                    entity_id=int(card.id),
                    due_at=schedule.due_at,
                    source=_QSET_SOURCE,
                    item_type="anki_card",
                    item_id=int(card.id),
                    reason="review_completed",
                    occurred_at=now_db,
                )
                next_due_iso = to_utc_iso(schedule.due_at)
                await update_review_opportunity_receipt(
                    db,
                    uid,
                    int(claim["event_id"]),
                    updates={
                        "next_due_at": next_due_iso,
                        "review_event_id": int(completed["id"]),
                        "scheduler": schedule.algorithm,
                        "repetitions": schedule.repetitions,
                    },
                )
                receipt = {
                    "question_id": qid,
                    "question_index": idx + 1,
                    "attempt_id": aid,
                    "status": "submitted",
                    "committed": True,
                    "idempotent_replay": False,
                    "route": "ordinary_anki_card",
                    "binding_kind": "anki_card",
                    "card_id": int(card.id),
                    "self_rating": int(item.self_rating),
                    "effective_quality": effective_quality,
                    "verification": verification,
                    "hint_exposure": effective_hint,
                    "l2_credited": False,
                    "schedule_updated": True,
                    "already_scheduled": False,
                    "next_due_at": next_due_iso,
                    "interval_days": schedule.interval_days,
                    "opportunity_claim_event_id": int(claim["event_id"]),
                    "review_event_id": int(completed["id"]),
                }

        # ---------------- Route 2B: Bound ordinary due WrongQuestion ----------------
        elif binding.kind == "wrong_question":
            if item.self_rating is None:
                results.append({
                    "question_id": qid,
                    "question_index": idx + 1,
                    "attempt_id": aid,
                    "status": "needs_self_rating",
                    "committed": False,
                    "idempotent_replay": False,
                    "route": "ordinary_wrong_question",
                    "binding_kind": "wrong_question",
                    "requires_self_rating": True,
                    "l2_credited": False,
                    "schedule_updated": False,
                    "already_scheduled": False,
                    "feedback_status": "ready",
                    "feedback_text": "请先选择本题的自评熟悉度，再更新错题复习间隔（系统不会代填评分）。",
                })
                return

            wrong = await db.scalar(
                select(WrongQuestion)
                .execution_options(populate_existing=True)
                .where(
                    WrongQuestion.id == int(binding.wrong_question_id),
                    WrongQuestion.user_id == uid,
                    WrongQuestion.retracted_at.is_(None),
                )
            )
            if wrong is None:
                raise HTTPException(404, "绑定的错题不存在")
            question = await _owned_question(db, uid, wrong.question_id)
            if binding.question_id != wrong.question_id or binding.content_revision != _content_revision(question):
                raise HTTPException(409, "错题题源已更新，请刷新")
            original = _bank_prompt(qid, question)
            if (prompt.text, prompt.format, prompt.options) != (original.text, original.format, original.options):
                raise HTTPException(409, "错题题面或选项与题源不一致")
            reference = question.answer or ""

            review_task = await db.scalar(
                select(ReviewSchedule)
                .execution_options(populate_existing=True)
                .where(
                    ReviewSchedule.user_id == uid,
                    ReviewSchedule.item_type == "question",
                    ReviewSchedule.item_id == int(wrong.id),
                )
            )
            if review_task is None:
                raise HTTPException(409, "复习计划已失效，请刷新")
            scheduled_for = review_task.scheduled_date
            claim = await _claim_original_due(db, uid, binding, review_task, aid, now_db)
            if not claim["claimed"]:
                next_due_iso = str(
                    claim["receipt"].get("next_due_at")
                    or (to_utc_iso(review_task.scheduled_date) if review_task.scheduled_date else to_utc_iso(now_db))
                )
                receipt = {
                    "question_id": qid,
                    "question_index": idx + 1,
                    "attempt_id": aid,
                    "status": "submitted",
                    "committed": True,
                    "idempotent_replay": False,
                    "route": "ordinary_wrong_question",
                    "binding_kind": "wrong_question",
                    "wrong_question_id": int(wrong.id),
                    "review_schedule_id": int(review_task.id),
                    "self_rating": int(item.self_rating),
                    "hint_exposure": effective_hint,
                    "l2_credited": False,
                    "schedule_updated": False,
                    "already_scheduled": True,
                    "next_due_at": next_due_iso,
                    "opportunity_claim_event_id": int(claim["event_id"]),
                    "review_event_id": claim["receipt"].get("review_event_id"),
                }
            else:
                recall = apply_recall_rating(
                    review_task,
                    now_db,
                    quality=int(item.self_rating),
                    user_answer=clean_answer,
                    used_hint=used_hint,
                    answer_revealed_before_attempt=answer_revealed,
                )
                schedule = recall.schedule
                wrong.review_count = (wrong.review_count or 0) + 1
                wrong.next_review_at = schedule.due_at
                if item.recall_difficulty in ("easy", "hard", "forgot"):
                    wrong.recall_difficulty = item.recall_difficulty
                await db.flush()
                completed = await record_review_completed_event(
                    db,
                    uid,
                    entity_type="review_schedule",
                    entity_id=int(review_task.id),
                    scheduled_for=scheduled_for,
                    source=_QSET_SOURCE,
                    quality=int(item.self_rating),
                    effective_quality=recall.effective_quality,
                    verification=recall.verification,
                    used_hint=used_hint,
                    answer_revealed_before_attempt=answer_revealed,
                    user_answer=clean_answer[:500],
                    item_type="question",
                    item_id=int(wrong.id),
                    next_due_at=schedule.due_at,
                    scheduler=schedule.algorithm,
                    concept_id=wrong.concept_id,
                    occurred_at=now_db,
                )
                await record_review_scheduled_event(
                    db,
                    uid,
                    entity_type="review_schedule",
                    entity_id=int(review_task.id),
                    due_at=schedule.due_at,
                    source=_QSET_SOURCE,
                    item_type="question",
                    item_id=int(wrong.id),
                    reason="review_completed",
                    occurred_at=now_db,
                )
                next_due_iso = to_utc_iso(schedule.due_at)
                await update_review_opportunity_receipt(
                    db,
                    uid,
                    int(claim["event_id"]),
                    updates={
                        "next_due_at": next_due_iso,
                        "review_event_id": int(completed["id"]),
                        "scheduler": schedule.algorithm,
                        "repetitions": schedule.repetitions,
                    },
                )
                receipt = {
                    "question_id": qid,
                    "question_index": idx + 1,
                    "attempt_id": aid,
                    "status": "submitted",
                    "committed": True,
                    "idempotent_replay": False,
                    "route": "ordinary_wrong_question",
                    "binding_kind": "wrong_question",
                    "wrong_question_id": int(wrong.id),
                    "review_schedule_id": int(review_task.id),
                    "self_rating": int(item.self_rating),
                    "effective_quality": recall.effective_quality,
                    "verification": recall.verification,
                    "hint_exposure": effective_hint,
                    "l2_credited": False,
                    "schedule_updated": True,
                    "already_scheduled": False,
                    "next_due_at": next_due_iso,
                    "interval_days": schedule.interval_days,
                    "opportunity_claim_event_id": int(claim["event_id"]),
                    "review_event_id": int(completed["id"]),
                }

        # ---------------- Route 3: Bound formal first-party outcome question ----------------
        else:
            if (
                binding.goal_id is None
                or binding.task_id is None
                or binding.question_id is None
                or not binding.question_revision
            ):
                raise HTTPException(409, "正式题绑定信息不完整")
            goal = await db.scalar(
                select(Goal).where(Goal.id == int(binding.goal_id), Goal.user_id == uid)
            )
            if goal is None:
                raise HTTPException(404, "绑定的学习目标不存在")
            task = await db.scalar(
                select(Task).where(Task.id == int(binding.task_id), Task.goal_id == goal.id)
            )
            if task is None:
                raise HTTPException(404, "绑定的学习任务不存在")

            sources = await outcome_questions(db, uid, task, goal, await policy_for(db, uid, goal.id),
                                               question_id=binding.question_id, lock_source=True)
            if not sources or sources[0].revision != binding.question_revision:
                raise HTTPException(409, "正式题版本已更新，请刷新题目")
            original = _bank_prompt(qid, sources[0].question)
            if (prompt.text, prompt.format, prompt.options) != (original.text, original.format, original.options):
                raise HTTPException(409, "正式题题面或选项与题源不一致")

            formal_hint = (
                "none"
                if (effective_hint == "none" and not answer_revealed)
                else ("assisted" if (effective_hint in ("light", "heavy", "solution_revealed") or answer_revealed) else "unknown")
            )
            question_ref = {
                "question_id": int(binding.question_id),
                "revision": str(binding.question_revision),
            }

            if binding.retest_id is not None:
                retest = await db.scalar(
                    select(OutcomeRetest).where(
                        OutcomeRetest.id == int(binding.retest_id),
                        OutcomeRetest.user_id == uid,
                        OutcomeRetest.goal_id == goal.id,
                        OutcomeRetest.task_id == task.id,
                    )
                )
                if retest is None:
                    raise HTTPException(404, "绑定的延迟复测不存在")
                readiness = await retest_readiness(db, retest, today=now_db.date())
                if not readiness["ready"]:
                    raise HTTPException(409, "该延迟复测尚未到达实际开放日期，不能提前提交")
                origin_eval = await db.get(OutputEvaluation, retest.evaluation_id)
                if origin_eval is None or int(origin_eval.user_id) != uid:
                    raise HTTPException(404, "复测原始评价不存在")
                await submit_first_party_retest(
                    db,
                    uid,
                    task,
                    goal,
                    origin_eval,
                    retest,
                    answer_text=clean_answer,
                    without_hints=(formal_hint == "none"),
                    question_ref=question_ref,
                    question_text=prompt.text,
                    display_id=_display_id(request, qid),
                )
                if retest.completed_at is None:
                    raise HTTPException(409, "复测题源已失效，请重新选题")
                if formal_hint == "unknown":
                    retest.answer_without_hints = None
                credited = list((retest.source_ref or {}).get("review_event_ids") or [])
                receipt = {
                    "question_id": qid,
                    "question_index": idx + 1,
                    "attempt_id": aid,
                    "status": "submitted",
                    "committed": True,
                    "idempotent_replay": False,
                    "route": "formal_outcome",
                    "binding_kind": "formal_outcome",
                    "retest_id": int(retest.id),
                    "evaluation_id": int(origin_eval.id),
                    "assessment_status": retest.status,
                    "score": retest.response_score,
                    "passed": True if retest.status == "passed" else (False if retest.status == "failed" else None),
                    "hint_exposure": effective_hint,
                    "l2_credited": bool(formal_hint == "none" and retest.status == "passed" and retest.evidence_quality == "answer_key"),
                    "schedule_updated": bool(credited),
                    "already_scheduled": False,
                    "credited_review_event_ids": credited,
                }
            else:
                evaluation = await submit_attempt(
                    db,
                    uid,
                    task,
                    goal,
                    attempt_id=aid,
                    question_ref=question_ref,
                    answer_text=clean_answer,
                    hint_exposure=formal_hint,
                    display_id=_display_id(request, qid),
                )
                meta = evaluation.assessment_meta or {}
                if meta.get("hint_exposure") != formal_hint:
                    raise HTTPException(409, "该作答已有不同的帮助记录，请查看原提交")
                credited = list(meta.get("review_event_ids") or [])
                receipt = {
                    "question_id": qid,
                    "question_index": idx + 1,
                    "attempt_id": aid,
                    "status": "submitted",
                    "committed": True,
                    "idempotent_replay": False,
                    "route": "formal_outcome",
                    "binding_kind": "formal_outcome",
                    "evaluation_id": int(evaluation.id),
                    "credited_retest_id": meta.get("credited_retest_id"),
                    "assessment_status": meta.get("assessment_status"),
                    "score": evaluation.score,
                    "passed": evaluation.passed,
                    "hint_exposure": effective_hint,
                    "l2_credited": bool(
                        evaluation.passed is True
                        and meta.get("assessment_status") == "objective_verified"
                        and formal_hint == "none"
                    ),
                    "schedule_updated": bool(credited),
                    "already_scheduled": False,
                    "credited_review_event_ids": credited,
                }

        unit, entry = str(request.block_id), "classroom"
        if isinstance(prompt, QuestionPromptV2):
            unit, entry = await _record_execution(db, uid, request, source_message, prompt, now=now_db,
                                                  attempt_id=aid, hint=effective_hint)
        feedback_inputs[qid] = {**bank_feedback, "question": prompt.text, "options": prompt.options,
                                "user_answer": clean_answer, "reference": reference.strip()[:500]}
        # Persist idempotency receipt inside Phase 1 transaction.
        stored_receipt_event = await record_learning_event(
            db,
            uid,
            _QSET_SUBMITTED_EVENT,
            source=_QSET_SOURCE,
            payload={
                "attempt_id": aid,
                "fingerprint": fingerprints_by_qid[qid],
                "conversation_id": int(request.conversation_id),
                "message_id": int(request.message_id),
                "block_id": str(request.block_id),
                "version": int(request.version),
                "question_id": qid,
                "entry": entry, "unit_id": unit,
                "feedback_delivered": False,
                "receipt": dict(receipt),
            },
            goal_id=binding.goal_id,
            material_id=binding.material_id,
            chapter_id=binding.chapter_id,
            dedupe_key=_attempt_dedupe_key(aid),
            occurred_at=now_db,
        )
        results_idx = len(results)
        results.append(receipt)
        newly_committed.append((results_idx, int(stored_receipt_event["id"]), receipt))

    for item in request.items:
        try:
            async with db.begin_nested():
                await commit_item(item)
        except HTTPException as exc:
            if len(request.items) == 1 or exc.status_code not in (404, 409, 422):
                raise
            results.append({"question_id": item.question_id, "question_index": prompts_by_id[item.question_id][0] + 1,
                            "attempt_id": item.attempt_id, "status": "failed", "committed": False,
                            "feedback_error": str(exc.detail)})

    # Bind submitted evidence, never the later generated feedback. A missing
    # optional state table must not roll back the actual assessment.
    if settings.COACH_POST_LESSON_ENABLED and (newly_committed or replayed_event_ids):
        try:
            from app.services.coach_session_state import attach_question_set_attempts

            async with db.begin_nested():
                active = await attach_question_set_attempts(
                    db, uid, request.conversation_id, request.message_id,
                    # Replay can repair a failed optional savepoint. A receipt
                    # already attached never advances the revision or timer.
                    [*replayed_event_ids, *(event_id for _, event_id, _ in newly_committed)],
                )
                if active is not None:
                    # A new answer on an older card is activity even when no
                    # new chat message is written. Replays keep the old timer.
                    from app.services.coach_idle_digest_worker import queue_desktop_lesson

                    active.updated_at = now_db
                    await queue_desktop_lesson(db, uid, request.conversation_id, now_db)
        except Exception as exc:
            logger.warning('question_set_session_state_skipped error_type=%s', type(exc).__name__)

    # Phase 1: Durable commit BEFORE any feedback generation!
    await db.commit()

    # Phase 2: Isolated best-effort feedback generation (failure NEVER rolls back Phase 1).
    deadline = asyncio.get_running_loop().time() + 10
    for results_idx, receipt_event_id, receipt in newly_committed:
        context = {**receipt, **feedback_inputs[receipt["question_id"]]}
        fallback_text = _targeted_feedback(context, locale)
        if feedback_generator is not None:
            try:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError
                raw_fb = feedback_generator(context)
                generated = await asyncio.wait_for(raw_fb, remaining) if inspect.isawaitable(raw_fb) else raw_fb
                receipt["feedback_text"] = str(generated or "").strip() or fallback_text
                if context.get('teaching_move'):
                    receipt['teaching_move'] = context['teaching_move']
                receipt["feedback_status"] = "ready"
            except Exception as exc:
                logger.warning(
                    "Question-set feedback generation failed after commit user=%s question=%s err=%s",
                    uid,
                    receipt["question_id"],
                    type(exc).__name__,
                )
                receipt["feedback_text"] = fallback_text
                receipt["feedback_status"] = "degraded"
                receipt["feedback_error"] = t("反馈生成暂时失败，你的作答已安全保存", locale)
                await db.rollback()
        else:
            receipt["feedback_text"] = fallback_text
            receipt["feedback_status"] = "ready"
        results[results_idx] = receipt

        # Best-effort cache of generated feedback onto the committed receipt row.
        try:
            row = await db.get(LearningEvent, receipt_event_id)
            if row is not None and int(row.user_id) == uid:
                edata = dict(row.event_data or {})
                edata["receipt"] = dict(receipt)
                edata["feedback_delivered"] = True
                row.event_data = edata
                await db.commit()
        except Exception:
            await db.rollback()

    submitted_qids = {int(item.question_id) for item in request.items}
    unanswered_ids = [int(q.id) for q in parsed_block.questions if int(q.id) not in submitted_qids]

    return {
        "conversation_id": int(request.conversation_id),
        "message_id": int(request.message_id),
        "block_id": str(request.block_id),
        "version": int(request.version),
        "committed_count": sum(1 for r in results if r.get("committed")),
        "pending_rating_count": sum(1 for r in results if r.get("status") == "needs_self_rating"),
        "unanswered_question_ids": unanswered_ids,
        "results": results,
    }
