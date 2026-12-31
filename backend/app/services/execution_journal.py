"""Append-only, owner-scoped Agent execution metadata.

The journal intentionally does not store prompt text, generated text, tool
arguments, previews, tool outputs, provider errors or private reasoning.
SSE seq may have gaps because text tokens are deliberately not retained.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.models.chat import ChatTurn
from app.models.execution_journal import ChatExecutionEvent

_ALLOWED_TYPES = frozenset({
    "run_started", "phase_started", "tool_call_started", "tool_call_finished",
    "tool_call_failed", "confirmation_required", "context_compacted",
    "loop_stopped", "run_completed", "run_failed", "run_cancelled", "action_result",
})
_ALLOWED_STATUS = frozenset({
    "running", "ok", "completed", "failed", "error", "interrupted",
    "pending", "cancelled", "started", "stopped",
    "created", "needs_input", "disabled", "not_delivered", "saved", "unchanged", "found", "empty",
})
_ALLOWED_PHASES = frozenset({
    "tool_execution", "response", "preparing", "finalizing",
})
_SAFE_TOKEN = re.compile(r"^[a-zA-Z0-9_.:-]{1,128}$")


def sanitize_execution_event(raw: Mapping[str, object]) -> dict | None:
    """Allowlist only public metadata; never persist raw SSE fields."""
    kind = raw.get("type")
    if kind not in _ALLOWED_TYPES:
        return None
    seq = raw.get("seq")
    run_id = raw.get("run_id")
    if isinstance(seq, bool) or not isinstance(seq, int) or not 1 <= seq <= 1_000_000:
        return None
    if not isinstance(run_id, str) or not 1 <= len(run_id) <= 36:
        return None
    event: dict = {
        "type": kind, "run_id": run_id, "seq": seq,
        "event_id": f"{run_id}:{seq}",
    }
    timestamp = raw.get("timestamp")
    if isinstance(timestamp, str) and len(timestamp) <= 40:
        event["timestamp"] = timestamp
    for key in ("call_id", "step_id", "tool"):
        value = raw.get(key)
        if isinstance(value, str) and _SAFE_TOKEN.fullmatch(value):
            event[key] = value
    status = raw.get("status")
    if isinstance(status, str) and status in _ALLOWED_STATUS:
        event["status"] = status
    phase = raw.get("phase")
    if isinstance(phase, str) and phase in _ALLOWED_PHASES:
        event["phase"] = phase
    for key in ("duration_ms", "round", "draft_id"):
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000:
            event[key] = value
    return event


async def append_execution_event(
    user_id: int, conversation_id: int, event: Mapping[str, object],
    *, sessionmaker=None,
) -> bool:
    """Persist a new durable metadata event before publishing it.

    Duplicate retries are idempotent by (turn_id, seq). Never overwrite existing
    entries, especially when the retry has conflicting content.
    """
    safe = sanitize_execution_event(event)
    if safe is None or not conversation_id:
        return False
    if sessionmaker is None:
        from app.database import async_session_maker
        sessionmaker = async_session_maker
    run_id = safe["run_id"]
    seq = safe["seq"]
    async with sessionmaker() as db:
        owned_turn = await db.scalar(select(ChatTurn.id).where(
            ChatTurn.id == run_id, ChatTurn.user_id == user_id,
            ChatTurn.conversation_id == conversation_id,
        ))
        if owned_turn is None:
            return False
        previous = await db.scalar(select(ChatExecutionEvent).where(
            ChatExecutionEvent.turn_id == run_id, ChatExecutionEvent.seq == seq))
        if previous is not None:
            return previous.payload == safe
        db.add(ChatExecutionEvent(
            user_id=user_id, conversation_id=conversation_id, turn_id=run_id,
            seq=seq, type=str(safe["type"]), payload=safe,
        ))
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            previous = await db.scalar(select(ChatExecutionEvent).where(
                ChatExecutionEvent.turn_id == run_id, ChatExecutionEvent.seq == seq))
            return previous is not None and previous.payload == safe
    return True


async def list_execution_events(
    db: AsyncSession,
    *, user_id: int, conversation_id: int, run_id: str,
    after_seq: int = 0, limit: int = 50,
) -> tuple[list[dict], bool]:
    rows = (await db.scalars(select(ChatExecutionEvent).where(
        ChatExecutionEvent.user_id == user_id,
        ChatExecutionEvent.conversation_id == conversation_id,
        ChatExecutionEvent.turn_id == run_id,
        ChatExecutionEvent.seq > after_seq,
    ).order_by(ChatExecutionEvent.seq).limit(limit + 1))).all()
    return [row.payload for row in rows[:limit]], len(rows) > limit
