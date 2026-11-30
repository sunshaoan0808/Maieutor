"""In-process registry for mid-turn user steering on active streaming chat turns.

When a turn is inside a multi-round tool loop (`phase == "tool_loop"`), a user
can submit a steering correction via `POST /api/chat/turns/{turn_id}/steer`.
The active `run_turn` loop drains queued steering instructions before starting
the next model round, keeping all already-collected tool results intact.

When the model has already begun streaming final visible text (`phase ==
"streaming_text"`) or the turn does not run a tool loop, steering reports
`mode="soft_interrupt"` so the client can seamlessly soft-interrupt, preserve
the partial answer, and immediately dispatch the redirected follow-up turn.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import time
from typing import Literal, Optional

TurnPhase = Literal["tool_loop", "streaming_text", "closed"]
MAX_PENDING_STEERS = 5
MAX_STEER_CHARS = 2000


@dataclass
class ActiveTurnHandle:
    turn_id: str
    user_id: int
    conversation_id: Optional[int]
    supports_mid_loop: bool
    phase: TurnPhase = "tool_loop"
    pending: deque[str] = field(default_factory=deque)
    created_at: float = field(default_factory=time.monotonic)


_ACTIVE_TURNS: dict[str, ActiveTurnHandle] = {}


def register_active_turn(
    turn_id: str,
    *,
    user_id: int,
    conversation_id: Optional[int],
    supports_mid_loop: bool,
) -> ActiveTurnHandle:
    handle = ActiveTurnHandle(
        turn_id=str(turn_id),
        user_id=int(user_id),
        conversation_id=int(conversation_id) if conversation_id is not None else None,
        supports_mid_loop=bool(supports_mid_loop),
        phase="tool_loop" if supports_mid_loop else "streaming_text",
    )
    _ACTIVE_TURNS[handle.turn_id] = handle
    return handle


def mark_turn_phase(turn_id: str, phase: TurnPhase) -> None:
    handle = _ACTIVE_TURNS.get(str(turn_id))
    if handle is None:
        return
    if not handle.supports_mid_loop and phase == "tool_loop":
        return
    handle.phase = phase


def drain_turn_steers(turn_id: str) -> list[str]:
    handle = _ACTIVE_TURNS.get(str(turn_id))
    if handle is None or not handle.pending:
        return []
    out = list(handle.pending)
    handle.pending.clear()
    return out


def unregister_active_turn(turn_id: str) -> None:
    handle = _ACTIVE_TURNS.pop(str(turn_id), None)
    if handle is not None:
        handle.phase = "closed"
        handle.pending.clear()


def try_steer_active_turn(
    turn_id: str,
    *,
    user_id: int,
    message: str,
    conversation_id: Optional[int] = None,
) -> dict:
    """Attempt to inject a steering correction into an active owner-scoped turn.

    Never reveals whether an unknown or foreign turn_id exists.
    """
    clean = " ".join((message or "").split())[:MAX_STEER_CHARS].strip()
    if not clean:
        return {"accepted": False, "mode": "soft_interrupt", "reason": "empty"}

    handle = _ACTIVE_TURNS.get(str(turn_id))
    if handle is None or handle.user_id != int(user_id):
        return {"accepted": False, "mode": "soft_interrupt", "reason": "inactive"}
    if conversation_id is not None and handle.conversation_id is not None:
        if int(conversation_id) != handle.conversation_id:
            return {"accepted": False, "mode": "soft_interrupt", "reason": "inactive"}
    if not handle.supports_mid_loop or handle.phase != "tool_loop":
        return {"accepted": False, "mode": "soft_interrupt", "reason": handle.phase}
    if len(handle.pending) >= MAX_PENDING_STEERS:
        return {"accepted": False, "mode": "soft_interrupt", "reason": "queue_full"}

    handle.pending.append(clean)
    return {"accepted": True, "mode": "mid_loop", "pending_count": len(handle.pending)}
