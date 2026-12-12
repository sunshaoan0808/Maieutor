"""Three-level write gate for AI tool calls.

``readonly`` rejects every write, ``confirm`` stages a pending action for the
user to approve, and ``manage`` runs the write immediately while recording an
audit row.
"""
from __future__ import annotations

import hashlib
import inspect
import json
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_permission import AiActionLog, AiPendingAction, AiPermissionSetting
from app.utils.utc import utc_now_db

MODE_READONLY = "readonly"
MODE_CONFIRM = "confirm"
MODE_MANAGE = "manage"
MODES = (MODE_READONLY, MODE_CONFIRM, MODE_MANAGE)

WRITE_FORBIDDEN_MESSAGE = (
    "当前是只读模式，AI 不能修改你的数据。到「设置 → AI 权限」切换为"
    "“需确认”或“可管理”后再试。"
)


class AiWriteForbidden(Exception):
    """Raised when a write tool is attempted while in readonly mode."""

    def __init__(self, message: str = WRITE_FORBIDDEN_MESSAGE):
        super().__init__(message)
        self.message = message


class PendingActionNotFound(Exception):
    """The action does not exist or belongs to another user."""


class PendingActionAlreadyDecided(Exception):
    """The action has already been approved, rejected, or expired."""


class PendingActionExecutionFailed(Exception):
    """已授权但工具执行失败：动作要标成 failed，不能让用户以为它被执行了。"""


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _loads(raw: Optional[str], fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def _digest(args: Any) -> str:
    return hashlib.sha256(_dumps(args).encode("utf-8")).hexdigest()[:32]


def tool_is_write(spec) -> bool:
    """A tool is a gated write only when it executes immediately.

    ``requires_confirmation`` tools (``write_draft`` / ``roadmap_draft``) do not
    touch data themselves: they stage a draft the user must approve in the UI, so
    they already carry the confirmation layer and must stay usable in every mode.
    """
    if getattr(spec, "requires_confirmation", False):
        return False
    return spec.risk_level != "read_only" or spec.kind != "read"


def summarize_action(name: str, args: dict, spec) -> str:
    """Human-readable Chinese summary of a write action, capped at 300 chars."""
    label = (getattr(spec, "label", "") or name or "").strip()
    extras: list[str] = []
    for key, value in (args or {}).items():
        if value is None or value == "" or value == [] or value == {}:
            continue
        if isinstance(value, str):
            text = value.strip()
        else:
            text = _dumps(value)
        if len(text) > 60:
            text = text[:57] + "..."
        extras.append(f"{key}={text}")
        if len(extras) >= 4:
            break
    summary = label
    if extras:
        summary = f"{label}（{'，'.join(extras)}）" if label else "，".join(extras)
    return summary[:300]


async def resolve_mode(db: AsyncSession, user_id: int) -> str:
    row = await db.scalar(
        select(AiPermissionSetting).where(AiPermissionSetting.user_id == user_id)
    )
    if row is None or row.mode not in MODES:
        return MODE_READONLY
    return row.mode


async def set_mode(db: AsyncSession, user_id: int, mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f"invalid_ai_permission_mode:{mode}")
    row = await db.scalar(
        select(AiPermissionSetting).where(AiPermissionSetting.user_id == user_id)
    )
    if row is None:
        row = AiPermissionSetting(user_id=user_id, mode=mode)
        db.add(row)
    else:
        row.mode = mode
        row.updated_at = utc_now_db()
    await db.commit()
    await db.refresh(row)
    return mode


async def _record_log(
    db: AsyncSession,
    *,
    user_id: int,
    tool: str,
    args: Any,
    approved: bool,
    before_json: Optional[str] = None,
    after_json: Optional[str] = None,
) -> None:
    db.add(
        AiActionLog(
            user_id=user_id,
            tool=tool,
            args_digest=_digest(args),
            before_json=before_json,
            after_json=after_json,
            approved=approved,
        )
    )


async def gate_tool_call(
    db: AsyncSession,
    user_id: int,
    spec,
    name: str,
    args: dict,
    executor: Callable[[], Awaitable[Any]],
    *,
    context: Optional[dict] = None,
) -> Any:
    """Gate a write tool call according to the user's configured mode.

    Read tools pass through untouched. ``readonly`` raises ``AiWriteForbidden``.
    ``confirm`` persists a pending action and returns a confirmation payload.
    ``manage`` executes immediately and always writes an audit row.
    """
    if not tool_is_write(spec):
        return await executor()

    mode = await resolve_mode(db, user_id)

    if mode == MODE_READONLY:
        raise AiWriteForbidden()

    if mode == MODE_CONFIRM:
        summary = summarize_action(name, args, spec)
        row = AiPendingAction(
            user_id=user_id,
            tool=name,
            args_json=_dumps(args),
            summary=summary,
            status="pending",
            context_json=_dumps(context) if context else None,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return {
            "status": "pending_confirmation",
            "pending_action_id": row.id,
            "summary": summary,
        }

    # manage: run now, audit success and failure alike.
    try:
        result = await executor()
    except Exception:
        try:
            await _record_log(
                db, user_id=user_id, tool=name, args=args, approved=True,
                before_json=None, after_json=None,
            )
            await db.commit()
        except Exception:
            await db.rollback()
        raise

    after_json = None
    try:
        after_json = _dumps(result)
    except Exception:
        after_json = str(result)
    await _record_log(
        db, user_id=user_id, tool=name, args=args, approved=True,
        before_json=None, after_json=after_json,
    )
    await db.commit()
    return result


def _resolver_arity(resolver: Callable[..., Any]) -> int:
    try:
        params = [
            param for param in inspect.signature(resolver).parameters.values()
            if param.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
    except (TypeError, ValueError):
        return 2
    return len(params)


async def _resolve_executor(resolver, tool, args, context):
    if _resolver_arity(resolver) >= 3:
        resolved = resolver(tool, args, context)
    else:
        resolved = resolver(tool, args)
    if inspect.isawaitable(resolved):
        resolved = await resolved
    return resolved


async def _claim_pending(db: AsyncSession, action_id: int, user_id: int, status: str) -> bool:
    result = await db.execute(
        update(AiPendingAction)
        .where(
            AiPendingAction.id == action_id,
            AiPendingAction.user_id == user_id,
            AiPendingAction.status == "pending",
        )
        .values(status=status, decided_at=utc_now_db())
    )
    return result.rowcount == 1


async def _load_owned(db: AsyncSession, action_id: int, user_id: int) -> AiPendingAction:
    row = await db.scalar(
        select(AiPendingAction).where(
            AiPendingAction.id == action_id,
            AiPendingAction.user_id == user_id,
        )
    )
    if row is None:
        raise PendingActionNotFound()
    if row.status != "pending":
        raise PendingActionAlreadyDecided()
    return row


async def approve_action(
    db: AsyncSession,
    user_id: int,
    action_id: int,
    executor_resolver: Callable[..., Any],
) -> Any:
    """Approve and execute a pending action exactly once."""
    row = await _load_owned(db, action_id, user_id)
    tool = row.tool
    args = _loads(row.args_json, {})
    context = _loads(row.context_json, {})

    if not await _claim_pending(db, action_id, user_id, "approved"):
        await db.rollback()
        raise PendingActionAlreadyDecided()
    await db.commit()

    try:
        executor = await _resolve_executor(executor_resolver, tool, args, context)
        if callable(executor):
            result = executor()
            if inspect.isawaitable(result):
                result = await result
        else:
            result = executor
    except Exception as exc:
        # 抢占时已经标了 approved；执行炸了必须改成 failed，否则用户以为动作生效了，
        # 而且 list 接口按 pending 过滤，failed 行不会一直挂在聊天流里。
        await db.execute(
            update(AiPendingAction)
            .where(AiPendingAction.id == action_id, AiPendingAction.user_id == user_id)
            .values(status="failed", error_message=str(exc)[:2000])
        )
        await db.commit()
        try:
            await _record_log(
                db, user_id=user_id, tool=tool, args=args, approved=False,
                before_json=None, after_json=None,
            )
            await db.commit()
        except Exception:
            await db.rollback()
        raise PendingActionExecutionFailed(str(exc)[:500]) from exc

    after_json = None
    try:
        after_json = _dumps(result)
    except Exception:
        after_json = str(result)
    await db.execute(
        update(AiPendingAction)
        .where(AiPendingAction.id == action_id, AiPendingAction.user_id == user_id)
        .values(result_json=after_json, error_message=None)
    )
    await db.commit()
    await _record_log(
        db, user_id=user_id, tool=tool, args=args, approved=True,
        before_json=None, after_json=after_json,
    )
    await db.commit()
    return result


async def reject_action(db: AsyncSession, user_id: int, action_id: int) -> None:
    """Reject a pending action without executing it."""
    row = await _load_owned(db, action_id, user_id)
    tool = row.tool
    args = _loads(row.args_json, {})

    if not await _claim_pending(db, action_id, user_id, "rejected"):
        await db.rollback()
        raise PendingActionAlreadyDecided()
    await db.commit()

    await _record_log(
        db, user_id=user_id, tool=tool, args=args, approved=False,
        before_json=None, after_json=None,
    )
    await db.commit()
