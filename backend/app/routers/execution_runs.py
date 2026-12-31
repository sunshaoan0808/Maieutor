"""Safe, read-only recovery of a single persisted Agent tool run.

This endpoint reconstructs the last durable state and never reruns a model
or tool. It is intentionally not a replay of every token/SSE frame.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.chat import ChatConversation, ChatExecutionResume, ChatToolCall, ChatTurn
from app.models.user import User
from app.utils.utc import to_utc_iso, utc_now_db
from app.services.execution_journal import list_execution_events
from app.services.tool_registry import SESSION_STATE_TOOLS
from datetime import timedelta

router = APIRouter()


@router.get("/executions/{turn_id}/events")
async def get_execution_event_journal(
    turn_id: UUID,
    conversation_id: int = Query(ge=1),
    after_seq: int = Query(default=0, ge=0, le=1_000_000),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read-only, paginated metadata. Never rerun an Agent or expose raw tool I/O."""
    uid = int(current_user.id)
    owner = await db.scalar(select(ChatConversation.id).where(
        ChatConversation.id == conversation_id, ChatConversation.user_id == uid,
    ))
    if owner is None:
        raise HTTPException(404, "对话不存在")
    run_id = str(turn_id)
    turn = await db.scalar(select(ChatTurn.id).where(
        ChatTurn.id == run_id, ChatTurn.user_id == uid,
        ChatTurn.conversation_id == conversation_id,
    ))
    if turn is None:
        raise HTTPException(404, "执行记录不存在")
    events, has_more = await list_execution_events(
        db, user_id=uid, conversation_id=conversation_id, run_id=run_id,
        after_seq=after_seq, limit=limit,
    )
    return {
        "run_id": run_id,
        "events": events,
        "has_more": has_more,
        "next_after_seq": events[-1]["seq"] if events else after_seq,
        "replay_mode": "durable_metadata_only",
        "can_replay_model_tokens": False,
        "can_auto_reexecute_tools": False,
    }



@router.get("/executions/{turn_id}")
async def get_execution_snapshot(
    turn_id: UUID,
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Recover only owner-scoped durable receipts; never auto-resume a write."""
    uid = int(current_user.id)
    if conversation_id < 1:
        raise HTTPException(422, "无效对话")
    owned = await db.scalar(select(ChatConversation.id).where(
        ChatConversation.id == conversation_id,
        ChatConversation.user_id == uid,
    ))
    if owned is None:
        raise HTTPException(404, "对话不存在")
    run_id = str(turn_id)
    turn = await db.scalar(select(ChatTurn).where(
        ChatTurn.id == run_id,
        ChatTurn.user_id == uid,
        ChatTurn.conversation_id == conversation_id,
    ))
    if turn is None:
        raise HTTPException(404, "执行记录不存在")
    rows = (await db.scalars(select(ChatToolCall).where(
        ChatToolCall.tool_name.not_in(tuple(SESSION_STATE_TOOLS)),
        ChatToolCall.user_id == uid,
        ChatToolCall.conversation_id == conversation_id,
        ChatToolCall.turn_id == run_id,
    ).order_by(ChatToolCall.round, ChatToolCall.call_index, ChatToolCall.id))).all()
    resumed = await db.scalar(select(ChatExecutionResume).where(
        ChatExecutionResume.source_turn_id == run_id,
        ChatExecutionResume.user_id == uid,
    ))
    stale_stream = (turn.status == "streaming" and turn.updated_at is not None
                    and turn.updated_at + timedelta(seconds=600) <= utc_now_db())
    safely_interrupted = turn.status == "interrupted" or stale_stream
    steps = [{
        "call_id": row.call_id,
        "step_id": row.call_id,
        "tool": row.tool_name,
        "status": row.status,
        "summary": (row.result_digest or "")[:300],
        "round": row.round,
        "duration_ms": row.duration_ms,
        # No raw args, result text, full private search results or credentials.
    } for row in rows]
    return {
        "run_id": run_id,
        # A stale turn after worker restart must not appear actively running.
        # This read-only projection does not mutate user conversation rows.
        "status": "interrupted" if stale_stream else (
            turn.status if turn.status in ("streaming", "interrupted", "completed")
            else "interrupted"),
        "stop_reason": turn.stop_reason,
        "updated_at": to_utc_iso(turn.updated_at),
        "steps": steps,
        "recovered_from": "durable_receipts",
        # Same provider token stream cannot be rewound; a new, explicitly
        # confirmed read-only Agent model turn CAN continue from receipts.
        "can_resume_model": False,
        "can_continue_from_checkpoint": safely_interrupted and resumed is None,
        "continuation_requires_confirmation": True,
        "resume_strategy": "new_read_only_model_turn",
        "resumed_turn_id": resumed.resumed_turn_id if resumed else None,
        "can_auto_reexecute_tools": False,
    }
