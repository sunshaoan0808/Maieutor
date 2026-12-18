"""Isolated lifecycle regressions: no live providers or application database."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.ai.codecs import ChatCompletionsCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn
from app.services.chat_stream_pump import TurnTimelineRecorder, pump_durable_chunks
from app.services.tool_registry import COACH_READ_TOOLS
from app.utils.async_cleanup import cancel_and_drain, close_stream


def pump(stream, *, save=None, collected=None, timeline=None):
    return pump_durable_chunks(
        stream, body=None, user_id=1, request_hash="test",
        collected_reply=collected if collected is not None else [],
        timeline_recorder=timeline if timeline is not None else TurnTimelineRecorder(),
        save_progress_fn=save or AsyncMock(), flush_interval=0, flush_max_chars=1,
    )


@pytest.mark.asyncio
async def test_disconnect_cancels_pending_anext_and_runs_stream_finally():
    entered, closed = asyncio.Event(), asyncio.Event()
    advancing = []

    async def source():
        try:
            advancing.append(asyncio.current_task())
            entered.set()
            await asyncio.Event().wait()
            yield "never"
        finally:
            closed.set()

    iterator = pump(source())
    consumer = asyncio.create_task(anext(iterator))
    await entered.wait()
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await consumer
    assert closed.is_set()
    assert all(task.done() for task in advancing)


@pytest.mark.asyncio
async def test_generator_close_closes_suspended_upstream():
    closed = asyncio.Event()

    async def source():
        try:
            yield "one"
            yield "two"
        finally:
            closed.set()

    iterator = pump(source())
    assert await anext(iterator) == "one"
    await iterator.aclose()
    assert closed.is_set()


@pytest.mark.asyncio
async def test_tool_separator_identical_in_sse_checkpoint_and_timeline():
    async def source():
        yield "before"
        yield {"type": "tool_call_started", "call_id": "call"}
        yield {"type": "tool_call_finished", "call_id": "call"}
        yield "after"

    collected, checkpoints = [], []
    timeline = TurnTimelineRecorder()

    async def save(**kwargs):
        checkpoints.append(kwargs["content"])

    events = [event async for event in pump(
        source(), save=save, collected=collected, timeline=timeline)]
    text = "".join(event for event in events if isinstance(event, str))
    assert text == checkpoints[-1] == "".join(collected) == "before\n\nafter"
    assert "".join(item["text"] for item in timeline.items if item["type"] == "text") == text
    assert [item["type"] for item in timeline.items] == ["text", "tools", "text"]


@pytest.mark.asyncio
async def test_cleanup_error_preserves_persistence_exception():
    original = ValueError("checkpoint failed")

    class Source:
        def __aiter__(self):
            return self

        async def __anext__(self):
            return "text"

        async def aclose(self):
            raise RuntimeError("close failed")

    iterator = pump(Source(), save=AsyncMock(side_effect=original))
    with pytest.raises(ValueError) as raised:
        await anext(iterator)
    assert raised.value is original


@pytest.mark.asyncio
async def test_every_text_batch_waits_for_its_checkpoint():
    entered, release = asyncio.Event(), asyncio.Event()
    durable = []

    async def source():
        yield "first"
        yield "second"

    async def save(**kwargs):
        entered.set()
        await release.wait()
        durable.append(kwargs["content"])

    iterator = pump(source(), save=save)
    try:
        for expected, content in [("first", "first"), ("second", "firstsecond")]:
            entered.clear()
            release.clear()
            task = asyncio.create_task(anext(iterator))
            await asyncio.wait_for(entered.wait(), 1)
            assert not task.done()
            release.set()
            assert await task == expected
            assert durable[-1] == content
    finally:
        release.set()
        await iterator.aclose()


@pytest.mark.asyncio
async def test_slow_checkpoint_does_not_restart_the_batching_window(monkeypatch):
    import app.services.chat_stream_pump as module

    clock = [100.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    saved = []

    async def source():
        yield "first"
        yield "second"
        await asyncio.Event().wait()

    async def save(**kwargs):
        saved.append(kwargs["content"])
        clock[0] += 1.0

    iterator = pump_durable_chunks(
        source(), body=None, user_id=1, request_hash="test",
        collected_reply=[], timeline_recorder=TurnTimelineRecorder(),
        save_progress_fn=save, flush_interval=0.5, flush_max_chars=128,
    )
    try:
        assert await anext(iterator) == "first"
        # No real half-second timer should be needed after a slow commit.
        assert await asyncio.wait_for(anext(iterator), 0.2) == "second"
        assert saved == ["first", "firstsecond"]
    finally:
        await iterator.aclose()


@pytest.mark.asyncio
async def test_thinking_events_without_pending_text_do_not_write_checkpoints():
    events = [{"type": "thinking_delta", "text": "reason"} for _ in range(3)]

    async def source():
        for event in events:
            yield event

    save = AsyncMock()
    timeline = TurnTimelineRecorder()
    assert [event async for event in pump(source(), save=save, timeline=timeline)] == events
    save.assert_not_awaited()
    assert timeline.items == [{"type": "thinking", "text": "reasonreasonreason"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_mode", ["cancel", "close"])
async def test_tool_batch_and_deduplicated_reads_are_joined(exit_mode):
    active = set()
    entered, finalized = asyncio.Event(), asyncio.Event()

    async def transport(provider, codec, body):
        for call_id, query in [("a", "same"), ("b", "same"), ("c", "different")]:
            yield NormalizedEvent("ToolCallDone", {
                "id": call_id, "name": "search_notes", "arguments": {"query": query}})

    async def execute(name, args):
        active.add(asyncio.current_task())
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            active.remove(asyncio.current_task())
            finalized.set()

    provider = SimpleNamespace(
        codec=ChatCompletionsCodec(), model="fake",
        model_profile=resolve_profile("", "fake"))
    iterator = run_turn(
        provider=provider, messages=[{"role": "user", "content": "test"}],
        system_prompt="", user_id=1, execute=execute,
        enabled_tools={"search_notes": COACH_READ_TOOLS["search_notes"]},
        heartbeat_interval=0.01, stream_transport=transport)
    # All started events precede task creation.
    for _ in range(3):
        assert (await anext(iterator))["type"] == "tool_call_started"
    before = asyncio.all_tasks()
    pending = asyncio.create_task(anext(iterator))
    await entered.wait()
    if exit_mode == "cancel":
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    else:
        assert (await pending)["type"] == "heartbeat"
        await iterator.aclose()
    assert finalized.is_set()
    assert not active
    assert not (asyncio.all_tasks() - before - {asyncio.current_task()})


@pytest.mark.asyncio
async def test_turn_closes_transport_when_closed_during_text_yield():
    closed = asyncio.Event()

    async def transport(*args):
        try:
            yield NormalizedEvent("TextDelta", {"text": "text"})
        finally:
            closed.set()

    iterator = run_turn(
        provider=SimpleNamespace(codec=ChatCompletionsCodec(), model="fake",
                                 model_profile=resolve_profile("", "fake")),
        messages=[], system_prompt="", user_id=1, execute=AsyncMock(),
        enabled_tools={}, stream_transport=transport)
    assert await anext(iterator) == "text"
    await iterator.aclose()
    assert closed.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["done", "close", "error", "cancel"])
async def test_chat_codec_closes_sdk_stream(mode):
    entered = asyncio.Event()

    class SDKStream:
        close = AsyncMock()

        def __aiter__(self):
            return self

        async def __anext__(self):
            if mode == "error":
                raise ValueError("provider failed")
            if mode == "cancel":
                entered.set()
                await asyncio.Event().wait()
            if mode == "done":
                raise StopAsyncIteration
            return {"choices": [{"delta": {"content": "text"}}]}

    sdk_stream = SDKStream()
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=AsyncMock(return_value=sdk_stream))))
    iterator = ChatCompletionsCodec().stream(client, {})
    if mode == "done":
        assert [event async for event in iterator] == []
    elif mode == "error":
        with pytest.raises(ValueError, match="provider failed"):
            await anext(iterator)
    elif mode == "close":
        await anext(iterator)
        await iterator.aclose()
    else:
        task = asyncio.create_task(anext(iterator))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    sdk_stream.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_cleanup_timeout_does_not_close_running_iterator():
    entered, release = asyncio.Event(), asyncio.Event()

    async def resistant():
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()

    task = asyncio.create_task(resistant())
    await entered.wait()
    try:
        assert not await cancel_and_drain([task], timeout=0.01)
        assert not task.done()
    finally:
        release.set()
        await task


@pytest.mark.asyncio
async def test_external_cancellation_during_close_is_not_swallowed():
    entered = asyncio.Event()

    class Stream:
        async def aclose(self):
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(close_stream(Stream()))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_guard_lesson_stream_streams_normal_sentences_immediately_and_preserves_full_reply():
    from app.services.chat_delivery import guard_lesson_stream

    gate = asyncio.Event()
    chunks = ["第一句结论。", "第二句", "继续展开，", "没有卡顿。", "请先判断", "分母是否为零。"]

    async def source():
        yield chunks[0]
        yield chunks[1]
        await gate.wait()
        for c in chunks[2:]:
            yield c

    it = guard_lesson_stream(source(), no_followup=True, records=[])
    # First sentence AND opening of second sentence stream immediately without waiting on gate or truncating.
    assert await anext(it) == "第一句结论。"
    assert await anext(it) == "第二句"
    gate.set()
    rest = "".join([c async for c in it])
    assert rest == "继续展开，没有卡顿。请先判断分母是否为零。"


@pytest.mark.asyncio
async def test_pump_background_checkpoint_does_not_block_text_yield_and_flushes_at_end():
    save_started = asyncio.Event()
    release_save = asyncio.Event()
    saved_snapshots = []

    async def slow_save(body, user_id, request_hash, content, timeline):
        save_started.set()
        await release_save.wait()
        saved_snapshots.append(content)

    async def source():
        yield "hello "
        yield "world"
        yield {"type": "tool_call_started", "tool": "search_notes"}

    collected = []
    it = pump_durable_chunks(
        source(), body=None, user_id=1, request_hash="bg",
        collected_reply=collected, timeline_recorder=TurnTimelineRecorder(),
        save_progress_fn=slow_save, flush_interval=0, flush_max_chars=1,
        background_checkpoint=True,
    )
    # Both text chunks must yield immediately even while slow_save is blocked.
    assert await anext(it) == "hello "
    assert await anext(it) == "world"
    await asyncio.wait_for(save_started.wait(), timeout=1.0)
    # Next item is a tool event, which flushes pending background checkpoint before yielding.
    release_save.set()
    tool_evt = await asyncio.wait_for(anext(it), timeout=1.0)
    assert tool_evt["type"] == "tool_call_started"
    with pytest.raises(StopAsyncIteration):
        await anext(it)
    assert "".join(collected) == "hello world"
    assert saved_snapshots[-1] == "hello world"
