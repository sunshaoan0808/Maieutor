"""学习会话路由（任务闭环）"""
from app.utils.utc import to_utc_iso, utc_now_db
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.session import StudySession, Conversation
from app.models.goal import Goal, Task
from app.services.task_completion import complete_task
from app.services.pilot_gate import is_pilot_task, pilot_goal_ids, task_has_passed_evaluation
from app.services.study_session_service import (
    active_session, close_active_session, is_session_live,
    serialized_session, session_recap, session_task_context,
    start_task_session, touch_active_session,
)
from app.utils.mutation_lock import lock_user_mutation
from app.auth import get_current_user
from app.models.user import User

router = APIRouter()


class StartSessionRequest(BaseModel):
    task_id: int
    session_type: Optional[str] = "new_learning"
    source: Literal['today', 'materials', 'goals', 'plans', 'focus'] = 'goals'


class AddMessageRequest(BaseModel):
    role: str
    content: str
    message_type: Optional[str] = None


class CompleteSessionRequest(BaseModel):
    summary: Optional[str] = None
    ai_feedback: Optional[str] = None
    mark_task_completed: bool = False
    reason: Literal['paused', 'completed'] = 'paused'


def _session_item(s: StudySession) -> dict:
    return serialized_session(s)


@router.post("/start")
async def start_session(
    body: StartSessionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    session, task, ended = await start_task_session(
        db, user_id, body.task_id,
        source=body.source, session_type=body.session_type or "new_learning",
    )
    from app.routers.goals import _task_item
    payload = _session_item(session)
    return {**payload, "session": payload, "task": _task_item(task),
            "ended_session": ended}


@router.get("/current")
async def current_session(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session = await active_session(db, int(current_user.id))
    if session is None:
        return {"session": None}
    task = await session_task_context(db, int(current_user.id), session)
    now = utc_now_db()
    elapsed = max(0, int((now - (session.started_at or now)).total_seconds()))
    return {"session": _session_item(session), "task": task,
            "elapsed_seconds": elapsed}


@router.post("/{session_id}/heartbeat")
async def heartbeat_session(
    session_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session = await touch_active_session(db, int(current_user.id), session_id)
    return {"session": _session_item(session)}


@router.post("/{session_id}/messages")
async def add_session_message(
    session_id: int,
    body: AddMessageRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if body.role not in ("user", "assistant"):
        raise HTTPException(status_code=400, detail="role 仅支持 user/assistant")

    session_result = await db.execute(
        select(StudySession).where(
            StudySession.id == session_id,
            StudySession.user_id == current_user.id,
        )
    )
    session = session_result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="学习会话不存在")

    await touch_active_session(db, int(current_user.id), session_id)
    msg = Conversation(
        session_id=session_id,
        role=body.role,
        content=body.content,
        message_type=body.message_type,
    )
    db.add(msg)
    await db.flush()
    return {
        "id": msg.id,
        "session_id": msg.session_id,
        "role": msg.role,
        "content": msg.content,
        "message_type": msg.message_type,
        "created_at": to_utc_iso(msg.created_at) if msg.created_at else None,
        "status": msg.status, "turn_id": msg.turn_id,
    }


@router.post("/{session_id}/complete")
async def complete_session(
    session_id: int,
    body: CompleteSessionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    await lock_user_mutation(db, user_id)
    session = await db.scalar(select(StudySession).where(
        StudySession.id == session_id, StudySession.user_id == user_id,
    ))
    if session is None:
        raise HTTPException(404, "学习会话不存在")
    if session.ended_at is not None:
        payload = _session_item(session)
        return {**payload, "session": payload,
                "recap": await session_recap(db, user_id, session), "task": None}
    if not is_session_live(session):
        # A stale active row is not a six-hour study session. It timed out at
        # its last meaningful activity, and must never complete the task now.
        await close_active_session(db, user_id, session, "timeout")
        payload = _session_item(session)
        return {**payload, "session": payload,
                "recap": await session_recap(db, user_id, session), "task": None}

    if body.summary is not None:
        session.summary = body.summary
    if body.ai_feedback is not None:
        session.ai_feedback = body.ai_feedback

    if not session.summary:
        msgs = (await db.scalars(select(Conversation).where(
            Conversation.session_id == session_id,
        ).order_by(Conversation.id.desc()).limit(12))).all()
        user_msgs = [message.content for message in reversed(msgs) if message.role == "user"]
        ai_msgs = [message.content for message in reversed(msgs) if message.role == "assistant"]
        if user_msgs:
            summary = "；".join(message[:60] for message in user_msgs[-3:])
            if ai_msgs:
                summary += "。AI建议：" + ai_msgs[-1][:100]
            session.summary = summary[:500]

    reason = 'completed' if (body.mark_task_completed or body.reason == 'completed') else 'paused'
    now = utc_now_db()
    await close_active_session(db, user_id, session, reason, now=now)
    updated_task = None
    if reason == 'completed' and session.task_id:
        task = await db.get(Task, session.task_id)
        if task:
            gated = bool(
                await is_pilot_task(db, task)
                and not await task_has_passed_evaluation(db, user_id, int(task.id))
            )
            if not gated:
                await complete_task(db, user_id, task, source='study_session', completed_at=now)
            await db.refresh(task)
            from app.routers.goals import _task_item
            pilot_ids = await pilot_goal_ids(db, user_id, [int(task.goal_id)])
            updated_task = _task_item(task, pilot_gate=int(task.goal_id) in pilot_ids)
    payload = _session_item(session)
    return {**payload, "session": payload,
            "recap": await session_recap(db, user_id, session), "task": updated_task}


@router.get("/task/{task_id}")
async def list_task_sessions(
    task_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    # Another owner's task ID must not reveal existence or session counts.
    owner = await db.scalar(select(Goal.id).join(Task, Task.goal_id == Goal.id).where(
        Goal.user_id == user_id, Task.id == task_id,
    ))
    if owner is None:
        raise HTTPException(404, "任务不存在")
    sessions = (await db.scalars(select(StudySession).where(
        StudySession.task_id == task_id,
        StudySession.user_id == user_id,
    ).order_by(StudySession.started_at.desc(), StudySession.id.desc()))).all()
    return [{**_session_item(sess), "recap": await session_recap(db, user_id, sess)}
            for sess in sessions]


@router.get("/active")
async def list_active_sessions(
    task_id: Optional[int] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session = await active_session(db, int(current_user.id))
    return [_session_item(session)] if session and (
        task_id is None or session.task_id == task_id
    ) else []
