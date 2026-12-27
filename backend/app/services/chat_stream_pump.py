"""Durable chunk pump and turn timeline recorder for streamed chat replies."""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

from app.utils.async_cleanup import cancel_and_drain, close_stream

logger = logging.getLogger(__name__)


class TurnTimelineRecorder:
    """Maintains an ordered timeline of text, thinking, and tool blocks for one turn."""

    def __init__(self, items: Optional[list[dict]] = None) -> None:
        self.items: list[dict] = list(items) if items is not None else []

    def record_text(self, piece: str) -> None:
        if not piece:
            return
        if self.items and self.items[-1].get("type") == "text":
            self.items[-1]["text"] += piece
        elif piece.strip():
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
    background_checkpoint: bool = False,
) -> AsyncIterator[Any]:
    """Stream text smoothly while maintaining durable turn checkpoints.

    When ``background_checkpoint`` is False (legacy synchronous mode), each
    grouped batch commits before yielding. When True (live SSE streaming),
    text chunks yield immediately with 0ms DB stall while a single coalesced
    background task checkpoints progress periodically and flushes cleanly at
    tool boundaries and stream completion.
    """
    iterator = chunk_stream.__aiter__()
    next_chunk: Optional[asyncio.Future] = None

    if background_checkpoint:
        dirty_chars = 0
        last_checkpoint = 0.0
        bg_task: Optional[asyncio.Task[Any]] = None

        async def _run_checkpoint(content_snap: str, timeline_snap: Optional[list[dict]]) -> None:
            try:
                await save_progress_fn(
                    body=body,
                    user_id=user_id,
                    content=content_snap,
                    request_hash=request_hash,
                    timeline=timeline_snap,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Background chat progress checkpoint failed", exc_info=True)

        def _maybe_schedule_checkpoint(*, force: bool = False) -> None:
            nonlocal dirty_chars, last_checkpoint, bg_task
            if dirty_chars <= 0:
                return
            if bg_task is not None and not bg_task.done():
                return
            now = time.monotonic()
            if not force and last_checkpoint > 0.0 and (now - last_checkpoint < flush_interval and dirty_chars < flush_max_chars):
                return
            content_snap = "".join(collected_reply)
            timeline_snap = copy.deepcopy(timeline_recorder.snapshot())
            dirty_chars = 0
            last_checkpoint = now
            bg_task = asyncio.create_task(_run_checkpoint(content_snap, timeline_snap))

        async def _drain_checkpoint(*, flush_dirty: bool = True) -> None:
            nonlocal dirty_chars, last_checkpoint, bg_task
            if bg_task is not None:
                task = bg_task
                bg_task = None
                try:
                    await task
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
            if flush_dirty and dirty_chars > 0:
                content_snap = "".join(collected_reply)
                timeline_snap = copy.deepcopy(timeline_recorder.snapshot())
                dirty_chars = 0
                last_checkpoint = time.monotonic()
                await _run_checkpoint(content_snap, timeline_snap)

        try:
            while True:
                if next_chunk is None:
                    next_chunk = asyncio.ensure_future(iterator.__anext__())
                done, _ = await asyncio.wait({next_chunk})
                arrived, next_chunk = next_chunk, None
                try:
                    chunk = arrived.result()
                except StopAsyncIteration:
                    break
                if not chunk:
                    continue
                if isinstance(chunk, dict):
                    kind = chunk.get("type")
                    if kind == "thinking_delta":
                        timeline_recorder.record_thinking(str(chunk.get("text") or ""))
                    elif kind == "tool_call_started" and chunk.get("call_id"):
                        await _drain_checkpoint(flush_dirty=True)
                        timeline_recorder.record_tool(str(chunk["call_id"]))
                    elif kind == "steer_applied":
                        await _drain_checkpoint(flush_dirty=True)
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
                    chunk = "\n\n" + chunk
                collected_reply.append(chunk)
                timeline_recorder.record_text(chunk)
                dirty_chars += len(chunk)
                _maybe_schedule_checkpoint()
                yield chunk
            await _drain_checkpoint(flush_dirty=True)
        finally:
            pending_tasks: list[asyncio.Future[Any]] = []
            if next_chunk is not None:
                pending_tasks.append(next_chunk)
            if bg_task is not None and not bg_task.done():
                pending_tasks.append(bg_task)
            drained = await cancel_and_drain(pending_tasks)
            if drained:
                await close_stream(iterator)
        return

    pending: list[str] = []
    pending_chars = 0
    last_flush = 0.0

    async def flush_pending() -> str:
        nonlocal pending_chars, last_flush
        started = time.monotonic()
        await save_progress_fn(
            body=body,
            user_id=user_id,
            content="".join(collected_reply),
            request_hash=request_hash,
            timeline=timeline_recorder.snapshot(),
        )
        text = "".join(pending)
        pending.clear()
        pending_chars = 0
        last_flush = started
        return text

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
                        yield await flush_pending()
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
            yield await flush_pending()
        if pending:
            yield await flush_pending()
    finally:
        drained = await cancel_and_drain([next_chunk] if next_chunk is not None else [])
        if drained:
            await close_stream(iterator)
