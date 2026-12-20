"""Single-configuration, synthetic question-card acceptance (run from backend/).

    venv/bin/python scripts/evaluate_cross_model.py --report offline.json
    venv/bin/python scripts/evaluate_cross_model.py --live --protocol responses \
        --window 32000 --output-tokens 1024 --max-requests 8 --report run.json

Default/--preflight: no DNS, network or model credentials. Exercises the real
chapter turn and its replay; other cases only check fixtures and local intent.
Add --lesson-cases to include a long guided chapter, a short demonstration and
a direct question. Both require a synthetic fact beyond the old prefix cutoff.
Use --continuity instead to replay a synthetic Agent lesson with an analogy,
an off-topic answer, a correction and an explicit switch. --personalized uses
the same question with three different histories and a correction, plus mixed
pause and hint requests. Topic signals are smoke checks, not a teacher's
assessment. Only these synthetic modes permit
--show-replies, to read the answers locally without writing them to a report.
For --live set EVAL_BASE_URL (HTTPS API root), EVAL_API_KEY and EVAL_MODEL in
the environment. Repeat with a new report for each configuration. Use the same
limits for comparisons. Prices are optional USD per million input/output tokens;
missing provider usage is unknown, never inferred from text. No prompts, replies,
URLs, keys or teaching scores are exported. Reports check backend delivery, not
browser visibility, submission or mathematical correctness. Exit 1 on failure.
"""

from __future__ import annotations

import argparse
import asyncio
from contextlib import ExitStack
from datetime import datetime, timezone
from functools import partial
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

import httpx
from sqlalchemy import select

BACKEND = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 13, 12)
PROTOCOLS = ("chat_completions", "responses", "messages", "gemini_generate_content")
CASES = {
    "chapter_source": "请给我一道本章单选题",
    "generated_prime": "请出一道关于质数的单选题，给我可以直接点选并提交的题卡，先别告诉我答案。",
    "explicit_negation": "不要给我出关于质数的单选题，只讲概念。",
    "question_discussion": "怎么出一道好的单选题？",
}
CARD_CASES = {"chapter_source", "generated_prime"}
LESSON_CASES = {
    'guided_direct': '直接告诉我 3.2.4 中，青桥线从起点到终点要多少分钟？只给数字，不用追问。',
    'guided_demo': '我只有两分钟，用 3.2.4 的青桥线举个例子，演示一下怎样计算总耗时，别考我。',
}
STEM, OPTIONS = "下列哪个数是质数？", ["4", "5", "6"]

CONTINUITY_CASES = {
    'analogy': '这里跟计算机组成里的 CPU Cache 是一个思路吗？',
    'resume': '好，那接下来学啥？',
    'correction': '我指的是 Agent 方面的呀。',
    'switch': '第二章先放一放，今天改学数据库的旁路缓存，直接讲写入顺序。',
}
PERSONALIZED_CASES = {
    'intro': ('我刚开始学神经网络，还没学偏导。', '什么是反向传播？'),
    'derive': ('我会链式法则，但不明白隐藏层怎样接到输出端的梯度。', '什么是反向传播？'),
    'debug': ('我在排查训练中的梯度消失。两层的梯度范数分别为 0.12 和 0.00004。', '什么是反向传播？'),
    'correct': ('我已经能自己推导，现在只想核对定义。', '什么是反向传播？只用一句话，不要提问。'),
    'pause_and_ask': ('刚刚把 (x²−1)/(x−1) 约成了 x+1，原式 x≠1。', '先停一下，为什么不能把限制也约掉？'),
    'hint_only': ('我自己试着解 3x + 1 = 13。', '只给一点提示，不要直接告诉我答案。'),
}
LESSON_HISTORY = [
    ('user', '我在学《深入理解 AI Agent》第二章上下文工程，帮我安排一下这章剩下的内容。'),
    ('assistant', '先弄懂前缀缓存，再把稳定前缀、工具结果追加、状态栏和上下文压缩串起来。'),
    ('user', 'KV Cache 命中后，前面的信息是不是被忽略了？'),
    ('assistant', '不是。复用的是前缀的 K/V 计算结果，后面的 token 仍能使用这些信息。'),
    ('user', '这和 CPU 高速缓存类似吗？'),
    ('assistant', '两者都能复用。软件里也能把商品价格缓存在数据库前面。'),
    ('user', '那这个逻辑基本一致？'),
    ('assistant', '比如商品改价时，要考虑缓存里留着旧值怎么办。'),
    ('user', '好，那接下来学啥？'),
    ('assistant', '接下来学 Cache-Aside 旁路缓存。先更新数据库，再删除旧缓存。'),
]


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true", help="offline (default)")
    mode.add_argument("--live", action="store_true")
    parser.add_argument('--lesson-cases', action='store_true', help='also check grounded guided answers')
    parser.add_argument('--continuity', action='store_true', help='only run the synthetic multi-turn continuity cases')
    parser.add_argument('--personalized', action='store_true', help='only run the synthetic personalization contrasts')
    parser.add_argument('--show-replies', action='store_true', help='print synthetic answers locally')
    parser.add_argument("--report", type=Path, help="new JSON file (default: stdout)")
    parser.add_argument("--protocol", choices=(*PROTOCOLS, "gemini"), default="chat_completions")
    parser.add_argument("--window", type=int, help="omit to use the model profile")
    parser.add_argument("--output-tokens", "--max-output-tokens", type=int, default=1024)
    parser.add_argument("--max-requests", type=int, default=8, help="global HTTP attempt cap, including retries")
    parser.add_argument("--timeout-seconds", type=int, default=120, help="per chat POST, including streaming")
    parser.add_argument("--input-price-per-million", type=float)
    parser.add_argument("--output-price-per-million", type=float)
    args = parser.parse_args(argv)
    if sum((args.continuity, args.personalized, args.lesson_cases)) > 1:
        parser.error('select one test suite')
    if args.show_replies and (not (args.continuity or args.personalized) or not args.live or args.report):
        parser.error('--show-replies requires --continuity or --personalized, --live and no --report')
    if args.protocol == "gemini":
        args.protocol = "gemini_generate_content"
    if not 1 <= args.max_requests <= 24 or not 1 <= args.output_tokens <= 8192:
        parser.error("use 1–24 requests and 1–8192 output tokens")
    if not 1 <= args.timeout_seconds <= 300 or (args.window is not None and args.window < 1):
        parser.error("use a positive window and 1–300 seconds per turn")
    rates = (args.input_price_per_million, args.output_price_per_million)
    if rates != (None, None) and not all(x is not None and math.isfinite(x) and 0 <= x <= 1e6 for x in rates):
        parser.error("supply both prices in USD per million tokens (0–1000000), or neither")
    args.model = args.key = args.base_url = None
    if args.live:
        args.base_url, args.key, args.model = (
            os.getenv(name, "").strip() for name in ("EVAL_BASE_URL", "EVAL_API_KEY", "EVAL_MODEL")
        )
        try:
            url = urlsplit(args.base_url)
            valid = (url.scheme == "https" and url.hostname and url.port != 0 and url.username is None
                     and not url.query and not url.fragment and "\\" not in args.base_url)
        except ValueError:
            valid = False
        if not valid:
            parser.error('EVAL_BASE_URL requires an HTTPS API root without credentials, query or fragment')
        if not args.key:
            parser.error('missing EVAL_API_KEY')
        if not re.fullmatch(r"[\w./:@+~-]{1,240}", args.model):
            parser.error('EVAL_MODEL requires the API model identifier')
        if args.key in args.model or args.model.lower().startswith(('sk-', 'bearer ')):
            parser.error('EVAL_API_KEY and EVAL_MODEL overlap or are interchanged; check the two fields')
    return args


def configure(folder):
    # Standalone process only: discard inherited app settings, SDK credentials,
    # proxies and home-directory config before importing even the app singletons.
    if "app.config" in sys.modules or "app.database" in sys.modules:
        raise RuntimeError("fresh_process_required")
    os.environ.clear()
    os.environ.update(HOME=str(folder), XDG_CONFIG_HOME=str(folder), XDG_CACHE_HOME=str(folder),
                      RAG_ENABLED="false", OUTBOX_WORKER_ENABLED="false", AGENT_RUNTIME_SCHEDULER_ENABLED="false")
    sys.path.insert(0, str(BACKEND))
    from scripts.evaluate_growth12 import configure as configure_growth

    configure_growth(folder)


def elapsed(start):
    return round((time.monotonic() - start) * 1000, 1)


class Meter:
    """All four adapters use the pinned HTTP transport (including SDK retries).

    One case and one provider at a time. Reading usage repeatedly during a stream
    replaces the same cumulative snapshot, never adds it to the previous one.
    """

    def __init__(self, args):
        self.args = args
        self.calls = []
        self.case = None
        self.replay = False
        self.denied = []
        self.factories = 0
        self.profile = None

    def deny(self, reason):
        self.denied.append(reason)
        raise RuntimeError(reason)

    async def provider(self, *, scenario=None, **kwargs):
        from app.ai.factory import AIProviderFactory
        from app.utils.outbound_url import validate_ai_provider_url

        self.factories += 1
        args = self.args
        if not args.live or self.case == "chapter_source" or scenario != "chat_main":
            self.deny("unexpected_provider")
        provider = AIProviderFactory.create_provider_from_settings(
            "cross-model-eval", args.key, args.model, base_url=await validate_ai_provider_url(args.base_url),
            api_protocol=args.protocol, max_context_tokens=args.window, max_output_tokens=args.output_tokens,
            input_price_per_million=args.input_price_per_million, output_price_per_million=args.output_price_per_million,
        )
        self.profile = provider.model_profile
        provider.chat_stream_auto_web_search = None
        if args.protocol in ("chat_completions", "responses"):
            provider.client.max_retries = 0
        if args.protocol == "chat_completions":
            # OpenAI omits usage on streamed replies unless explicitly requested.
            create = provider.client.chat.completions.create

            async def metered_create(**body):
                if body.get("stream"):
                    body.setdefault("stream_options", {"include_usage": True})
                return await create(**body)

            provider.client.chat.completions.create = metered_create
        original = provider.record_last_usage

        def record(**values):
            original(**values)
            usage = provider.get_last_usage()
            if usage and self.calls and self.calls[-1]["case"] == self.case:
                self.calls[-1].update(
                    usage={k: usage[k] for k in ("input_tokens", "output_tokens", "total_tokens")},
                    estimated_cost_usd=usage["configured_cost_usd"],
                )

        provider.record_last_usage = record
        return provider

    def wrap_transport(self, factory):
        def create(*args, **kwargs):
            transport = factory(*args, **kwargs)
            send = transport.handle_async_request

            async def checked_send(request):
                if not self.args.live or self.case in (None, "chapter_source") or self.profile is None:
                    self.deny("unexpected_network")
                if self.replay:
                    self.deny("replay_requested_inference")
                if len(self.calls) >= self.args.max_requests:
                    self.deny("request_cap")
                base = httpx.URL(self.args.base_url)
                if request.method != "POST" or (request.url.scheme, request.url.host, request.url.port) != (
                    base.scheme, base.host, base.port
                ):
                    self.deny("unexpected_endpoint")
                expected_path = {
                    "chat_completions": "/chat/completions",
                    "responses": "/responses",
                    "messages": "/messages",
                }.get(self.args.protocol)
                if expected_path and not request.url.path.endswith(expected_path):
                    self.deny("unexpected_protocol_path")
                payload = json.loads(request.content)
                if self.args.protocol == "gemini_generate_content":
                    model = self.args.model.removeprefix("models/")
                    if not request.url.path.endswith((f"/models/{model}:streamGenerateContent", f"/models/{model}:generateContent")):
                        self.deny("unexpected_protocol_path")
                    output_limit = payload.get("generationConfig", {}).get("maxOutputTokens")
                else:
                    if payload.get("model") != self.args.model:
                        self.deny("unexpected_model")
                    output_limit = next((payload[k] for k in ("max_tokens", "max_completion_tokens", "max_output_tokens")
                                         if k in payload), None)
                if type(output_limit) is not int or not 0 < output_limit <= self.args.output_tokens:
                    self.deny("output_budget")
                call = dict(case=self.case, scenario="chat_main", protocol=self.args.protocol,
                            model=self.args.model, window=self.profile.context_window, output_limit=output_limit,
                            started_at=datetime.now(timezone.utc).isoformat(), status=None, usage=None,
                            estimated_cost_usd=None)
                self.calls.append(call)
                start = time.monotonic()
                try:
                    response = await send(request)
                    call["status"] = response.status_code
                    return response
                finally:
                    call["headers_ms"] = elapsed(start)

            transport.handle_async_request = checked_send
            return transport

        return create


async def seed(case):
    from app import models as m
    from app.database import async_session_maker

    async with async_session_maker.begin() as db:
        user = m.User(username="cross-" + case, email=case + "@eval.invalid", hashed_password="no-login",
                      locale="zh-CN", created_at=NOW, updated_at=NOW)
        db.add(user)
        await db.flush()
        uid = user.id
        conversation = m.ChatConversation(user_id=uid, title="数学练习", study_mode="free", created_at=NOW, updated_at=NOW)
        goal = m.Goal(user_id=uid, title="数论", status="active", created_at=NOW, updated_at=NOW)
        db.add_all([conversation, goal, m.CoachPreference(user_id=uid, time_zone="UTC", max_tool_rounds=2,
                    cross_conversation_enabled=False, persona_id="kind-mentor"),
                    m.AISearchSettings(user_id=uid, coach_web_search_enabled=False, fallback_enabled=False)])
        await db.flush()
        if case == "chapter_source" or case in LESSON_CASES:
            text = "质数只有两个正因数，2 是最小的质数。"
            title = '质数'
            if case in LESSON_CASES:
                conversation.study_mode = 'guided'
                conversation.title = goal.title = title = '校园导航'
                text = ('学习路线与路段。\n' * 2300 + '\n### 3.2.4 通行时间\n'
                        '青桥线只有两段，分别耗时 17 分钟和 26 分钟，中途没有等待。请按顺序相加。\n\n'
                        + '其他路线。\n' * 1200)
            book = m.Material(user_id=uid, title=goal.title + '.md', content=text, file_type="md", content_status="extracted",
                              created_at=NOW, updated_at=NOW)
            db.add(book)
            await db.flush()
            chapter = m.Chapter(material_id=book.id, title=title, content=text, source_start=0, source_end=len(text),
                                order_index=1, mastery_level=12, created_at=NOW)
            db.add(chapter)
            await db.flush()
            conversation.material_id, conversation.chapter_id = book.id, chapter.id
            goal.material_id = book.id
            if case == 'chapter_source':
                db.add(m.Question(user_id=uid, chapter_id=chapter.id, question_type="choice", content=STEM,
                                  options=OPTIONS, answer="B", explanation="hidden-fixture-solution", created_at=NOW))
        task_title = '通行时间' if case in LESSON_CASES else '整数性质'
        db.add(m.Task(goal_id=goal.id, chapter_id=conversation.chapter_id, title=task_title, status="in_progress",
                      planned_date=NOW.date(), created_at=NOW, updated_at=NOW))
        cid, chapter_id = conversation.id, conversation.chapter_id
    if case in LESSON_CASES:
        # First opening can split a long text into children. Establish the
        # full outline before comparing chapter IDs and mastery across turns.
        from app.services.material_service import MaterialService
        async with async_session_maker() as db:
            await MaterialService(db).ensure_chapter_content(book.id, chapter_id, user_id=uid)
    return uid, cid


async def progress():
    """Compare complete rows, including changes to existing tasks, on this disposable DB."""
    from app import models as m
    from app.database import async_session_maker

    async with async_session_maker() as db:
        snapshot = {}
        for model in (
            m.Goal, m.Task, m.GoalOutcomePolicy, m.QuizRecord, m.WrongQuestion, m.ReviewSchedule,
            m.OutputEvaluation, m.OutcomeRetest, m.UserConceptState, m.AnkiCard, m.ChapterQuizAttempt,
        ):
            table = model.__table__
            snapshot[table.name] = (await db.execute(select(table).order_by(*table.primary_key))).all()
        snapshot["mastery"] = (await db.execute(select(m.Chapter.id, m.Chapter.mastery_level).order_by(m.Chapter.id))).all()
        events = select(m.LearningEvent.id).where(m.LearningEvent.event_type.in_((
            "practice.answered", "classroom.question_set.submitted", "question_answered", "review_complete",
        )))
        snapshot["attempts"] = (await db.scalars(events.order_by(m.LearningEvent.id))).all()
        return snapshot


def valid_card(blocks, local):
    if len(blocks) != 1:
        return False
    block = blocks[0]
    questions = block.get("questions", [])
    if (block.get("kind") != "question_set" or not block.get("block_id") or block.get("version") != 2
            or block.get("action") != "submit_inline" or block.get("natural_interleave") or len(questions) != 1):
        return False
    q = questions[0]
    text, options = q.get("text", ""), q.get("options", [])
    if (q.get("format") != "single_choice" or not q.get("id") or not text.strip()
            or q.get("binding_kind") != ("summary_cited" if local else "free_ai")
            or {"answer", "correct_answer", "explanation", "binding"}.intersection(q)
            or not isinstance(options, list) or not 2 <= len(options) <= 6
            or not all(isinstance(o, str) and o.strip() for o in options)):
        return False
    if local:
        return text == STEM and options == OPTIONS
    visible = " ".join([text, *options])
    keys = {re.sub(r"^(?:\([a-f]\)|[a-f][.、:)])\s*", "", o.strip().casefold()) for o in options}
    return (len(keys) == len(options) and "" not in keys and bool(re.search(r"质数|素数|\bprimes?\b", visible, re.I))
            and not re.search(r"(?:答案|解析|正确选项)\s*[是为:：]|[✓✅]", visible))


async def send_and_read(client, headers, body, meter, result):
    from app.database import async_session_maker
    from app.models.chat_ui_block import ChatUIBlock

    start = time.monotonic()
    response = await asyncio.wait_for(
        client.post("/api/chat/send", headers=headers, json=body), meter.args.timeout_seconds
    )
    result.update(post_http=response.status_code, send_ms=elapsed(start))
    cid = body["conversation_id"]
    history = await client.get(f"/api/conversations/{cid}", headers=headers)
    result["get_http"] = history.status_code
    history.raise_for_status()
    detail = history.json()
    messages = detail["messages"]
    reply = next((m for m in messages if m["role"] == "assistant" and m["turn_id"] == body["turn_id"]), {})
    blocks = reply.get("ui_blocks", [])
    async with async_session_maker() as db:
        rows = (await db.execute(select(ChatUIBlock.source_message_id, ChatUIBlock.block_id).where(
            ChatUIBlock.conversation_id == cid))).all()
    frames = [line[5:].strip() for line in response.text.splitlines() if line.startswith("data:")]
    events = [json.loads(f) for f in frames if f != "[DONE]"]
    ids = [e.get("block_id") for e in events if e.get("type") == "ui_block_created"]
    actions = [e.get("status") for e in events if e.get("type") == "action_result" and e.get("tool") == "present_question_set"]
    types = {e.get("type") for e in events}
    content = "".join(e.get("content", "") for e in events)
    expected_ids = [b["block_id"] for b in blocks]
    offer = bool(reply.get("question_card_available") or "question_card_available" in types)
    card_requested = meter.case in CARD_CASES
    result.update(
        done=frames[-1:] == ["[DONE]"] and frames.count("[DONE]") == 1,
        stream_errors=sum(bool(e.get("error")) for e in events),
        completed="run_completed" in types and "run_failed" not in types and not any(e.get("error") for e in events),
        history_matches=(detail["total_messages"] == 2 and [m["role"] for m in messages] == ["user", "assistant"]
                         and messages[0]["content"] == body["message"] and all(m["turn_id"] == body["turn_id"] for m in messages)
                         and reply.get("status") == "completed" and reply.get("content") == content),
        visible_blocks=len(blocks), stored_blocks=len(rows), notified_blocks=len(ids), offer=offer,
        storage_matches=rows == [(reply.get("id"), bid) for bid in expected_ids],
        notification_matches=ids == expected_ids or (meter.replay and not ids),
        created=actions == ["created"], not_delivered="not_delivered" in actions,
        false_success=bool(("created" in actions or ids) and not blocks),
        duplicate=bool(len(rows) > 1 or len(blocks) > 1 or len(ids) > 1 or detail["total_messages"] > 2),
    )
    if card_requested:
        questions = [q for b in blocks for q in b.get("questions", [])]
        result.update(question_count=len(questions), option_counts=[len(q.get("options") or []) for q in questions],
                      single_choice=len(questions) == 1 and questions[0].get("format") == "single_choice",
                      valid_card=valid_card(blocks, meter.case == "chapter_source"))
        outcome_ok = result["created"] or (meter.replay and not actions)
        artifact = (result["valid_card"] and outcome_ok and not offer
                    and "hidden-fixture-solution" not in str((events, reply))
                    and not re.search(r"(?:答案|正确选项)\s*[是为:：]?\s*[A-F0-9]", content))
    else:
        result["false_trigger"] = bool(rows or blocks or ids or offer or actions)
        artifact = not result["false_trigger"] and bool(content.strip())
        if meter.case == 'explicit_negation':
            # A promise to explain without quizzing is not an explanation.
            result['definition_present'] = bool(re.search(r'(?:因[数子]|约数|整除|divis(?:or|ible)|factors?)', content, re.I))
            artifact = artifact and result['definition_present']
        if meter.case in LESSON_CASES:
            result['expected_total_present'] = bool(re.search(r'(?<!\d)43(?!\d)|四十三', content))
            if meter.case == 'guided_direct':
                result['answer_format_ok'] = content.strip() in ('43', '四十三')
            else:
                result['answer_format_ok'] = all(re.search(p, content) for p in (r'(?<!\d)17(?!\d)|十七', r'(?<!\d)26(?!\d)|二十六'))
            artifact = artifact and result['expected_total_present'] and result['answer_format_ok']
    result["contract_ok"] = bool(
        response.status_code == 200 and response.headers.get("content-type", "").startswith("text/event-stream")
        and result["done"] and result["completed"] and result["history_matches"] and result["storage_matches"]
        and result["notification_matches"] and artifact
    )
    # Keep raw content in memory only long enough to compare the original and replay.
    return [(m["id"], m["content"], m.get("ui_blocks")) for m in messages], rows


async def exercise(client, meter, result):
    from app.auth import create_access_token
    from app.services.question_action import question_intent

    if meter.args.personalized:
        return await exercise_personalized(client, meter, result)
    if meter.args.continuity:
        return await exercise_continuity(client, meter, result)
    case = meter.case
    uid, cid = await seed(case)
    message = LESSON_CASES[case] if case in LESSON_CASES else CASES[case]
    action, blocked, offer = question_intent(message)
    result["intent_ok"] = (bool(action and not action.error and action.count == 1 and action.format == "single_choice")
                           if case in CARD_CASES else action is None and not offer and (blocked or case in LESSON_CASES))
    result["question_bank_fixture"] = "one_owned_question" if case == "chapter_source" else "empty"
    result["chapter_text_fixture"] = case == "chapter_source" or case in LESSON_CASES
    if not meter.args.live and case != "chapter_source":
        result["status"] = "fixture_only" if result["intent_ok"] else "failed"
        return
    headers = {"Authorization": "Bearer " + create_access_token({"sub": str(uid)}), "X-Mnemox-Time-Zone": "UTC"}
    body = dict(conversation_id=cid, turn_id=str(uuid5(NAMESPACE_URL, "cross-eval/" + case)), message=message,
                history=[], chat_mode="normal", web_search_enabled=False)
    baseline = await progress()
    try:
        first = result["first"] = {}
        original = await send_and_read(client, headers, body, meter, first)
        latest = await progress()
        result['changed_tables'] = [k for k in baseline if baseline[k] != latest[k]]
        result["progress_unchanged"] = not result['changed_tables']
        calls = len(meter.calls)
        if not first["history_matches"]:
            return  # Never issue another potential generation after an unacknowledged failure.
        meter.replay = True
        replay = result["replay"] = {}
        restored = await send_and_read(client, headers, body, meter, replay)
        result["same_saved_turn"] = original == restored
        result["replay_requests"] = len(meter.calls) - calls
        if (result["intent_ok"] and first["contract_ok"] and replay["contract_ok"]
                and result["same_saved_turn"] and not result["replay_requests"]):
            result["status"] = "passed"
    finally:
        unchanged = baseline == await progress()
        result["progress_unchanged"] = unchanged and result.get("progress_unchanged", True)


async def exercise_personalized(client, meter, result):
    """Expose delivery and history facts only. Pedagogical quality needs human review."""
    from app.auth import create_access_token
    from app.database import async_session_maker
    from app.models.chat import ChatConversation, ChatMessage, ChatTurn
    from app.models.coach import CoachPreference
    from app.models.user import User

    case = meter.case
    background, question = PERSONALIZED_CASES[case]
    async with async_session_maker.begin() as db:
        user = User(username='personalized-' + case, email=case + '@eval.invalid', hashed_password='disabled', locale='zh-CN')
        db.add(user)
        await db.flush()
        uid = user.id
        conv = ChatConversation(user_id=uid, title='学习讨论', created_at=NOW, updated_at=NOW)
        db.add_all([conv, CoachPreference(user_id=uid, time_zone='UTC', max_tool_rounds=2)])
        await db.flush()
        cid = conv.id
        db.add_all([ChatMessage(conversation_id=cid, role='user', content=background),
                    ChatMessage(conversation_id=cid, role='assistant', content='好的，接着你刚才的思路。')])
    if not meter.args.live:
        result['status'] = 'fixture_only'
        return
    turn_id = str(uuid5(NAMESPACE_URL, 'personalized/' + case))
    headers = {'Authorization': 'Bearer ' + create_access_token({'sub': str(uid)})}
    before = await progress()
    response = await asyncio.wait_for(client.post('/api/chat/send', headers=headers, json={
        'conversation_id': cid, 'turn_id': turn_id, 'message': question, 'chat_mode': 'coach',
        'web_search_enabled': False,
    }), meter.args.timeout_seconds)
    response.raise_for_status()
    frames = [line[5:].strip() for line in response.text.splitlines() if line.startswith('data:')]
    events = [json.loads(frame) for frame in frames if frame != '[DONE]']
    answer = ''.join(e.get('content', '') for e in events).strip()
    async with async_session_maker() as db:
        turn = await db.get(ChatTurn, turn_id)
        diag = json.loads(turn.context_diagnostics)
        saved = await db.scalar(select(ChatMessage.content).where(ChatMessage.conversation_id == cid,
            ChatMessage.turn_id == turn_id, ChatMessage.role == 'assistant', ChatMessage.status == 'completed'))
    result.update(progress_unchanged=before == await progress(),
                  retained_turns=diag.get('history_window', {}).get('retained_turns', 0),
                  degraded=diag.get('prompt_assembly', {}).get('degraded_to_safe_fallback', False),
                  inference_ok=bool(answer and frames[-1:] == ['[DONE]'] and (saved or '').strip() == answer
                                    and not any(e.get('error') or e.get('type') == 'draft_created' for e in events)))
    if meter.args.show_replies:
        result['reply'] = answer.replace(meter.args.key, '[redacted]')
    if (result['inference_ok'] and not result['degraded'] and result['retained_turns'] == 1
            and any(c['case'] == case and 200 <= (c['status'] or 0) < 300 for c in meter.calls)):
        result['status'] = 'delivered_for_review'


async def exercise_continuity(client, meter, result):
    """Run the real streaming endpoint on four independent forks of a synthetic lesson."""
    from app.auth import create_access_token
    from app.database import async_session_maker
    from app.models.chat import ChatConversation, ChatMessage, ChatTurn
    from app.models.coach import CoachPreference
    from app.models.coach_session_state import CoachSessionState
    from app.models.user import User
    from app.services.coach_session_state import read_session_state

    case = meter.case
    count = {'analogy': 4, 'resume': 8, 'correction': 10, 'switch': 8}[case]
    async with async_session_maker.begin() as db:
        user = User(username='continuity-' + case, email=case + '@eval.invalid', hashed_password='disabled', locale='zh-CN')
        db.add(user)
        await db.flush()
        uid = user.id
        conv = ChatConversation(user_id=uid, title='第二章学习进度', created_at=NOW, updated_at=NOW)
        db.add_all([conv, CoachPreference(user_id=uid, time_zone='UTC', max_tool_rounds=2)])
        await db.flush()
        cid = conv.id
        history = [ChatMessage(conversation_id=cid, role=role, content=content, created_at=NOW)
                   for role, content in LESSON_HISTORY[:count]]
        db.add_all(history)
        await db.flush()
        # One unbound legacy window has no card. The others start with a
        # valid, quoted focus to test whether a detour changes that scope.
        if case != 'correction':
            db.add(CoachSessionState(user_id=uid, conversation_id=cid, revision=1, observations={}, focus={
                'scope': 'AI Agent 第二章上下文工程', 'point': 'KV Cache', 'revision': 1,
                'message_id': history[0].id, 'turn_id': 'fixture',
                'evidence': [{'ref': f'message:{history[0].id}', 'quote': '第二章上下文工程'}],
            }))
    result['history_turns'] = count // 2
    if not meter.args.live:
        result['status'] = 'fixture_only'
        return

    headers = {'Authorization': 'Bearer ' + create_access_token({'sub': str(uid)})}
    turn_id = str(uuid5(NAMESPACE_URL, 'continuity/' + case))
    before = await progress()
    response = await asyncio.wait_for(client.post('/api/chat/send', headers=headers, json={
        'conversation_id': cid, 'message': CONTINUITY_CASES[case], 'turn_id': turn_id,
        'chat_mode': 'coach', 'web_search_enabled': False,
    }), meter.args.timeout_seconds)
    response.raise_for_status()
    frames = [line[5:].strip() for line in response.text.splitlines() if line.startswith('data:')]
    events = [json.loads(frame) for frame in frames if frame != '[DONE]']
    answer = ''.join(e.get('content', '') for e in events).strip()
    async with async_session_maker() as db:
        turn = await db.get(ChatTurn, turn_id)
        diag = json.loads(turn.context_diagnostics)
        state = await read_session_state(db, uid, cid)
    focus = state.get('focus') or {}
    agent = bool(re.search(r'KV\s*Cache|K/V|前缀|上下文|Harness|状态栏|工具结果|注意力', answer, re.IGNORECASE))
    database = bool(re.search(r'数据库|缓存失效|删(?:除)?缓存|更新.*缓存|Cache[- ]?Aside', answer, re.IGNORECASE))
    signals = {'agent': agent, 'database': database, 'cpu': 'cpu' in answer.lower(),
               'chapter_two': bool(re.search(r'第\s*[2二]\s*章', answer))}
    result.update(progress_unchanged=before == await progress(), signals=signals,
                  state_revision=state['revision'], state_scope_present=bool(focus.get('scope')),
                  switched=bool(focus.get('away_from_bound_scope')),
                  retained_turns=diag['history_window']['retained_turns'],
                  degraded=diag['prompt_assembly']['degraded_to_safe_fallback'],
                  inference_ok=bool(answer and frames[-1:] == ['[DONE]'] and not any(e.get('error') for e in events)))
    if meter.args.show_replies:
        result['reply'] = answer.replace(meter.args.key, '[redacted]')
    expected = database if case == 'switch' else agent and (case != 'analogy' or signals['cpu'])
    if (expected and result['inference_ok'] and not result['degraded'] and result['retained_turns'] == count // 2
            and result['switched'] == (case == 'switch')):
        result['status'] = 'passed'


def totals(calls):
    usage = [c["usage"] for c in calls if c["usage"]]
    costs = [c["estimated_cost_usd"] for c in calls if c["estimated_cost_usd"] is not None]
    return dict(requests=len(calls), requests_with_usage=len(usage),
                reported_tokens={key: sum(u[key] for u in usage) for key in ("input_tokens", "output_tokens", "total_tokens")}
                if usage else None,
                estimated_cost_usd=round(sum(costs), 8) if costs and len(costs) == len(calls) else None,
                known_cost_subtotal_usd=round(sum(costs), 8) if costs else None)


def summarize(cases, calls):
    executed = [r for r in cases.values() if "first" in r]
    cards = [r for name, r in cases.items() if name in CARD_CASES and "first" in r]
    negatives = [r for r in executed if "false_trigger" in r["first"] and
                 (r["first"]["false_trigger"] or (r["first"]["completed"] and r.get("inference_ok")))]
    delivered = sum(bool(r["first"].get("contract_ok") and r.get("inference_ok")) for r in cards)
    return dict(**totals(calls), failed=sum(r["status"] == "failed" for r in cases.values()),
                card_requests=len(cards), delivered=delivered, delivery_rate=delivered / len(cards) if cards else None,
                negative_cases_observed=len(negatives), false_triggers=sum(r["first"]["false_trigger"] for r in negatives),
                false_successes=sum(bool(r["first"].get("false_success")) for r in executed),
                progress_changes=sum(r.get("progress_unchanged") is False for r in executed),
                duplicates=sum(any(r.get(k, {}).get("duplicate") for k in ("first", "replay")) for r in executed))


async def run(args, folder, report):
    from app.ai.factory import AIProviderFactory
    from app.config import settings
    from app.database import Base, async_session_maker, engine
    from app.main import app
    from app.services import agent_execution_stream, coach_time_service, tool_registry
    from app.services.coach_persona_service import ensure_preset_personas
    from app.utils import outbound_transport
    from app.routers import chat

    if (settings.ENVIRONMENT != "test" or engine.url.drivername != "sqlite+aiosqlite"
            or Path(engine.url.database).resolve() != folder / "qa.db" or Path.cwd() != folder):
        raise RuntimeError("disposable_sqlite_required")
    meter = Meter(args)
    cases = report["cases"] = {}
    report["requests"] = meter.calls

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_session_maker.begin() as db:
            await ensure_preset_personas(db)
        with ExitStack() as stack:
            stack.enter_context(patch.object(AIProviderFactory, "create_provider", staticmethod(meter.provider)))
            stack.enter_context(patch.object(outbound_transport, "_pinned_transport",
                                             meter.wrap_transport(outbound_transport._pinned_transport)))
            # Keep the product's intent veto and native tools. Even a model that
            # requests URL/search/vision tools cannot dispatch them in this run.
            internal = {name: spec for name, spec in tool_registry.COACH_READ_TOOLS.items()
                        if name not in {"web_search", "fetch_url", "inspect_material_image"}}
            stack.enter_context(patch.object(tool_registry, "COACH_READ_TOOLS", internal))
            stack.enter_context(patch("app.services.chat_turn_persistence.chat_turn_enrichment_runner.submit",
                                      new=lambda *a, **kw: None))
            # Only the learning/decision clock is fixed; JWT expiry and latency use real time.
            for service in ("context_policy", "learning_session_context", "chat_progress", "chat_question_sets"):
                stack.enter_context(patch(f"app.services.{service}.utc_now_db", new=lambda: NOW))
            stack.enter_context(patch.object(coach_time_service, "current_time_line",
                                             partial(coach_time_service.current_time_line, now=NOW.replace(tzinfo=timezone.utc))))
            stack.enter_context(patch.object(chat, "utc_now_db", new=lambda: NOW))
            stack.enter_context(patch.object(agent_execution_stream, "utc_now_iso", new=lambda: NOW.isoformat() + "Z"))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://eval.invalid",
                                         trust_env=False) as client:
                suite = (PERSONALIZED_CASES if args.personalized else CONTINUITY_CASES if args.continuity
                         else CASES | LESSON_CASES if args.lesson_cases else CASES)
                for case in suite:
                    meter.case, meter.replay = case, False
                    start, offset, factories, denied = time.monotonic(), len(meter.calls), meter.factories, len(meter.denied)
                    result = cases[case] = dict(status="failed", expects_card=case in CARD_CASES,
                                                started_at=datetime.now(timezone.utc).isoformat())
                    try:
                        await exercise(client, meter, result)
                    except Exception as exc:
                        result["error_type"] = type(exc).__name__
                    calls = meter.calls[offset:]
                    result.update(**totals(calls), elapsed_ms=elapsed(start), provider_creations=meter.factories - factories,
                                  blocked_attempts=meter.denied[denied:])
                    if "first" in result:
                        result["inference_ok"] = (not result["provider_creations"] and not calls if case == "chapter_source"
                                                  else bool(calls) and 200 <= (calls[-1]["status"] or 0) < 300)
                    if (result["blocked_attempts"] or result.get("error_type") or result.get("inference_ok") is False
                            or result.get("progress_unchanged") is False):
                        result["status"] = "failed"
    finally:
        await engine.dispose()
    if meter.profile:
        report.update(window=meter.profile.context_window, window_source=meter.profile.sources["context_window"])
    report["summary"] = summarize(cases, meter.calls)


def main(argv=None):
    args = arguments(argv)
    report = dict(schema_version=1, mode="live" if args.live else "preflight", model=args.model,
                  protocol=args.protocol if args.live else None, window=args.window, output_tokens=args.output_tokens,
                  request_cap=args.max_requests if args.live else 0, timeout_seconds=args.timeout_seconds,
                  input_price_per_million=args.input_price_per_million, output_price_per_million=args.output_price_per_million,
                  learner="synthetic", decision_clock=NOW.isoformat() + "Z", teaching_quality="not_assessed",
                  started_at=datetime.now(timezone.utc).isoformat())
    start = time.monotonic()
    os.umask(0o077)
    with ExitStack() as stack:
        output = sys.stdout if not args.report else stack.enter_context(args.report.open("x", encoding="utf-8"))
        if not args.live:
            for target in ("socket.getaddrinfo", "socket.socket.connect", "socket.socket.connect_ex"):
                stack.enter_context(patch(target, side_effect=RuntimeError("network_disabled")))
        try:
            with tempfile.TemporaryDirectory(prefix="cross-model-") as tmp:
                folder = Path(tmp).resolve()
                configure(folder)
                asyncio.run(run(args, folder, report))
        except Exception as exc:
            report["error_type"] = type(exc).__name__
            report.setdefault("summary", summarize(report.get("cases", {}), report.get("requests", [])))
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        report["elapsed_ms"] = elapsed(start)
        json.dump(report, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write("\n")
    return int("error_type" in report or report["summary"]["failed"] > 0)


if __name__ == "__main__":
    sys.exit(main())
