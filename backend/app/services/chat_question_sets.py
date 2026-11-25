"""Create and replay practice questions from verified, account-owned material."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.chat import ChatConversation, ChatMessage
from app.models.chat_ui_block import ChatUIBlock
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.question import Question
from app.services.learning_session_context import LearningScopeNotFound, build_learning_session_context
from app.services.outcome_service import policy_for
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_now_db

PromptText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]


class QuestionPrompt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int = Field(gt=0)
    text: PromptText
    format: Literal["free_text"] = "free_text"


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
    questions: list[QuestionPrompt] = Field(min_length=1, max_length=4)
    source_refs: list[QuestionSource] = Field(min_length=1, max_length=4)
    action: Literal["append_to_draft"] = "append_to_draft"


class CreateQuestionSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    goal_id: int | None = Field(default=None, gt=0)
    task_id: int | None = Field(default=None, gt=0)


async def blocks_for_messages(
    db: AsyncSession, user_id: int, conversation_id: int, message_ids: list[int],
) -> dict[int, list[dict]]:
    blocks: dict[int, list[dict]] = defaultdict(list)
    if not settings.CHAT_QUESTION_SETS_ENABLED or not message_ids:
        return blocks
    rows = await db.scalars(select(ChatUIBlock).where(
        ChatUIBlock.user_id == user_id, ChatUIBlock.conversation_id == conversation_id,
        ChatUIBlock.source_message_id.in_(message_ids),
    ).order_by(ChatUIBlock.block_id))
    for row in rows:
        if row.version != 1:
            continue
        try:
            block = QuestionSet.model_validate(row.payload)
        except ValidationError:
            continue
        if str(block.block_id) == row.block_id:
            blocks[row.source_message_id].append(block.model_dump(mode="json"))
    return blocks


async def create_question_set(db: AsyncSession, user_id: int, conversation_id: int, request: CreateQuestionSet) -> int:
    await lock_user_mutation(db, user_id)
    conversation = await db.scalar(select(ChatConversation).where(
        ChatConversation.user_id == user_id, ChatConversation.id == conversation_id,
    ).with_for_update())
    if conversation is None:
        raise HTTPException(404, "对话不存在")
    if conversation.is_archived:
        raise HTTPException(409, "请先恢复该对话")
    if conversation.project_id is not None:
        raise HTTPException(409, "请在独立教练对话中使用学习资料题卡")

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
    goal = await db.get(Goal, goal_summary["id"])
    active_task = context["active_task"]
    task = await db.get(Task, active_task["id"]) if active_task else None
    policy = await policy_for(db, user_id, goal.id)
    material_id = (policy.source_material_id if policy else None) or goal.material_id
    query = (
        select(Question.id, Question.content, Question.chapter_id, Material.id.label("material_id"))
        .join(Chapter, Chapter.id == Question.chapter_id)
        .join(Material, Material.id == Chapter.material_id)
        .where(Question.user_id == user_id, Material.user_id == user_id,
               Question.question_type.in_(("short_answer", "essay")),
               func.length(func.trim(Question.content)).between(1, 1200))
    )
    if task is not None and task.chapter_id is not None:
        query = query.where(Question.chapter_id == task.chapter_id)
        if material_id is not None:
            query = query.where(Material.id == material_id)
    elif material_id is not None:
        query = query.where(Material.id == material_id)
    else:
        raise HTTPException(409, "请先给目标关联带有练习题的学习资料")

    candidates = (await db.execute(query.order_by(Question.id).limit(16))).all()
    rows = [row for row in candidates if row.content.strip()][:4]
    if not rows:
        raise HTTPException(409, "关联资料里还没有可用的简答题")
    block = QuestionSet(
        block_id=request.request_id,
        title="独立练习",
        questions=[QuestionPrompt(id=row.id, text=row.content) for row in rows],
        source_refs=[
            QuestionSource(material_id=row.material_id, chapter_id=row.chapter_id, question_id=row.id,
                           revision=sha256(row.content.encode()).hexdigest()[:16])
            for row in rows
        ],
    )
    fallback = f"**{block.title}**\n\n" + "\n\n".join(
        f"{index}. {prompt.text}" for index, prompt in enumerate(block.questions, 1)
    )
    message = ChatMessage(conversation_id=conversation_id, role="assistant", content=fallback)
    db.add(message)
    await db.flush()
    db.add(ChatUIBlock(
        conversation_id=conversation_id, block_id=str(block.block_id), user_id=user_id,
        source_message_id=message.id, version=1, payload=block.model_dump(mode="json"),
    ))
    conversation.updated_at = utc_now_db()
    await db.flush()
    return message.id
