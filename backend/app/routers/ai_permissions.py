"""AI 写权限三级配置与待确认动作路由。"""
from __future__ import annotations

import json
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.ai_permission import AiPendingAction, AiPermissionSetting
from app.models.user import User
from app.services.ai_permission import (
    MODES,
    MODE_READONLY,
    PendingActionAlreadyDecided,
    PendingActionExecutionFailed,
    PendingActionNotFound,
    approve_action,
    reject_action,
    set_mode,
)
from app.utils.utc import to_utc_iso

router = APIRouter()


class PermissionOut(BaseModel):
    mode: str
    updated_at: Optional[str] = None


class PermissionUpdate(BaseModel):
    mode: Literal["readonly", "confirm", "manage"]


def _loads(raw: Optional[str], fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def _permission_out(row: Optional[AiPermissionSetting]) -> PermissionOut:
    mode = row.mode if row is not None and row.mode in MODES else MODE_READONLY
    updated_at = to_utc_iso(row.updated_at) if row is not None and row.updated_at else None
    return PermissionOut(mode=mode, updated_at=updated_at)


def _action_out(row: AiPendingAction) -> dict:
    context = _loads(row.context_json, {})
    if not isinstance(context, dict):
        context = {}
    return {
        "id": row.id,
        "tool": row.tool,
        "args": _loads(row.args_json, {}),
        "summary": row.summary,
        "status": row.status,
        "created_at": to_utc_iso(row.created_at) if row.created_at else None,
        "decided_at": to_utc_iso(row.decided_at) if row.decided_at else None,
        "result": _loads(row.result_json, None),
        "error_message": row.error_message,
        "conversation_id": context.get("conversation_id"),
        "turn_id": context.get("turn_id"),
    }


def _build_executor_resolver(user_id: int):
    """Resolve a stored pending action back into a callable executor."""

    def resolve(tool: str, args: dict, context: Optional[dict] = None):
        context = context or {}

        async def executor():
            if tool == "record_practice_result":
                from app.services.coach_answer_feedback import execute_coach_practice_tool

                return await execute_coach_practice_tool(
                    user_id, context.get("conversation_id"),
                    str(context.get("turn_id") or ""), args,
                )
            if tool == "remember":
                from app.services.coach_remember import remember_direct_statement

                return await remember_direct_statement(
                    user_id, context.get("conversation_id"),
                    str(context.get("turn_id") or ""), args,
                )
            if tool in ("search_persona_quotes", "save_persona_quote"):
                from app.services.coach_persona_quote_service import (
                    execute_persona_quote_tool,
                )

                return await execute_persona_quote_tool(user_id, tool, args)

            from app.services.tool_registry import COACH_DRAFT_TOOLS, COACH_ROADMAP_TOOLS

            if tool in COACH_ROADMAP_TOOLS:
                from app.services.roadmap_skill_tools import execute_roadmap_skill_tool

                return await execute_roadmap_skill_tool(user_id, tool, args)
            if tool in COACH_DRAFT_TOOLS:
                from app.services.coach_drafts import create_action_draft

                return await create_action_draft(
                    user_id, context.get("conversation_id"),
                    str(context.get("turn_id") or ""),
                    str(context.get("call_id") or ""), tool, args,
                )
            raise ValueError(f"unsupported_pending_tool:{tool}")

        return executor

    return resolve


@router.get("/permissions", response_model=PermissionOut)
async def get_ai_permissions(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = await db.scalar(
        select(AiPermissionSetting).where(
            AiPermissionSetting.user_id == current_user.id
        )
    )
    return _permission_out(row)


@router.put("/permissions", response_model=PermissionOut)
async def update_ai_permissions(
    body: PermissionUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await set_mode(db, current_user.id, body.mode)
    row = await db.scalar(
        select(AiPermissionSetting).where(
            AiPermissionSetting.user_id == current_user.id
        )
    )
    return _permission_out(row)


@router.get("/actions")
async def list_ai_actions(
    status: Optional[str] = Query(default="pending"),
    limit: int = Query(default=20, ge=1, le=100),
    conversation_id: Optional[int] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = (
        select(AiPendingAction)
        .where(AiPendingAction.user_id == current_user.id)
        .order_by(AiPendingAction.id.desc())
    )
    if status:
        query = query.where(AiPendingAction.status == status)
    if conversation_id is None:
        query = query.limit(limit)
    rows = (await db.scalars(query)).all()
    if conversation_id is not None:
        # Filter in Python so the same code works on SQLite and PostgreSQL.
        rows = [
            row for row in rows
            if _action_out(row)["conversation_id"] == conversation_id
        ][:limit]
    return [_action_out(row) for row in rows]


@router.post("/actions/{action_id}/approve")
async def approve_ai_action(
    action_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        result = await approve_action(
            db, current_user.id, action_id,
            _build_executor_resolver(current_user.id),
        )
    except PendingActionNotFound:
        raise HTTPException(status_code=404, detail="待确认动作不存在")
    except PendingActionAlreadyDecided:
        raise HTTPException(status_code=409, detail="该动作已被处理")
    except PendingActionExecutionFailed as exc:
        # 用户已批准但工具执行失败：200 + status=failed，前端据此把卡片收掉并提示原因
        return {"status": "failed", "error": str(exc)}
    return {"status": "approved", "result": jsonable_encoder(result)}


@router.post("/actions/{action_id}/reject")
async def reject_ai_action(
    action_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        await reject_action(db, current_user.id, action_id)
    except PendingActionNotFound:
        raise HTTPException(status_code=404, detail="待确认动作不存在")
    except PendingActionAlreadyDecided:
        raise HTTPException(status_code=409, detail="该动作已被处理")
    return {"status": "rejected"}
