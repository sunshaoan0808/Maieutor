"""Explicit Agent continuation from durable checkpoints.

This performs NEW model inference, not SSE token rewind. All continuation tool
schemas are read-only, and previous completed receipts are reused as context.
It requires an explicit user action acknowledging a possible model charge.
"""
from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.chat import ChatConversation, ChatExecutionResume, ChatMessage, ChatToolCall, ChatTurn
from app.models.user import User
from app.utils.utc import utc_now_db
from app.routers.chat import ChatRequest, chat_send
from app.services.tool_registry import SESSION_STATE_TOOLS

router = APIRouter()
STALE_STREAM_SECONDS = 600


class ResumeBody(BaseModel):
    conversation_id: int = Field(ge=1)
    confirm_new_model_call: bool
    provider_name: str | None = None
    model: str | None = None
    reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None


def continuation_prompt(original: str, partial: str, receipts: list[ChatToolCall]) -> str:
    # Never pass raw tool arguments/results/opaque provider thoughts to this
    # synthetic continuation prompt. Limited summaries are already persisted.
    steps = "\n".join(
        f"{i + 1}. {entry.tool_name[:80]}: {entry.status[:20]} — "
        f"{(entry.result_digest or '已持久化')[:180]}"
        for i, entry in enumerate(receipts[:20]))
    return (
        "【显式恢复：这是一次新的模型调用，不是从旧 token 流继续】\n"
        "请基于上一次已保存的执行进度，继续完成剩余的学习辅助任务。"
        "此前的写操作和待确认草案不能再次执行；本次仅启用只读工具。"
        "如需要写入，请明确告诉学习者另行确认，不要声称已保存。\n"
        f"原始学习请求：{original[:1700]}\n"
        f"上次已生成的有效回复片段：{partial[:900]}\n"
        f"已持久化工具调用摘要（不重复执行）：\n{steps[:2400]}\n"
        "请检查尚未完成的部分并继续，避免重复已完成的答案。"
    )[:6200]


@router.post("/executions/{turn_id}/resume")
async def resume_execution(
    turn_id: UUID, body: ResumeBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not body.confirm_new_model_call:
        raise HTTPException(400, "恢复将发起新的 AI 调用，请明确确认")
    uid = int(current_user.id)
    conv = await db.scalar(select(ChatConversation).where(
        ChatConversation.id == body.conversation_id, ChatConversation.user_id == uid,
    ))
    if conv is None:
        raise HTTPException(404, "对话不存在")
    previous_id = str(turn_id)
    previous = await db.scalar(select(ChatTurn).where(
        ChatTurn.id == previous_id, ChatTurn.user_id == uid,
        ChatTurn.conversation_id == conv.id,
    ).with_for_update())
    if previous is None:
        raise HTTPException(404, "执行记录不存在")
    claim = await db.scalar(select(ChatExecutionResume).where(
        ChatExecutionResume.source_turn_id == previous_id,
        ChatExecutionResume.user_id == uid,
    ))
    if claim is not None:
        raise HTTPException(409, "该执行已创建恢复回合，请查看聊天记录，不要重复扣费")
    if previous.status not in ("streaming", "interrupted"):
        raise HTTPException(409, "只有中断的执行可以恢复")
    if (previous.status == "streaming" and previous.updated_at is not None
            and previous.updated_at + timedelta(seconds=STALE_STREAM_SECONDS) > utc_now_db()):
        raise HTTPException(409, "原执行可能仍在运行，请先等待或停止，避免并发扣费")

    source = await db.scalar(select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id, ChatMessage.turn_id == previous_id,
        ChatMessage.role == "user",
    ))
    response = await db.scalar(select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id, ChatMessage.turn_id == previous_id,
        ChatMessage.role == "assistant",
    ))
    if source is None or response is None or source.status != 'completed':
        raise HTTPException(409, "原对话已变更，不能安全恢复")
    receipts = (await db.scalars(select(ChatToolCall).where(
        ChatToolCall.tool_name.not_in(tuple(SESSION_STATE_TOOLS)),
        ChatToolCall.user_id == uid, ChatToolCall.conversation_id == conv.id,
        ChatToolCall.turn_id == previous_id,
    ).order_by(ChatToolCall.round, ChatToolCall.call_index).limit(20))).all()
    new_turn_id = str(uuid4())
    prompt = continuation_prompt(source.content, response.content, receipts)
    if previous.status == "streaming":
        previous.status = "interrupted"
        response.status = "interrupted"
    db.add(ChatExecutionResume(
        source_turn_id=previous_id, resumed_turn_id=new_turn_id,
        conversation_id=conv.id, user_id=uid,
    ))
    await db.commit()
    # This private flag is NOT controlled by request JSON and enforces the
    # read-only tool allowlist inside the same standard chat stream pipeline.
    next_body = ChatRequest(
        turn_id=UUID(new_turn_id), conversation_id=conv.id,
        message="继续上次中断的回答", chat_mode="coach", web_search_enabled=False,
        provider_name=body.provider_name,
        model=body.model,
        reasoning_effort=body.reasoning_effort,
    )
    next_body._resume_source_turn_id = previous_id
    next_body._resume_context_prompt = prompt
    try:
        return await chat_send(next_body, db=db, current_user=current_user, request=request)
    except Exception:
        # Preflight may fail before returning an SSE response (e.g. provider
        # unavailable). If no new turn was created, it is safe to release the
        # claim and allow an explicit retry without burning the user's resume.
        await db.rollback()
        started = await db.scalar(select(ChatTurn.id).where(
            ChatTurn.id == new_turn_id, ChatTurn.user_id == uid))
        if started is None:
            claim = await db.scalar(select(ChatExecutionResume).where(
                ChatExecutionResume.source_turn_id == previous_id,
                ChatExecutionResume.resumed_turn_id == new_turn_id,
                ChatExecutionResume.user_id == uid,
            ).with_for_update())
            if claim is not None:
                await db.delete(claim)
                await db.commit()
        raise
