"""Stage E: typed, ordered public SSE envelopes for the existing durable chat stream.

The stream wrapper does not make or retry any tool calls. It emits only events
already observed from run_turn and never exposes private reasoning or tool args.
History remains anchored in owner-scoped ChatTurn/ChatToolCall receipts.
"""
from collections.abc import AsyncIterator, Awaitable, Callable
import json
import logging

from app.utils.utc import utc_now_iso

logger = logging.getLogger(__name__)

_PUBLIC_EVENTS = frozenset({
    "tool_call_started", "tool_call_finished", "tool_call_failed",
    "context_compacted", "loop_stopped", "draft_created", "steer_applied", "action_result",
})


async def execution_event_stream(
    source: AsyncIterator[str], run_id: str,
    on_metadata_event: Callable[[dict], Awaitable[None]] | None = None,
) -> AsyncIterator[str]:
    seq = 0
    ended = False
    started_tools = False
    delivery_failed = False

    async def encode(payload: dict) -> str:
        nonlocal seq
        seq += 1
        event = dict(payload)
        event["run_id"] = run_id
        event["seq"] = seq
        event["event_id"] = f"{run_id}:{seq}"
        event["timestamp"] = utc_now_iso()
        if "call_id" in event and "step_id" not in event:
            event["step_id"] = str(event["call_id"])[:128]
        # Persist bounded public metadata before showing event success.
        # Generated text, tool arguments, and model thoughts never reach the
        # journal. A metadata-journal failure cannot destroy the main chat
        # stream: independently persisted ChatToolCall receipts remain usable.
        if on_metadata_event is not None and event.get("type") != "text_delta":
            try:
                journal_event = {k: v for k, v in event.items() if k != "message"}
                await on_metadata_event(journal_event)
            except Exception as exc:
                logger.warning("Agent metadata journal unavailable: %s", type(exc).__name__)
        # Preserve the legacy one-data-frame shape for existing clients.
        # Structured event_id/seq provide dedupe; POST cannot auto-resume SSE.
        return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    yield await encode({"type": "run_started", "status": "running"})
    try:
        async for frame in source:
            if frame.startswith(":"):
                yield frame
                continue
            if not frame.startswith("data: "):
                yield frame
                continue
            raw = frame[6:].strip()
            if raw == "[DONE]":
                if delivery_failed:
                    yield await encode({"type": "run_failed", "status": "failed"})
                else:
                    yield await encode({"type": "run_completed", "status": "completed"})
                ended = True
                yield frame
                continue
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                # Preserve legacy frames rather than passing malformed text to
                # a new structured-event parser.
                yield frame
                continue
            if not isinstance(data, dict):
                yield frame
                continue
            if data.get("error"):
                # The original error frame is still delivered to legacy clients.
                # Do not duplicate sensitive provider errors in process metadata.
                yield await encode({"type": "run_failed", "status": "failed"})
                yield frame
                continue
            kind = str(data.get("type", ""))
            if kind == 'action_result':
                delivery_failed = data.get('status') == 'not_delivered'
            if kind == "tool_call_started" and not started_tools:
                started_tools = True
                yield await encode({"type": "phase_started", "phase": "tool_execution", "status": "running"})
            if kind == "draft_created":
                # A draft is never confirmation of a write.
                draft = data.get("draft")
                if isinstance(draft, dict) and draft.get("id"):
                    yield await encode({
                        "type": "confirmation_required",
                        "status": "pending",
                        "draft_id": draft.get("id"),
                    })
            if not kind and isinstance(data.get("content"), str):
                data["type"] = "text_delta"
            # Existing structured events and visible text deltas get stable
            # ordering, without inventing progress percentages or model thoughts.
            if data.get("type") in _PUBLIC_EVENTS:
                if data["type"] == "draft_created":
                    # Draft payload belongs to the existing, owner-scoped draft
                    # rendering path. Keep its legacy shape without copying it
                    # into a new execution log.
                    yield frame
                    continue
                allowed = {
                    "type", "call_id", "tool", "label", "preview", "status",
                    "summary", "duration_ms", "round", "phase", "reason", "rounds", "message",
                }
                public = {key: val for key, val in data.items() if key in allowed}
                if "preview" in public:
                    public["preview"] = str(public["preview"])[:180]
                if "summary" in public:
                    public["summary"] = str(public["summary"])[:300]
                if "message" in public:
                    public["message"] = str(public["message"])[:400]
                yield await encode(public)
            elif data.get("type") == "text_delta":
                # Visible assistant text is handled by the existing chat UI,
                # never persisted as private run-event metadata.
                yield await encode(data)
            else:
                yield frame
    except GeneratorExit:
        raise
    # Disconnection/cancellation cannot safely send a final SSE frame after the
    # consumer stops. The browser must treat absence of [DONE] as interrupted;
    # existing chat_progress persists that status.
    finally:
        if not ended:
            pass
