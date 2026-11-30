"""Durable chunk pump and turn timeline recorder for streamed chat replies."""
from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

from app.utils.async_cleanup import cancel_and_drain, close_stream


class TurnTimelineRecorder:
    """Maintains an ordered timeline of text, thinking, and tool blocks for one turn."""

    def __init__(self, items: Optional[list[dict]] = None) -> None:
        self.items: list[dict] = list(items) if items is not None else []

    def record_text(self, piece: str) -> None:
        if not piece:
            return
        if self.items and self.items[-1].get("type") == "text":
            self.items[-1]["text"] += piece
        else:
            self.items.append({"type": "text", "text": piece})

    def record_thinking(self, piece: str) -> None:
        if not piece:
            return
        if self.items and self.items[-1].get("type") == "thinking":
            current_text = self.items[-1]["text"]
            if len(current_text) < 6000:
                self.items[-1]["text"] = (current_text + piece)[:6000]
        else:
            self.items.append({"type": "thinking", "text": piece[:6000]})

    def record_tool(self, call_id: str) -> None:
        if not call_id:
            return
        if self.items and self.items[-1].get("type") == "tools":
            ids = self.items[-1]["call_ids"]
            if call_id not in ids:
                ids.append(call_id)
        else:
            self.items.append({"type": "tools", "call_ids": [call_id]})

    def snapshot(self) -> Optional[list[dict]]:
        return self.items if self.items else None


async def pump_durable_chunks(
    chunk_stream: AsyncIterator[Any],
    *,
    body: Any,
    user_id: int,
    request_hash: str,
    collected_reply: list[str],
    timeline_recorder: TurnTimelineRecorder,
    save_progress_fn: Callable[..., Awaitable[Any]],
    flush_interval: float,
    flush_max_chars: int,
) -> AsyncIterator[Any]:
    """Commit streamed text before yielding, batching subsequent chunks per interval.

    The first chunk is flushed immediately; later ones are grouped by
    ``flush_interval`` / ``flush_max_chars``, and a deadline releases held text
    whenever the upstream provider pauses.
    """
    iterator = chunk_stream.__aiter__()
    pending: list[str] = []
    pending_chars = 0
    last_flush = 0.0
    next_chunk: Optional[asyncio.Future] = None
    try:
        while True:
            if next_chunk is None:
                next_chunk = asyncio.ensure_future(iterator.__anext__())
            timeout = None
            if pending:
                timeout = max(0.0, flush_interval - (time.monotonic() - last_flush))
            done, _ = await asyncio.wait({next_chunk}, timeout=timeout)
            if done:
                arrived, next_chunk = next_chunk, None
                try:
                    chunk = arrived.result()
                except StopAsyncIteration:
                    break
                if not chunk:
                    continue
                if isinstance(chunk, dict):
                    if pending:
                        await save_progress_fn(
                            body=body,
                            user_id=user_id,
                            content="".join(collected_reply),
                            request_hash=request_hash,
                            timeline=timeline_recorder.snapshot(),
                        )
                        yield "".join(pending)
                        pending.clear()
                        pending_chars = 0
                    kind = chunk.get("type")
                    if kind == "thinking_delta":
                        timeline_recorder.record_thinking(str(chunk.get("text") or ""))
                    elif kind == "tool_call_started" and chunk.get("call_id"):
                        timeline_recorder.record_tool(str(chunk["call_id"]))
                    elif kind == "steer_applied":
                        timeline_recorder.record_tool(f"steer-{chunk.get('round', 0)}")
                    yield chunk
                    continue
                if (
                    timeline_recorder.items
                    and timeline_recorder.items[-1].get("type") == "tools"
                    and collected_reply
                    and not "".join(collected_reply).endswith("\n")
                    and not chunk.startswith("\n")
                ):
                    # The timeline text projection, durable content and SSE
                    # must all contain the same post-tool separator.
                    chunk = "\n\n" + chunk
                collected_reply.append(chunk)
                timeline_recorder.record_text(chunk)
                pending.append(chunk)
                pending_chars += len(chunk)
                if (
                    time.monotonic() - last_flush < flush_interval
                    and pending_chars < flush_max_chars
                ):
                    continue
            await save_progress_fn(
                body=body,
                user_id=user_id,
                content="".join(collected_reply),
                request_hash=request_hash,
                timeline=timeline_recorder.snapshot(),
            )
            yield "".join(pending)
            pending.clear()
            pending_chars = 0
            last_flush = time.monotonic()
        if pending:
            await save_progress_fn(
                body=body,
                user_id=user_id,
                content="".join(collected_reply),
                request_hash=request_hash,
                timeline=timeline_recorder.snapshot(),
            )
            yield "".join(pending)
    finally:
        drained = await cancel_and_drain([next_chunk] if next_chunk is not None else [])
        if drained:
            await close_stream(iterator)
