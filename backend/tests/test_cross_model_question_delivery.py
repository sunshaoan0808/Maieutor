"""Offline product-contract replays for interactive questions, from POST to history."""
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import test_chat_stream_persistence as persistence
from test_coach_tool_loop_s2 import fake_provider

from app.ai.codecs import ChatCompletionsCodec
from app.config import settings
from app.models.chat import ChatConversation, ChatProject, ChatProjectMaterial, ChatTurn
from app.models.learning_event import LearningEvent
from app.models.material import Material, Chapter, MaterialOcrPage
from app.models.note import Note, NoteLink
from app.models.question import Question
from app.models.chat_ui_block import ChatUIBlock
from app.models.progress import OutputEvaluation
from app.models.question import QuizRecord, ReviewSchedule
from app.routers import chat, conversations, coach
from app.services import chat_prompt_assembly
from app.services.background_runner import chat_turn_enrichment_runner
from app.services.chat_delivery import ChatAction, action_response
from app.services.question_action import question_intent

pytestmark = pytest.mark.asyncio

REQUEST = "请出一道关于质数的单选题，给我可以直接点选并提交的题卡，先别告诉我答案。"
PRACTICE = "考考我刚才学的"
TURN_ID = "00000000-0000-4000-8000-000000000123"
STEM = "下列哪个数是质数？"
OPTIONS = ["4", "5", "6"]
QUESTION = {"text": STEM, "format": "single_choice", "options": OPTIONS}
REPHRASED = dict(QUESTION, text="以下哪个数是质数？")
WITHOUT_FORMAT = {"text": STEM, "options": OPTIONS}
TEXT_QUESTION = f"{STEM}\nA. 4\nB. 5\nC. 6"
FALSE_CLAIM = "题卡已生成，请直接点选并提交。"


def candidate(question):
    return json.dumps({"questions": [question]}, ensure_ascii=False)


@dataclass
class ModelReplay:
    # None: text-only model. Empty tuple: accepts tools but answers in prose.
    native: tuple[dict, ...] | None = None
    text: str = f"{STEM} A. 4  B. 5  C. 6"
    structured_text: str | Exception = candidate(QUESTION)
    calls: int = 0

    def provider(self):
        provider = fake_provider(ChatCompletionsCodec())
        provider.base_url = "https://question-replay.invalid/v1"
        provider.api_protocol = provider.codec.protocol
        provider.supports_tool_calling = lambda: self.native is not None
        provider.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self.create)))
        provider.chat_stream = self.chat_stream
        provider.chat = self.chat
        return provider

    async def chat(self, *args, **kwargs):
        self.calls += 1
        if isinstance(self.structured_text, Exception):
            raise self.structured_text
        return self.structured_text

    async def chat_stream(self, *args, **kwargs):
        self.calls += 1
        for line in self.text.splitlines(keepends=True):
            yield line

    async def create(self, **body):
        """Replay Chat Completions deltas through the real codec and tool loop."""
        self.calls += 1
        declared = {tool["function"]["name"] for tool in body.get("tools") or []}
        has_result = any(m["role"] == "tool" for m in body["messages"])
        if self.native and not has_result and "present_question_set" in declared:
            delta = {"tool_calls": [
                {"index": i, "id": f"card_{i}", "type": "function",
                 "function": {"name": "present_question_set", "arguments": candidate(question)}}
                for i, question in enumerate(self.native)
            ]}
            finish = "tool_calls"
        else:
            delta = {"content": self.text}
            finish = "stop"

        async def frames():
            yield {"choices": [{"delta": delta, "finish_reason": None}]}
            yield {"choices": [{"delta": {}, "finish_reason": finish}]}

        return frames()


@dataclass
class ChatReplay:
    client: AsyncClient
    sessions: async_sessionmaker
    conversation_id: int
    model: ModelReplay

    async def read(self, message):
        response = await self.client.get(f"/api/conversations/{self.conversation_id}")
        assert response.status_code == 200, response.text
        messages = response.json()["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant"]
        user, reply = messages
        assert user["content"] == message
        assert user["turn_id"] == reply["turn_id"] == TURN_ID

        # A malformed or orphaned second card could be invisible in history.
        async with self.sessions() as db:
            rows = (await db.scalars(select(ChatUIBlock))).all()
            assert [(r.conversation_id, r.source_message_id, r.block_id) for r in rows] == [
                (self.conversation_id, reply["id"], b["block_id"]) for b in reply.get("ui_blocks", [])
            ]
            # No replay in this file includes an answer or authorizes grading.
            for record in (QuizRecord, OutputEvaluation, ReviewSchedule):
                assert await db.scalar(select(record.id).limit(1)) is None, record.__name__
        return reply

    async def send(self, message=REQUEST, *, skill_id=None, allow_failure=False, **fields):
        payload = {"message": message, "conversation_id": self.conversation_id, "history": [],
                   "chat_mode": "normal", "web_search_enabled": False, "turn_id": TURN_ID, **fields}
        if skill_id:
            payload["skill_id"] = skill_id
        response = await self.client.post("/api/chat/send", json=payload)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = [line[5:].strip() for line in response.text.splitlines() if line.startswith("data:")]
        events = [json.loads(frame) for frame in frames if frame != "[DONE]"]
        errors = [event["error"] for event in events if event.get("error")]
        assert frames and (frames[-1] == "[DONE]" or (allow_failure and errors)), events
        reply = await self.read(message)
        assert reply["content"] == "".join(event.get("content", "") for event in events)
        if not allow_failure:
            assert not errors, errors
            assert reply["status"] == "completed"
        return events, reply


@pytest_asyncio.fixture
async def replay(monkeypatch):
    fixture = persistence.ChatStreamPersistenceTests()
    await fixture.asyncSetUp()
    try:
        user_id, conversation_id = await fixture._create_conversation()
        async with fixture.sessionmaker() as db:
            # Avoid an unrelated automatic title generation on the first message.
            (await db.get(ChatConversation, conversation_id)).title = "数学练习"
            await db.commit()

        app = FastAPI()
        app.include_router(chat.router, prefix="/api/chat")
        app.include_router(conversations.router, prefix="/api/conversations")
        app.include_router(coach.router, prefix="/api/coach")

        async def owner():
            return SimpleNamespace(id=user_id, is_active=True)

        app.dependency_overrides[chat.get_current_user] = owner
        model = ModelReplay()
        now = datetime(2026, 12, 13, 12)
        monkeypatch.setattr("app.database.async_session_maker", fixture.sessionmaker)
        monkeypatch.setattr(settings, "CHAT_QUESTION_SETS_ENABLED", True)
        monkeypatch.setattr(settings, "RAG_ENABLED", False)
        monkeypatch.setattr(settings, "MEMORY_SEMANTIC_ENABLED", False)
        monkeypatch.setattr(chat_prompt_assembly, "request_for_user", partial(chat.request_for_user, now=now))
        monkeypatch.setattr("app.services.learning_session_context.utc_now_db", lambda: now)
        monkeypatch.setattr(chat, "_coach_current_time_line", AsyncMock(return_value=f"当前时间：{now} UTC"))
        monkeypatch.setattr(chat, "detect_progress_feedback", AsyncMock(return_value=None))
        monkeypatch.setattr(chat, "_enrich_streamed_chat_turn", AsyncMock())
        monkeypatch.setattr(chat.AIProviderFactory, "create_provider", AsyncMock(return_value=model.provider()))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", trust_env=False) as client:
            yield ChatReplay(client, fixture.sessionmaker, conversation_id, model)
    finally:
        await chat_turn_enrichment_runner.drain(timeout=5)
        await fixture.asyncTearDown()


def single_card(reply, *, stems=(STEM,)):
    (card,) = reply["ui_blocks"]
    assert card["block_id"] and card["version"] > 0 and card["kind"] == "question_set"
    assert card["action"] == "submit_inline"
    (question,) = card["questions"]
    assert question["id"] > 0 and question["binding_kind"] == "free_ai"
    assert question["format"] == "single_choice"
    assert question["text"] in stems and question["options"] == OPTIONS
    assert not {"answer", "correct_answer", "explanation"}.intersection(question)
    assert not re.search(r"(?:答案|正确选项)\s*[是为：:]?\s*[B5]", reply["content"])
    return card


async def run_action(
    replay: ChatReplay,
    action: ChatAction,
    message: str = REQUEST,
    *,
    skill=None,
    material_ids: list[int] | None = None,
    chapter_id: int | None = None,
    task_id: int | None = None,
    teaching_move: str | None = None,
    allow_questions: int | None = None,
    allow_failure: bool = False,
    read_history: bool = True,
    **body_fields,
):
    """Invoke server-side action_response directly for unit contract verification."""
    async with replay.sessions() as db:
        conv = await db.get(ChatConversation, replay.conversation_id)
        uid = conv.user_id
        resolved_mids = list(material_ids) if material_ids is not None else ([conv.material_id] if conv.material_id else [])
        resolved_cid = chapter_id if chapter_id is not None else (conv.chapter_id if material_ids is None else None)
    body = chat.ChatRequest(**{
        "message": message,
        "conversation_id": replay.conversation_id,
        "history": [],
        "chat_mode": "normal",
        "web_search_enabled": False,
        "turn_id": TURN_ID,
        "material_ids": material_ids,
        **body_fields,
    })
    response = await action_response(
        uid=uid,
        body=body,
        action=action,
        skill=skill,
        material_ids=resolved_mids,
        task_id=task_id,
        chapter_id=resolved_cid,
        materials=[],
        teaching_move=teaching_move,
        allow_questions=allow_questions,
    )
    chunks = [chunk async for chunk in response.body_iterator]
    raw_text = "".join(c.decode("utf-8") if isinstance(c, bytes) else c for c in chunks)
    frames = [line[5:].strip() for line in raw_text.splitlines() if line.startswith("data:")]
    events = [json.loads(frame) for frame in frames if frame != "[DONE]"]
    errors = [event["error"] for event in events if event.get("error")]
    assert frames and (frames[-1] == "[DONE]" or (allow_failure and errors)), events
    if not read_history:
        return events, None
    reply = await replay.read(message)
    assert reply["content"] == "".join(event.get("content", "") for event in events)
    if not allow_failure:
        assert not errors, errors
        assert reply["status"] == "completed"
    return events, reply


def question_action_for(message: str, skill=None) -> ChatAction:
    q, _, _ = question_intent(message, skill)
    assert q is not None and not q.error
    return ChatAction("present_question_set", question=q)


@pytest.mark.parametrize("native,skill_id,message", [
    pytest.param((QUESTION,), None, REQUEST, id="native-tool"),
    pytest.param((QUESTION,), "quiz", REQUEST, id="built-in-quiz-native-tool"),
    pytest.param((QUESTION,), "quiz", "一道关于质数的单选题", id="built-in-quiz-skill-supplies-action"),
    pytest.param((QUESTION, REPHRASED), None, REQUEST, id="two-native-call-ids"),
])
async def test_one_submittable_card_across_models_and_turn_replay(replay, native, skill_id, message):
    replay.model.native = native
    if native:
        replay.model.structured_text = candidate(native[0])
        replay.model.text = "请在题卡上作答。"
    stems = tuple(q["text"] for q in native or (QUESTION,))
    events, reply = await replay.send(message, skill_id=skill_id)
    card = single_card(reply, stems=stems)
    assert [e["block_id"] for e in events if e.get("type") == "ui_block_created"] == [card["block_id"]]
    assert not any(e.get("type") == "question_card_available" for e in events)

    # Simulate losing the response: retry the original request, including turn_id.
    calls = replay.model.calls
    assert calls > 0
    retry_events, restored = await replay.send(message, skill_id=skill_id)
    assert replay.model.calls == calls
    assert (restored["id"], restored["content"]) == (reply["id"], reply["content"])
    assert single_card(restored, stems=stems) == card
    replay_ids = [e["block_id"] for e in retry_events if e.get("type") == "ui_block_created"]
    assert replay_ids in ([], [card["block_id"]])


@pytest.mark.parametrize("native,skill_id,message", [
    pytest.param((), None, REQUEST, id="tool-capable-prose-only"),
    pytest.param(None, None, REQUEST, id="no-tools"),
    pytest.param((), "quiz", REQUEST, id="built-in-quiz-prose-only"),
    pytest.param(None, "quiz", REQUEST, id="built-in-quiz-no-tools"),
])
async def test_prose_only_and_no_tool_models_reach_coach_without_regex_hijack(replay, native, skill_id, message):
    replay.model.native = native
    events, reply = await replay.send(message, skill_id=skill_id)
    assert replay.model.calls == 1
    assert reply["content"] == replay.model.text
    assert not reply.get("ui_blocks")
    assert not any(e.get("type") in {"ui_block_created", "action_result"} for e in events)
    _, restored = await replay.send(message, skill_id=skill_id)
    assert replay.model.calls == 1 and restored["content"] == reply["content"]


async def test_action_response_infers_explicitly_requested_format_and_replays(replay):
    replay.model.native = (WITHOUT_FORMAT,)
    replay.model.structured_text = candidate(WITHOUT_FORMAT)
    action = question_action_for(REQUEST)
    events, reply = await run_action(replay, action, REQUEST)
    card = single_card(reply, stems=(STEM,))
    assert [e["block_id"] for e in events if e.get("type") == "ui_block_created"] == [card["block_id"]]
    calls = replay.model.calls
    assert calls > 0
    _, restored = await run_action(replay, action, REQUEST)
    assert replay.model.calls == calls and single_card(restored, stems=(STEM,)) == card


@pytest.mark.parametrize("native,output", [
    pytest.param(None, FALSE_CLAIM, id="prose-claim-without-a-card"),
    pytest.param((), "{}", id="empty-object"),
    pytest.param(None, '{"questions":[]}', id="no-candidates"),
    pytest.param(None, '{"questions":[', id="truncated-json"),
    pytest.param(None, TimeoutError(), id="no-question-source-and-provider-timeout"),
    *[pytest.param((bad,), candidate(bad), id=name) for name, bad in (
        ("one-option", dict(QUESTION, options=["4"])),
        ("blank-option", dict(QUESTION, options=["4", "", "6"])),
        ("duplicate-options", dict(QUESTION, options=["4", "4"])),
        ("wrong-format", {"text": STEM, "format": "free_text"}),
        ("answer-leak", dict(QUESTION, text=STEM + "答案：B")),
        ("unrelated-topic", dict(QUESTION, text="下列哪个数是奇数？")),
    )],
])
async def test_no_valid_source_does_not_claim_delivery_or_change_the_format(replay, native, output):
    replay.model.native = native
    replay.model.text = FALSE_CLAIM
    replay.model.structured_text = output
    events, reply = await run_action(replay, question_action_for(REQUEST), REQUEST, allow_failure=True)
    assert replay.model.calls > 0
    assert not reply.get("ui_blocks")
    assert any(e.get('type') == 'action_result' and e['status'] == 'not_delivered' for e in events)
    assert any(e.get('type') == 'run_failed' for e in events)
    assert not any(e.get('type') == 'run_completed' for e in events)
    assert not any(e.get("type") in {"ui_block_created", "question_card_available"}
                   or e.get("status") == "presented" for e in events)
    visible = reply["content"].strip() + "".join(e.get("error", "") for e in events)
    assert visible and visible != output
    assert FALSE_CLAIM not in visible
    assert not re.search(
        r"题卡(?:已(?:经)?(?:生成|创建|展示|准备好)|生成成功)|已(?:为你)?生成[^。\n]{0,10}题卡|"
        r"请(?:直接)?在题卡上作答|请(?:直接)?点选并提交", visible,
    )


@pytest.mark.parametrize("bad", [
    pytest.param(dict(QUESTION, options=["4"]), id="one-option"),
    pytest.param(dict(QUESTION, options=["4", "", "6"]), id="blank-option"),
    pytest.param(dict(QUESTION, options=["4", "4"]), id="duplicate-options"),
    pytest.param(dict(QUESTION, text=STEM + "答案：B"), id="answer-leak"),
])
async def test_native_tool_rejects_malformed_or_leaked_question_cards(replay, bad):
    replay.model.native = (bad,)
    replay.model.text = "未能生成有效题卡，请直接回复你的想法。"
    events, reply = await replay.send(REQUEST)
    assert replay.model.calls == 2
    assert not reply.get("ui_blocks")
    assert not any(e.get("type") == "ui_block_created" for e in events)


@pytest.mark.parametrize("message,text", [
    pytest.param("请解释一下质数和合数的区别。", "质数只有两个正因数，合数有两个以上。", id="discussion"),
    pytest.param("质数有什么特点？", TEXT_QUESTION, id="unsolicited-choice-question"),
    pytest.param("怎么出一道好的单选题？", TEXT_QUESTION, id="discussing-question-design"),
    pytest.param("翻译‘帮我出一道单选题’", TEXT_QUESTION, id="translation"),
    pytest.param("不要给我出关于质数的单选题，只讲概念。", TEXT_QUESTION, id="negation"),
    pytest.param(f"> {REQUEST}\n\n分析这句话。", TEXT_QUESTION, id="quoted-request"),
    pytest.param(PRACTICE, "比较 A. 自学、B. 跟课、C. 做项目", id="list-not-a-question"),
    pytest.param(PRACTICE, TEXT_QUESTION + "\n答案：B", id="answer-already-revealed"),
])
async def test_no_automatic_card_or_conversion_offer_for_ineligible_text(replay, message, text):
    replay.model.text = text
    events, reply = await replay.send(message)
    assert replay.model.calls == 1  # Ordinary chat needs no additional classification or generation.
    assert reply["content"] == text
    assert not reply.get("ui_blocks")
    assert not any(e.get("type") in {"ui_block_created", "question_card_available"} for e in events)


async def test_streamed_practice_question_converts_once_on_request(replay):
    replay.model.text = TEXT_QUESTION
    events, original = await replay.send(PRACTICE)
    # Normal chat no longer auto-triggers regex card conversion offers.
    assert not original.get('question_card_available')
    assert original["content"] == TEXT_QUESTION
    assert not original.get("ui_blocks")
    assert not any(e.get("type") in {"ui_block_created", "question_card_available"} for e in events)

    endpoint = f"/api/chat/messages/{original['id']}/question-card"
    # Without a recorded offer hash, conversion must be rejected with 409.
    rejected = await replay.client.post(endpoint)
    assert rejected.status_code == 409

    # Once a matching offer hash is recorded on the turn, conversion succeeds idempotently.
    async with replay.sessions.begin() as db:
        turn = await db.get(ChatTurn, TURN_ID)
        diag = json.loads(turn.context_diagnostics or "{}")
        diag["question_card_offer"] = hashlib.sha256(TEXT_QUESTION.encode()).hexdigest()
        turn.context_diagnostics = json.dumps(diag, ensure_ascii=False)
    offered = await replay.read(PRACTICE)
    assert offered['question_card_available']

    calls = replay.model.calls
    cards = []
    for _ in range(2):
        response = await replay.client.post(endpoint)
        assert response.is_success, response.text
        restored = await replay.read(PRACTICE)
        assert not restored.get('question_card_available')
        assert (restored["id"], restored["content"]) == (original["id"], TEXT_QUESTION)
        cards.append(single_card(restored))
    assert cards[0] == cards[1]
    assert replay.model.calls == calls


async def bind_chapter(replay):
    text = '## 质数的性质\n质数只有两个正因数。数字二是最小的质数。'
    async with replay.sessions.begin() as db:
        conversation = await db.get(ChatConversation, replay.conversation_id)
        uid = conversation.user_id
        db.add(Material(id=17, user_id=uid, title='数论.md', content=text, content_status='extracted'))
        db.add(Chapter(id=18, material_id=17, title='质数的性质', content=text, source_start=0, source_end=len(text)))
        db.add(Question(id=19, user_id=uid, chapter_id=18, content=STEM, question_type='choice', options=OPTIONS,
                        answer='B', explanation='only after answering'))
        conversation.material_id = 17
        conversation.chapter_id = 18


async def test_another_question_avoids_previous_card_without_revealing_it(replay):
    await bind_chapter(replay)
    _, first = await run_action(replay, question_action_for('给我一道本章单选题'), '给我一道本章单选题')
    assert first['ui_blocks'][0]['questions'][0]['text'] == STEM
    async with replay.sessions.begin() as db:
        uid = (await db.get(ChatConversation, replay.conversation_id)).user_id
        db.add(Question(id=20, user_id=uid, chapter_id=18, content='哪个数是最小的质数？',
                        question_type='choice', options=['1', '2', '3'], answer='B'))
    for index, (message, expected) in enumerate([('再给我一道本章单选题', '哪个数是最小的质数？'),
                                                   ('给我一道本章单选题，重做原题', STEM)], 1):
        await run_action(replay, question_action_for(message), message,
                         turn_id=f'{TURN_ID[:-1]}{index}', read_history=False)
        history = await replay.client.get(f'/api/conversations/{replay.conversation_id}')
        item = history.json()['messages'][-1]['ui_blocks'][0]['questions'][0]
        assert item['text'] == expected and 'answer' not in item
    assert replay.model.calls == 0


@pytest.mark.parametrize('native', [False, True])
async def test_diagnostic_candidate_repaired_before_any_write(replay, native):
    weak = dict(QUESTION, text='Agent 调用遇到问题，该怎么做？',
                options=['随意编一个结果', '核实返回值', '假装已经查询过'])
    good = dict(QUESTION, text='两个同名调用乱序完成，Agent 应如何匹配返回值？',
                options=['按发起顺序', '按工具名称', '按对应的调用标识'])
    if native:
        replay.model.native = (weak,)
        replay.model.structured_text = candidate(good)
    else:
        replies = iter([candidate(weak), candidate(good)])
        async def respond(**kwargs):
            replay.model.calls += 1
            return next(replies)
        chat.AIProviderFactory.create_provider.return_value.chat = respond
    msg = '请出一道关于 Agent 的单选题，难一点。'
    _, reply = await run_action(replay, question_action_for(msg), msg)
    assert replay.model.calls == 2
    assert reply['ui_blocks'][0]['questions'][0]['text'] == good['text']
    assert '假装' not in str(reply)


async def test_direct_answer_receives_the_requested_section_even_after_the_old_cutoff(replay):
    await bind_chapter(replay)
    rule = '所有路段通行时间相同时才比较路段数。'
    text = '目录与前文。\n' * 3000 + '\n### 3.2.4 路段与耗时\n' + rule + '\n\n' + '下一小节。\n' * 3000
    async with replay.sessions.begin() as db:
        (await db.get(ChatConversation, replay.conversation_id)).study_mode = 'guided'
        chapter = await db.get(Chapter, 18)
        chapter.title, chapter.content, chapter.source_end = '导航', text, len(text)
        (await db.get(Material, 17)).content = text
    captured = []

    async def receive(**kwargs):
        captured.append(kwargs['system_prompt'])
        yield '各段耗时相同时可以。'

    chat.AIProviderFactory.create_provider.return_value.chat_stream = receive
    _, reply = await replay.send('直接告诉我 3.2.4 里什么时候可以只比较路段数，不用追问。')
    assert len(captured) == 1 and rule in captured[0]
    assert not reply.get('ui_blocks')


@pytest.mark.parametrize(('answer', 'verdict'), [('B. 5', '选对了'), ('A. 4', '不符')])
async def test_keyed_practice_explains_the_reason_without_a_second_model_call(replay, monkeypatch, answer, verdict):
    from app.services.outcome_question_service import encode_question_transfer_metadata

    await bind_chapter(replay)
    explanation = '五只有一和五两个正因数。'
    async with replay.sessions.begin() as db:
        (await db.get(Question, 19)).explanation = encode_question_transfer_metadata({}, explanation=explanation)
    review = AsyncMock(side_effect=AssertionError('already has a keyed explanation'))
    monkeypatch.setattr('app.services.practice_coaching.review_answer', review)
    events, reply = await run_action(replay, question_action_for('给我一道本章单选题'), '给我一道本章单选题')
    assert explanation not in str((reply, events))
    card, = reply['ui_blocks']
    response = await replay.client.post('/api/coach/question-sets/submit', json=dict(
        message_id=reply['id'], conversation_id=replay.conversation_id, block_id=card['block_id'],
        version=card['version'], items=[dict(question_id=card['questions'][0]['id'], attempt_id='keyed-1', answer_text=answer)]))
    assert response.is_success, response.text
    result, = response.json()['results']
    assert verdict in result['feedback_text'] and explanation in result['feedback_text']
    assert 'metadata_source' not in response.text and not result['l2_credited'] and not result['schedule_updated']
    review.assert_not_awaited()


@pytest.mark.parametrize('local', [True, False])
async def test_show_submit_and_reopen_once_without_grading(replay, monkeypatch, local):
    message = '请给我一道本章单选题' if local else REQUEST
    if local:
        await bind_chapter(replay)
        events, reply = await run_action(replay, question_action_for(message), message)
    else:
        replay.model.native = (QUESTION,)
        replay.model.text = '请在题卡上作答。'
        events, reply = await replay.send(message)
    (card,) = reply['ui_blocks']
    (question,) = card['questions']
    assert question['binding_kind'] == ('summary_cited' if local else 'free_ai')
    assert question['text'] == STEM and question['options'] == OPTIONS
    assert 'only after answering' not in str(events) + str(reply)
    assert not {'answer', 'binding', 'explanation'} & question.keys()
    if local:
        assert any(e.get('type') == 'action_result' and e['status'] == 'created' for e in events)
        chat.AIProviderFactory.create_provider.assert_not_awaited()
    else:
        assert any(e.get('type') == 'ui_block_created' and e['block_id'] == card['block_id'] for e in events)
        chat.AIProviderFactory.create_provider.assert_awaited_once()
    key = dict(message_id=reply['id'], conversation_id=replay.conversation_id,
               block_id=card['block_id'], version=card['version'])
    evidence = select(LearningEvent.event_data).where(LearningEvent.event_type == 'teaching.execution.receipt')

    async def practice_receipts():
        async with replay.sessions() as db:
            rows = (await db.scalars(evidence)).all()
        return [r for r in rows if 'answer_revealed_before_attempt' in r]

    assert await practice_receipts() == []
    shown = await replay.client.post('/api/coach/question-sets/display', json=dict(key, question_id=question['id']))
    assert shown.is_success, shown.text
    assert (await practice_receipts())[0]['learner_attempted'] is False
    monkeypatch.setattr('app.services.practice_coaching.review_answer', AsyncMock(side_effect=ValueError('offline')))
    item = dict(question_id=question['id'], attempt_id='answer-1', answer_text='5')
    for retry in [False, True]:
        response = await replay.client.post('/api/coach/question-sets/submit', json=dict(key, items=[item]))
        assert response.is_success, response.text
        (result,) = response.json()['results']
        assert result['committed'] and result['idempotent_replay'] is retry
        assert result['verification'] == 'unverified' and not result['schedule_updated'] and not result['l2_credited']
        if local:
            assert '选对了' in result['feedback_text'] and 'only after answering' in result['feedback_text']
    assert (await practice_receipts())[0]['learner_attempted'] is True
    async with replay.sessions() as db:
        answered = select(LearningEvent.event_data).where(LearningEvent.event_type == 'practice.answered')
        assert (await db.execute(answered)).scalar_one()['user_answer'] == '5'
    if local:
        _, again = await run_action(replay, question_action_for(message), message)
    else:
        _, again = await replay.send(message)
    (restored,) = again['ui_blocks']
    assert restored['block_id'] == card['block_id']
    assert restored['saved_practice'][0]['answer'] == '5'
    if local:
        assert 'only after answering' in restored['saved_practice'][0]['feedback_text']


async def test_reader_action_and_lost_ack_restore_same_map(replay):
    await bind_chapter(replay)
    for _ in range(2):
        events, reply = await replay.send('画本章思维导图', action='mindmap', material_ids=[17])
        (block,) = reply['ui_blocks']
        assert block['kind'] == 'mindmap' and block['chapter_id'] == 18 and '质数只有两个正因数' in block['mermaid_source']
        assert [e['block_id'] for e in events if e.get('type') == 'ui_block_created'] == [block['block_id']]
    chat.AIProviderFactory.create_provider.assert_not_awaited()


@pytest.mark.parametrize('topic', ['质数', '请画一张思维导图。', 'Please draw a mind map.'])
async def test_composer_map_needs_a_topic_or_readable_context(replay, topic):
    replay.model.structured_text = json.dumps({'title': '质数', 'branches': [{'label': '数论性质', 'children': [
        {'label': '正因数', 'children': [{'label': '恰好有两个正因数'}]},
    ]}]})
    events, reply = await replay.send(topic, action='mindmap')
    if topic == '质数':
        (block,) = reply['ui_blocks']
        assert block['kind'] == 'mindmap' and block['title'] == '质数'
        assert not block.get('material_id') and not block.get('chapter_id')
        assert replay.model.calls == 1
    else:
        assert not reply.get('ui_blocks') and any(e.get('status') == 'needs_input' for e in events)
        chat.AIProviderFactory.create_provider.assert_not_awaited()


@pytest.mark.parametrize('unlinked', [False, True])
async def test_generated_practice_uses_selected_source_and_rechecks_project_after_wait(replay, unlinked):
    await bind_chapter(replay)
    async with replay.sessions.begin() as db:
        conv = await db.get(ChatConversation, replay.conversation_id)
        db.add_all([ChatProject(id=51, user_id=conv.user_id, name='数学'),
                    Material(id=52, user_id=conv.user_id, title='新选的资料', content='二是最小的质数。'),
                    ChatProjectMaterial(project_id=51, material_id=17),
                    ChatProjectMaterial(id=53, project_id=51, material_id=52)])
        conv.project_id = 51

    async def generate(*args, **kwargs):
        if unlinked:
            async with replay.sessions.begin() as db:
                await db.delete(await db.get(ChatProjectMaterial, 53))
        return candidate(QUESTION)

    provider = chat.AIProviderFactory.create_provider.return_value
    provider.chat = AsyncMock(side_effect=generate)
    events, reply = await run_action(replay, question_action_for(REQUEST), REQUEST, material_ids=[52], chapter_id=None)
    provider.chat.assert_awaited_once()
    assert '二是最小的质数' in str(provider.chat.call_args) and '两个正因数' not in str(provider.chat.call_args)
    if unlinked:
        assert not reply.get('ui_blocks')
        assert [e['status'] for e in events if e.get('type') == 'action_result'] == ['not_delivered']
        return
    single_card(reply)
    async with replay.sessions() as db:
        binding = (await db.scalar(select(ChatUIBlock.payload)))['questions'][0]['binding']
        assert binding['material_id'] == 52 and binding['chapter_id'] is None


@pytest.mark.parametrize('message,action', [('请给我一道关于质数的单选题', None), ('整理思维导图', 'mindmap')])
async def test_unreadable_image_does_not_supply_learning_context(replay, monkeypatch, message, action):
    async with replay.sessions.begin() as db:
        uid = (await db.get(ChatConversation, replay.conversation_id)).user_id
        db.add(Material(id=17, user_id=uid, title='原图', content_status='image', file_type='png'))
    rag = AsyncMock(side_effect=AssertionError('an explicit action must not call automatic RAG'))
    monkeypatch.setattr(chat_prompt_assembly, '_build_system_prompt_with_rag', rag)
    if action == 'mindmap':
        events, reply = await replay.send(message, action=action, material_ids=[17])
    else:
        events, reply = await run_action(replay, question_action_for(message), message, material_ids=[17])
    assert not reply.get('ui_blocks') and any(e.get('status') == 'needs_input' for e in events)
    rag.assert_not_awaited()
    chat.AIProviderFactory.create_provider.assert_not_awaited()


@pytest.mark.parametrize('chapter', [False, True])
async def test_old_ocr_refusal_is_not_a_source_for_questions(replay, chapter):
    async with replay.sessions.begin() as db:
        conv = await db.get(ChatConversation, replay.conversation_id)
        text = '[P.1]\n无法识别'
        db.add(Material(id=17, user_id=conv.user_id, title='扫描件', file_type='pdf',
                        content_status='extracted', content=text, page_count=1))
        db.add(MaterialOcrPage(material_id=17, user_id=conv.user_id, page_number=1, content='无法识别'))
        if chapter:
            db.add(Chapter(id=18, material_id=17, title='质数', content=text))
            conv.material_id, conv.chapter_id = 17, 18
    msg = '请给我一道关于质数的单选题'
    events, reply = await run_action(replay, question_action_for(msg), msg,
                                     material_ids=[17], chapter_id=18 if chapter else None)
    assert not reply.get('ui_blocks') and any(e.get('status') == 'needs_input' for e in events)
    chat.AIProviderFactory.create_provider.assert_not_awaited()


@pytest.mark.parametrize('lesson', [True, False])
async def test_last_lesson_is_usable_but_action_receipts_are_not(replay, lesson):
    replay.model.text = '质数只有两个正因数。数字二是最小的质数。'
    if lesson:
        await replay.send('解释下质数')
    else:
        await run_action(replay, ChatAction('search_notes', arguments={'query': '质数'}), '查笔记：质数')
    calls_before = replay.model.calls
    msg = '请出一道刚才学的单选题'
    events, _ = await run_action(
        replay, question_action_for(msg), msg,
        turn_id='00000000-0000-4000-8000-000000000124', read_history=False,
    )
    assert [e['status'] for e in events if e.get('type') == 'action_result'] == ['created' if lesson else 'needs_input']
    assert replay.model.calls == calls_before + int(lesson)


async def test_direct_roadmap_edit_restores_one_pending_version_and_keeps_formal_route(replay, monkeypatch):
    from app.models.goal import Goal
    from app.services.roadmap_canvas_service import import_canvas, pending_canvas
    from app.services.roadmap_version_service import confirm_draft, current_view
    from test_roadmap_action import OUTLINE, RENAME

    async with replay.sessions.begin() as db:
        uid = (await db.get(ChatConversation, replay.conversation_id)).user_id
        db.add(Goal(id=11, user_id=uid, title='线性代数'))
        await db.flush()
        draft = await import_canvas(db, uid, 11, OUTLINE)
        original = await confirm_draft(db, uid, draft['id'], expected_revision=draft['revision'],
                                       preview_hash=draft['preview_hash'], auto_shift_unlocked=False)
        node_key = (await current_view(db, uid, goal_id=11))['stages'][0]['nodes'][0]['key']

    replay.model.native = ()
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        if len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'id': 'rm-edit-1', 'type': 'function', 'function': {
                'name': 'prepare_roadmap_changes',
                'arguments': json.dumps({
                    'goal_id': 11,
                    'expected_active_version_id': original['id'],
                    'operations': [{'action': 'node_edit', 'node_key': node_key, 'title': '向量基础'}],
                }, ensure_ascii=False),
            }}]}
        else:
            delta = {'content': '已为你生成路线草案，确认后才会更新正式路线。'}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    snapshots = []
    for _ in range(2):
        events, reply = await replay.send(RENAME, skill_id='roadmap')
        async with replay.sessions() as db:
            active = await current_view(db, uid, goal_id=11)
            pending = await pending_canvas(db, uid, 11)
        assert active['active_version']['id'] == original['id']
        assert active['stages'][0]['nodes'][0]['title'] == '向量'
        assert pending['route']['stages'][0]['nodes'][0]['title'] == '向量基础'
        snapshots.append((pending['id'], pending['revision']))
        path = f"/roadmap?goal_id=11&draft={pending['id']}"
        assert reply['roadmap_preview_path'] == path
        assert [e['preview_path'] for e in events if e.get('type') == 'roadmap_draft_ready'] == [path]
    assert snapshots[0] == snapshots[1]
    assert len(calls) == 2


@pytest.mark.parametrize('message,action,status', [
    ('请给我一道本章单选题', None, 'needs_input'),
    ('联网搜索：质数', ChatAction('web_search', arguments={'query': '质数'}), 'disabled'),
    ('查笔记：质数', ChatAction('search_notes', arguments={'query': '质数'}), 'empty'),
    ('写一条笔记：质数只有两个正因数',
     ChatAction('create_note', arguments={'title': '质数只有两个正因数', 'content': '质数只有两个正因数'}), 'pending'),
    ('记住：我喜欢图形讲解',
     ChatAction('remember', arguments={'key': 'learning_preference', 'value': '我喜欢图形讲解', 'category': 'preference'}),
     'saved'),
])
async def test_local_actions_use_only_the_owned_receipt(replay, message, action, status):
    target_action = action or question_action_for(message)
    for _ in range(2):
        events, reply = await run_action(replay, target_action, message)
        assert [e['status'] for e in events if e.get('type') == 'action_result'] == [status], reply['content']
        assert not reply.get('ui_blocks')
        if status == 'pending':
            (draft,) = reply['drafts']
            assert draft['status'] == 'pending' and draft['intent'] == 'create_note'
            assert [e['draft']['id'] for e in events if e.get('type') == 'draft_created'] == [draft['id']]
        if status == 'saved':
            (memory,) = reply['memory_events']
            assert memory['review_status'] == 'confirmed' and memory['value'] == '我喜欢图形讲解'
    if message.startswith('请给我一道'):
        chat.AIProviderFactory.create_provider.assert_not_awaited()


async def test_disabled_feature_and_unowned_material_cannot_generate(replay, monkeypatch):
    from app.services.chat_question_sets import create_coach_question_set
    from app.services.tool_registry import coach_tools_for_skill

    response = await replay.client.post('/api/chat/send', json=dict(
        message='画思维导图', action='mindmap', conversation_id=replay.conversation_id,
        material_ids=[999], turn_id=TURN_ID))
    assert response.status_code == 404
    monkeypatch.setattr(settings, 'CHAT_QUESTION_SETS_ENABLED', False)
    assert 'present_question_set' not in coach_tools_for_skill(None)
    assert 'present_question_set' not in coach_tools_for_skill({'id': 'quiz', 'source': 'builtin'})
    assert (await create_coach_question_set(1, replay.conversation_id, TURN_ID, {'questions': [QUESTION]})) == {
        'status': 'disabled',
    }
    events, reply = await replay.send('质数', action='mindmap')
    assert not reply.get('ui_blocks') and any(e.get('status') == 'disabled' for e in events)
    chat.AIProviderFactory.create_provider.assert_not_awaited()


@pytest.mark.parametrize('move', ['independent_evidence_check', 'pause'])
async def test_explicit_action_cannot_replace_a_protected_step(replay, monkeypatch, move):
    from app.services.chat_tool_dispatch import lesson_tools
    from app.services.tool_registry import coach_tools_for_skill

    await bind_chapter(replay)
    monkeypatch.setattr(chat_prompt_assembly, 'build_learning_session_context', AsyncMock(return_value={
        'context_version': 'v1',
        'teaching_move': {'move': move, 'questions': 0},
    }))
    events, reply = await replay.send('整理思维导图', action='mindmap', material_ids=[17])
    assert not reply.get('ui_blocks') and not reply.get('question_card_available')
    assert [e['status'] for e in events if e.get('type') == 'action_result'] == ['disabled']
    chat.AIProviderFactory.create_provider.assert_not_awaited()
    if move == 'independent_evidence_check':
        assert lesson_tools(coach_tools_for_skill(None), {'teaching_move': move, 'allow_questions': 0}) == {}


async def test_note_search_applies_project_before_limiting_and_uses_linked_chapters(replay, monkeypatch):
    async with replay.sessions.begin() as db:
        conv = await db.get(ChatConversation, replay.conversation_id)
        uid = conv.user_id
        db.add_all([ChatProject(id=51, user_id=uid, name='数学'),
                    Material(id=52, user_id=uid, title='数论'), Material(id=53, user_id=uid, title='项目外'),
                    ChatProjectMaterial(project_id=51, material_id=52),
                    Chapter(id=54, material_id=52, title='数论练习'),
                    Note(id=55, user_id=uid, title='我的质数摘录', content='质数只有两个正因数'),
                    NoteLink(note_id=55, link_type='chapter', link_id=54)])
        db.add_all(Note(id=i, user_id=uid, title='质数', content='不要显示项目外的质数', material_id=53)
                   for i in range(60, 150))
        conv.project_id = 51

    replay.model.native = ()
    provider = replay.model.provider()
    tool_outputs = []

    async def create(**body):
        tool_msgs = [m['content'] for m in body['messages'] if m.get('role') == 'tool']
        if not tool_msgs:
            delta = {'tool_calls': [{'index': 0, 'id': 'sn-1', 'type': 'function', 'function': {
                'name': 'search_notes', 'arguments': json.dumps({'query': '质数'}, ensure_ascii=False),
            }}]}
        else:
            tool_outputs.extend(tool_msgs)
            delta = {'content': '已检索当前项目笔记：质数只有两个正因数。'}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    _, reply = await replay.send('查笔记：质数')
    assert tool_outputs and '质数只有两个正因数' in tool_outputs[0] and '项目外' not in tool_outputs[0]
    assert '质数只有两个正因数' in reply['content'] and '项目外' not in reply['content']


async def test_empty_project_does_not_search_unrelated_notes(replay):
    from app.services.chat_tool_dispatch import build_coach_tool_dispatcher

    async with replay.sessions.begin() as db:
        conv = await db.get(ChatConversation, replay.conversation_id)
        uid = conv.user_id
        db.add(ChatProject(id=51, user_id=uid, name='空项目'))
        db.add(Note(id=55, user_id=uid, title='质数', content='项目外的质数'))
        conv.project_id = 51
    dispatch = build_coach_tool_dispatcher(
        user_id=uid, conversation_id=replay.conversation_id, turn_id=TURN_ID,
        selected_skill=None, search_settings=None, search_allowed=False,
    )
    result = await dispatch('search_notes', {'query': '质数'})
    assert result['items'] == [] and '项目外' not in str(result)


async def test_note_store_error_is_not_a_zero_hit_search(replay, monkeypatch):
    monkeypatch.setattr('app.services.context_store.KeywordContextStore.retrieve', AsyncMock(side_effect=OSError()))
    events, reply = await run_action(replay, ChatAction('search_notes', arguments={'query': '质数'}), '查笔记：质数')
    assert '检索失败' in reply['content']
    assert [e['status'] for e in events if e.get('type') == 'action_result'] == ['not_delivered']


@pytest.mark.parametrize('hosted', [False, True])
async def test_search_preserves_the_chosen_provider_and_replays_only_actual_sources(replay, monkeypatch, hosted):
    from app.services.web_search import WebSearchResult
    url = 'https://example.org/primes'
    search = AsyncMock(return_value=[WebSearchResult(title='质数', url=url, snippet='定义', source_provider='exa')])
    monkeypatch.setattr('app.services.web_search.search_web', search)
    provider = chat.AIProviderFactory.create_provider.return_value
    provider.search_sources = AsyncMock(return_value=[{'url': url, 'title': '质数'}, {'url': 'invalid'}])
    for _ in range(2):
        events, reply = await run_action(
            replay, ChatAction('web_search', arguments={'query': '质数'}), '联网搜索：质数',
            web_search_enabled=True,
            web_search_mode='provider_hosted' if hosted else 'app_search',
            web_search_provider_name='exa',
        )
        assert url in reply['content']
        (event,) = [e for e in events if e.get('type') == 'web_search_results']
        assert [r['url'] for r in event['results']] == [url]
    if hosted:
        provider.search_sources.assert_awaited_once_with('质数', limit=5)
        search.assert_not_awaited()
    else:
        search.assert_awaited_once()
        assert search.await_args.kwargs['settings']['provider'] == 'exa'
        assert replay.model.calls == 0


@pytest.mark.parametrize('after_save', [False, True])
async def test_disconnect_before_generation_or_after_write(replay, after_save):
    topic = '质数'
    replay.model.structured_text = json.dumps({'title': '质数', 'branches': [{'label': '数论性质', 'children': [
        {'label': '正因数', 'children': [{'label': '恰好有两个正因数'}]},
    ]}]})
    async with replay.sessions() as db:
        conv = await db.get(ChatConversation, replay.conversation_id)
        body = chat.ChatRequest(message=topic, action='mindmap', conversation_id=conv.id, turn_id=TURN_ID,
                                history=[], web_search_enabled=False)
        response = await chat.chat_send(body, db=db, current_user=SimpleNamespace(id=conv.user_id))
        stream = response.body_iterator
        async for frame in stream:
            if ('ui_block_created' if after_save else 'run_started') in frame:
                break
        await stream.aclose()
    async with replay.sessions() as db:
        turn = await db.get(ChatTurn, TURN_ID)
        assert turn.status == ('completed' if after_save else 'interrupted')
    restored = await replay.read(topic)
    if after_save:
        (block,) = restored['ui_blocks']
        assert block['kind'] == 'mindmap' and block['title'] == '质数'
        _, retried = await replay.send(topic, action='mindmap')
        assert retried['ui_blocks'] == [block] and replay.model.calls == 1
    else:
        assert not restored.get('ui_blocks') and replay.model.calls == 0
