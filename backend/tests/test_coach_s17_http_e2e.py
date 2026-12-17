"""S17 strict HTTP regression: production SDK really sends requests to a local upstream.

The server enforces wire-level tool payloads and returns real Chat Completions
streaming SSE and non-streaming digests. No injected synthetic runtime events.
"""
from __future__ import annotations

import json
import socket
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
import uvicorn
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

import app.models  # noqa: F401
from app.ai.factory import AIProviderFactory
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn, _tool_tokens
from app.database import Base
from app.models.chat import ChatConversation, ChatMessage, ChatActionDraft
from app.models.coach import CoachPreference
from app.models.memory import ConversationSummary
from app.models.notification import UserNotification
from app.models.question import WrongQuestion, ReviewSchedule
from app.models.user import User
from app.routers.chat import _coach_current_time_line, _detect_and_create_wrong_questions
from app.services.coach_chat_store import (
    HistoryMessage, coach_tool_declarations, plan_context_budget, prepare_context_window,
    estimate_wire_messages,
)
from app.services.coach_drafts import create_action_draft, decide_action_draft, get_drafts_for_messages
from app.services.coach_time_service import current_time_line, resolve_coach_time_zone
from app.services.context_builder import ContextBuilder, estimate_tokens
from app.services.tool_registry import COACH_READ_TOOLS

WIRE: list[dict] = []
STATE = {"digest_failure": False, "wrong_payload": [], "large_tool": False}


def _reply(content: str):
    return JSONResponse({"id": "fake-chat", "object": "chat.completion",
                         "model": "fake-coach",
                         "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                      "finish_reason": "stop"}]})


def _sse(deltas):
    async def chunks():
        for delta in deltas:
            yield "data: " + json.dumps({
                "id": "fake-chat", "object": "chat.completion.chunk", "model": "fake-coach",
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
            }, ensure_ascii=False) + "\n\n"
        yield 'data: {"id":"fake-chat","object":"chat.completion.chunk","model":"fake-coach","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
        yield "data: [DONE]\n\n"
    return StreamingResponse(chunks(), media_type="text/event-stream")


async def model_request(req: Request):
    body = await req.json()
    WIRE.append(body)
    assert body.get("model"), "missing actual model field"
    assert isinstance(body.get("messages"), list), "missing actual message objects"
    if not body.get("stream"):
        prompt = json.dumps(body.get("messages"), ensure_ascii=False)
        if "错题检测器" in prompt:
            return _reply(json.dumps(STATE["wrong_payload"], ensure_ascii=False))
        if STATE["digest_failure"]:
            return JSONResponse({"error": {"message": "digest unavailable", "type": "server_error"}},
                                status_code=500)
        if "JSON" in prompt or "摘要" in prompt:
            return _reply(json.dumps({"summary": "最初的学习暗号是蓝色海豚；保留早期用户事实、例子和未完成问题。"}, ensure_ascii=False))
        return _reply("普通回复")
    tools = body.get("tools", [])
    if tools:
        assert all(t.get("type") == "function" for t in tools), "malformed function declaration"
    if any(m.get("role") == "tool" for m in body["messages"]):
        if STATE["large_tool"]:
            return _sse([{"role": "assistant", "content": "查询完毕；原始工具记录可以继续查看。"}])
        return _sse([{"role": "assistant", "content": "依据工具返回结果回答。"}])
    last = next((m for m in reversed(body["messages"]) if m.get("role") == "user"), {})
    user_text = str(last.get("content", ""))
    if "测试大工具结果" in user_text and tools and body.get("tool_choice") != "none":
        return _sse([{"role": "assistant", "tool_calls": [{
            "index": 0, "id": "call_large_1", "type": "function",
            "function": {"name": "search_notes", "arguments": '{"query":"large"}'},
        }]}])
    return _sse([{"role": "assistant", "content": "蓝色海豚。"}])


APP = Starlette(routes=[Route("/v1/chat/completions", model_request, methods=["POST"])])


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def relay_port():
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(APP, host="127.0.0.1", port=port,
                                          log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("strict HTTP upstream failed to start")
    yield port
    server.should_exit = True
    thread.join(timeout=8)


@pytest_asyncio.fixture
async def db_fixture(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "s17.sqlite"))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        user = User(username="s17-owner", email="s17@example.test", hashed_password="x")
        db.add(user)
        await db.flush()
        conv = ChatConversation(user_id=user.id, title="实验")
        db.add(conv)
        await db.flush()
        owner, cid = user.id, conv.id
        await db.commit()
    yield sessions, owner, cid
    await engine.dispose()


def provider_for(port, context=24000):
    provider = AIProviderFactory.create_provider_from_settings(
        provider_name="custom", api_key="sk-local-fake", model="fake-coach",
        base_url=f"http://127.0.0.1:{port}/v1", api_protocol="chat_completions",
        max_context_tokens=context, max_output_tokens=2048)
    provider.model_profile = resolve_profile(
        f"http://127.0.0.1:{port}/v1", "fake-coach",
        user={"context_window": context, "max_output": 2048})
    provider.client.max_retries = 0
    return provider


async def send_via_real_sdk(sessions, owner, cid, provider, history, current,
                            enabled_tools, *, context_addition=None):
    prompt = "你是学习教练。每个回答都要记得最早的细节。\n" + current_time_line("Asia/Shanghai")
    declarations = coach_tool_declarations(provider, enabled_tools)
    plan = plan_context_budget(provider, prompt, current, tool_declarations=declarations)
    builder = ContextBuilder(token_budget=plan.extras_cap)
    if context_addition:
        builder.add("material:1", "material", {"text": context_addition}, priority=90,
                    truncatable=True)
    extras = builder.build().render()
    events = []
    async with sessions() as db:
        status = {}
        messages, system, summarized = await prepare_context_window(
            db, owner, cid, history, current, prompt, provider, plan=plan,
            extras_tokens=estimate_tokens(extras), compact_status=status)
        await db.commit()
    system += "\n" + extras if extras else ""
    body_begin = len(WIRE)
    response = []
    async def tool_executor(name, args, **_kwargs):
        return {"results": [{"title": "长资料", "text": "测" * 30000}]}
    async for item in run_turn(
        provider=provider, messages=messages, system_prompt=system,
        user_id=owner, execute=tool_executor, enabled_tools=enabled_tools, records=[]):
        if isinstance(item, str):
            response.append(item)
        else:
            events.append(item)
    delivered = [body for body in WIRE[body_begin:] if body.get("stream")]
    assert delivered and "".join(response), (delivered, events, response)
    for body in delivered:
        tool_tokens = _tool_tokens(body.get("tools", []))
        assert body["messages"][0]["role"] == "system"
        tokens = estimate_wire_messages(body["messages"]) + tool_tokens
        # The preparation estimator and the runtime estimator share the same
        # token accounting; every actual socket request must remain <= 80%.
        assert tokens <= plan.compress_at, (tokens, plan.compress_at, status)
    return "".join(response), delivered, status


@pytest.mark.asyncio
async def test_24k_repeat_compaction_real_sdk_no_stuck_and_summary_reused(db_fixture, relay_port):
    sessions, owner, cid = db_fixture
    WIRE.clear()
    STATE["digest_failure"] = False
    provider = provider_for(relay_port)
    history = []
    tools = {"search_notes": COACH_READ_TOOLS["search_notes"]}
    inputs = [
        "我最初的学习暗号是蓝色海豚，请记住。",
        *["关于概念反馈闭环的完整学习笔记：" + "科学实验验证思考过程" * 850 for _ in range(3)],
        "今天请说出最初那个暗号是什么？",
        "继续，最初暗号还记得吗？",
    ]
    summaries = []
    try:
        for n, content in enumerate(inputs):
            answer, sent, status = await send_via_real_sdk(
                sessions, owner, cid, provider, history,
                {"role": "user", "content": content}, tools,
                context_addition="可检索额外上下文" * 1000)
            assert "放不下" not in answer and "上下文空间已用完" not in answer
            if n >= 4:
                assert "[较早对话的 AI 累计摘要]" in sent[-1]["messages"][0]["content"]
                assert sent[-1]["messages"][0]["content"].count("[较早对话的 AI 累计摘要]") == 1
                assert "当前时间：" in sent[-1]["messages"][0]["content"]
                assert sent[-1]["messages"][-3:-1] == [row.wire() for row in history[-2:]]
            history += [
                HistoryMessage(id=10 + n * 2, role="user", content=content),
                HistoryMessage(id=11 + n * 2, role="assistant", content=answer),
            ]
            summaries.append(status)
        async with sessions() as db:
            row = await db.scalar(select(ConversationSummary).where(
                ConversationSummary.user_id == owner, ConversationSummary.conversation_id == cid))
            assert row is not None and row.covers_until_message_id
            assert "蓝色海豚" in row.compaction_summary
            assert row.summary is None
        assert any(x.get("phase") == "digest" for x in summaries)
        assert not summaries[-1]  # Reuse the durable prefix on the short follow-up.
    finally:
        await provider.client.close()


@pytest.mark.asyncio
async def test_digest_http_500_does_not_advance_cursor_and_later_recovers(db_fixture, relay_port):
    sessions, owner, cid = db_fixture
    provider = provider_for(relay_port, context=9000)
    history = [
        HistoryMessage(100+i, "user" if i % 2 == 0 else "assistant",
                       "复杂长期对话详细事实" * 420)
        for i in range(4)
    ]
    tools = {"search_notes": COACH_READ_TOOLS["search_notes"]}
    try:
        STATE["digest_failure"] = True
        answer, wire, status = await send_via_real_sdk(
            sessions, owner, cid, provider, history,
            {"role": "user", "content": "新一轮短问题"}, tools)
        assert answer and status.get("phase") == "fallback_trim"
        async with sessions() as db:
            existing = await db.scalar(select(ConversationSummary).where(
                ConversationSummary.conversation_id == cid))
            assert existing is None or not existing.covers_until_message_id
        STATE["digest_failure"] = False
        answer, wire, status = await send_via_real_sdk(
            sessions, owner, cid, provider, history,
            {"role": "user", "content": "稍后重试摘要"}, tools)
        assert answer and status.get("phase") == "digest"
        async with sessions() as db:
            row = await db.scalar(select(ConversationSummary).where(
                ConversationSummary.conversation_id == cid))
            assert row.covers_until_message_id >= 100
    finally:
        STATE["digest_failure"] = False
        await provider.client.close()


@pytest.mark.asyncio
async def test_large_tool_result_shortened_on_real_wire(db_fixture, relay_port):
    sessions, owner, cid = db_fixture
    WIRE.clear()
    STATE["large_tool"] = True
    provider = provider_for(relay_port, context=7000)
    try:
        answer, bodies, _ = await send_via_real_sdk(
            sessions, owner, cid, provider, [],
            {"role": "user", "content": "测试大工具结果"}, {
                "search_notes": COACH_READ_TOOLS["search_notes"]})
        assert "查询完毕" in answer
        assert len(bodies) >= 2
        results = [msg for body in bodies for msg in body["messages"] if msg.get("role") == "tool"]
        assert results
        assert all(len(msg["content"]) < 2000 for msg in results), [len(msg["content"]) for msg in results]
    finally:
        STATE["large_tool"] = False
        await provider.client.close()


@pytest.mark.asyncio
async def test_time_zone_header_preference_utc_and_invalid_values(db_fixture):
    sessions, owner, cid = db_fixture
    now = datetime(2026, 10, 13, 6, 5, tzinfo=timezone.utc)
    assert "星期二 14:05（Asia/Shanghai）" in current_time_line("Asia/Shanghai", now=now)
    assert "Tuesday 14:05 (Asia/Shanghai)" in current_time_line("Asia/Shanghai", "en-US", now=now)
    assert resolve_coach_time_zone("Invalid/Area", "Asia/Shanghai") == ("Asia/Shanghai", False)
    assert resolve_coach_time_zone("Invalid/Area", "Invalid/Area") == ("UTC", True)
    async with sessions() as db:
        db.add(CoachPreference(user_id=owner, time_zone="Asia/Tokyo"))
        await db.commit()
        header = Request({"type": "http", "headers": [
            (b"x-mnemox-time-zone", b"Asia/Shanghai"), (b"x-mnemox-locale", b"en-US")]})
        line = await _coach_current_time_line(db, owner, header)
        assert "Asia/Shanghai" in line and "Current time:" in line
        bad = Request({"type": "http", "headers": [
            (b"x-mnemox-time-zone", b"Invalid/Area")]})
        line = await _coach_current_time_line(db, owner, bad)
        assert "Asia/Tokyo" in line


@pytest.mark.asyncio
async def test_wrong_question_requires_user_evidence_and_confirmation(db_fixture, relay_port, monkeypatch):
    from app.config import settings
    from app.database import async_session_maker
    import app.database as database
    from app.routers import chat as chat_router

    sessions, owner, cid = db_fixture
    monkeypatch.setattr(settings, "KNOWLEDGE_V2_ENABLED", False)
    monkeypatch.setattr(database, "async_session_maker", sessions)
    providers = []

    async def create_provider(**kwargs):
        provider = provider_for(relay_port)
        providers.append(provider)
        return provider

    from unittest.mock import AsyncMock
    monkeypatch.setattr(chat_router.AIProviderFactory, "create_provider", AsyncMock(side_effect=create_provider))

    turn = str(uuid4())
    async with sessions() as db:
        db.add(ChatMessage(conversation_id=cid, turn_id=turn, role="assistant",
                           content="不对，精确率和召回率不是一回事。", status="completed"))
        await db.commit()
    try:
        async with sessions() as db:
            STATE["wrong_payload"] = [{
                "content": "把精确率当召回率", "answer": "精确率分母是检索结果数量",
                "explanation": "两种指标分母不同", "evidence": "我认为召回率和精确率一样"
            }]
            await _detect_and_create_wrong_questions(
                "我认为召回率和精确率一样", "这不对，需要纠正。", cid, db, owner, turn_id=turn)
            await db.commit()
        async with sessions() as db:
            draft = await db.scalar(select(ChatActionDraft).where(
                ChatActionDraft.conversation_id == cid))
            assert draft.status == "pending" and draft.tool_call_id.startswith("auto_wrong:")
            assert await db.scalar(select(func.count(WrongQuestion.id))) == 0
            notice = await db.scalar(select(UserNotification).where(
                UserNotification.kind == "wrong_question"))
            assert notice and notice.route == f"/conversations/{cid}"
            result = await decide_action_draft(db, owner, draft.id, "confirm")
            assert result["status"] == "confirmed"
            assert await db.scalar(select(func.count(WrongQuestion.id))) == 1
            assert await db.scalar(select(func.count(ReviewSchedule.id))) >= 1

        # No evidence in user input: invalid detection result cannot create drafts.
        turn_two = str(uuid4())
        async with sessions() as db:
            db.add(ChatMessage(conversation_id=cid, turn_id=turn_two, role="assistant",
                               content="不对", status="completed"))
            await db.commit()
            STATE["wrong_payload"] = [{
                "content": "AI invented a mistake", "answer": "correction",
                "explanation": "", "evidence": "这不是用户说过的内容"
            }]
            await _detect_and_create_wrong_questions(
                "我认为精确率和召回率都是指标", "不对", cid, db, owner, turn_id=turn_two)
            await db.commit()
            assert await db.scalar(select(func.count(ChatActionDraft.id))) == 1
            # Question-only turn must not produce draft even if the model responds with a correction.
            await _detect_and_create_wrong_questions(
                "精确率是什么？", "不对，精确率另有定义", cid, db, owner, turn_id=turn_two)
            assert await db.scalar(select(func.count(ChatActionDraft.id))) == 1
        # Another valid proposal can be explicitly dismissed without writing.
        turn_three = str(uuid4())
        async with sessions() as db:
            db.add(ChatMessage(conversation_id=cid, turn_id=turn_three, role="assistant",
                               content="不对", status="completed"))
            await db.commit()
            STATE["wrong_payload"] = [{
                "content": "混淆两个指标", "answer": "精确率分母为命中结果", "explanation": "",
                "evidence": "我认为召回率和精确率一样"
            }]
            await _detect_and_create_wrong_questions(
                "我认为召回率和精确率一样", "不对", cid, db, owner, turn_id=turn_three)
            await db.commit()
        async with sessions() as db:
            drafts = (await db.scalars(select(ChatActionDraft).where(
                ChatActionDraft.conversation_id == cid).order_by(ChatActionDraft.id))).all()
            assert len(drafts) == 2 and drafts[-1].status == "pending"
            await decide_action_draft(db, owner, drafts[-1].id, "dismiss")
            assert await db.scalar(select(func.count(WrongQuestion.id))) == 1
    finally:
        STATE["wrong_payload"] = []
        for provider in providers:
            await provider.client.close()
