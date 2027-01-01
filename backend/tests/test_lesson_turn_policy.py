"""Replay chapter turns at the delivery boundary, including a disobedient provider."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models.chat import ChatConversation, ChatTurn
from app.models.learning_event import LearningEvent
from app.routers import chat
from app.services import chat_prompt_assembly
from app.services.chat_delivery import offer_candidate
from app.services.chat_tool_dispatch import build_coach_tool_dispatcher, learner_turn_used
from app.services.context_builder import ContextBuilder
from test_cross_model_question_delivery import (
    QUESTION, TEXT_QUESTION, TURN_ID, bind_chapter, replay,  # noqa: F401
)

pytestmark = pytest.mark.asyncio


async def chapter(replay, mode):
    await bind_chapter(replay)
    async with replay.sessions.begin() as db:
        (await db.get(ChatConversation, replay.conversation_id)).study_mode = mode


async def diagnostics(replay):
    async with replay.sessions() as db:
        turn = await db.get(ChatTurn, TURN_ID)
        return json.loads(turn.context_diagnostics)


@pytest.mark.parametrize('mode,message,expected', [
    ('guided', '直接告诉我本章里最小的质数是什么，不要追问。', 'answer_directly'),
    ('guided', '请先给示范，用质数举个例子。', 'worked_example'),
    ('diagnostic', '先让我看一个完整例子。', 'worked_example'),
    ('diagnostic', '我只有两分钟，举个质数的例子。', 'short_example'),
    ('diagnostic', '请给我演示一下质数，不要出题。', 'worked_example'),
])
async def test_no_automatic_quiz_even_if_native_model_requests_one(replay, monkeypatch, mode, message, expected):
    from app.services.chat_tool_dispatch import lesson_tools
    from app.services.tool_registry import coach_tools_for_skill

    await chapter(replay, mode)
    replay.model.native = ()
    replay.model.text = '为什么是二？因为它只有两个正因数。'
    provider = replay.model.provider()
    calls = []

    async def create(**request):
        calls.append(request)
        return await replay.model.create(**request)

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    monkeypatch.setattr('app.ai.turn_runtime.plan_runtime_route', AsyncMock(return_value=SimpleNamespace(
        use_tools=True, auto_retrieve=False, source='test', attempts=1)))
    prep = AsyncMock(return_value='旧教案：必须再考一次。')
    monkeypatch.setattr('app.services.chapter_lesson.lesson_context', prep)
    events, reply = await replay.send(message)
    assert len(calls) == 1
    names = {d['function']['name'] for d in calls[0]['tools']}
    # Natural-language demo/direct turns do not regex-strip tools; guidance is carried via prompt policy.
    assert 'inspect_material_image' in names or 'load_tools' in names
    policy = chat._lesson_turn_policy(message, chat._ChatPromptParts(message=message))
    all_tools = coach_tools_for_skill(None)
    assert 'present_question_set' in lesson_tools(all_tools, policy)
    # Formal server-bound independent retest still strips all tools.
    assert lesson_tools(all_tools, {'teaching_move': 'independent_check', 'allow_questions': 0}) == {}
    assert lesson_tools(all_tools, {'teaching_move': 'independent_evidence_check', 'allow_questions': 0}) == {}
    prompt = calls[0]['messages'][0]['content']
    assert '数字二是最小的质数' in prompt and '本轮追问上限：0' in prompt
    if expected == 'answer_directly':
        assert '直接' in prompt
    assert not any(s in prompt for s in ('小步反问', 'present_question_set', '本章测漏开场', '旧教案'))
    prep.assert_not_awaited()
    assert not reply.get('ui_blocks') and not reply.get('question_card_available')
    assert reply['content'] == replay.model.text
    assert not any(e.get('type') == 'ui_block_created' for e in events)
    diag = (await diagnostics(replay))['prompt_assembly']
    assert diag['teaching_move'] == expected and diag['allow_questions'] == 0
    assert not diag['degraded_to_safe_fallback'] and not diag['review_reserved']
    async with replay.sessions() as db:
        receipt = await db.scalar(select(LearningEvent.event_data).where(
            LearningEvent.event_type == 'teaching.execution.receipt'))
        assert receipt['planned_strategy'] == expected and not receipt['question_displayed']


@pytest.mark.parametrize('mode', ['guided', 'diagnostic'])
async def test_sync_continuation_uses_source_without_old_opening_or_probe(replay, monkeypatch, mode):
    await chapter(replay, mode)
    replay.model.text = '这是本章开头。'
    await replay.send('从头学。')
    provider = replay.model.provider()
    provider.chat = AsyncMock(return_value='原题是“哪个数是质数？”二是最小的质数。')
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    monkeypatch.setattr(chat_prompt_assembly, 'build_learning_session_context', AsyncMock(return_value={
        'context_version': 'v1', 'teaching_move': {'move': 'active_recall', 'questions': 1},
        'optional_counterexample': {'question': '旧备问'},
    }))
    response = await replay.client.post('/api/chat/send-sync', json={
        'conversation_id': replay.conversation_id, 'message': '请先给示范，用质数举个例子。'})
    assert response.json()['reply'] == provider.chat.return_value
    prompt = provider.chat.call_args.kwargs['system_prompt']
    assert '数字二是最小的质数' in prompt and '本轮追问上限：0' in prompt
    assert '旧备问' not in prompt and '小步反问' not in prompt and '测漏' not in prompt


async def test_review_reservation_cannot_override_demo_or_enable_conversion(replay, monkeypatch):
    await chapter(replay, 'diagnostic')
    replay.model.text = '比如二只有两个正因数。'
    snapshot = {'context_version': 'v1', 'teaching_move': {'move': 'active_recall', 'questions': 0,
                'followup': 'pending'}, 'classroom_review': {'candidate': {'id': 77}}}
    monkeypatch.setattr(chat_prompt_assembly, 'build_learning_session_context', AsyncMock(return_value=snapshot))
    attach = AsyncMock()
    monkeypatch.setattr('app.services.classroom_interleaving_service.attach_natural_interleave_question_set', attach)
    await replay.send('请先给示范。')
    attach.assert_not_awaited()
    diag = (await diagnostics(replay))['prompt_assembly']
    assert not diag['review_reserved'] and diag['allow_questions'] == 0
    assert not offer_candidate(chat.ChatRequest(message='考考我', conversation_id=replay.conversation_id),
                               None, diag, TEXT_QUESTION, True)


@pytest.mark.parametrize('message', ['给我一道题，答完别再追问。', '请给我一道本章单选题，答完别再追问。'])
async def test_requested_card_is_not_an_extra_followup(replay, monkeypatch, message):
    await chapter(replay, 'guided')
    replay.model.native = (QUESTION,)
    replay.model.text = '请在题卡上作答。'
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        declared = {tool['function']['name'] for tool in body.get('tools') or []}
        if 'present_question_set' not in declared and len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'id': 'load_q', 'type': 'function', 'function': {
                'name': 'load_tools', 'arguments': json.dumps({'names': ['present_question_set']}),
            }}]}

            async def frames():
                yield {'choices': [{'delta': delta, 'finish_reason': None}]}
                yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls'}]}

            return frames()
        return await replay.model.create(**body)

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    events, reply = await replay.send(message)
    [card] = reply['ui_blocks']
    assert card['action'] == 'submit_inline' and len(card['questions']) == 1
    assert card['questions'][0]['text'] == QUESTION['text']
    assert len(calls) >= 2 and (await diagnostics(replay))['prompt_assembly']['allow_questions'] == 0
    assert sum(e.get('type') == 'ui_block_created' for e in events) == 1
    calls_before = len(calls)
    _, restored = await replay.send(message)
    assert restored['ui_blocks'] == [card] and len(calls) == calls_before


@pytest.mark.parametrize('pause', [True, False])
async def test_bound_stop_or_retest_never_sends_lesson_to_reply_model(replay, monkeypatch, pause):
    await chapter(replay, 'diagnostic')
    route = '/practice/22?evaluation=3&retest_id=5'
    monkeypatch.setattr(chat_prompt_assembly, 'build_learning_session_context', AsyncMock(return_value={
        'context_version': 'v1', 'teaching_move': {'move': 'independent_check', 'questions': 1},
        'recommended_next_step': {'kind': 'take_retest'}, 'action_route': route,
    }))
    message = '今天先到这里。' if pause else '请先给示范，直接告诉我答案。'
    if pause:
        replay.model.text = '好的，今天先休息，下次从这里继续。'
        provider = chat.AIProviderFactory.create_provider.return_value
        provider.chat = AsyncMock(return_value=replay.model.text)
        _, reply = await replay.send(message)
        assert replay.model.calls == 1 and reply['content'] == replay.model.text
        assert not reply.get('ui_blocks') and route not in reply['content']
        sync = await replay.client.post('/api/chat/send-sync', json={
            'conversation_id': replay.conversation_id, 'message': message})
        assert sync.json()['reply'] == replay.model.text and provider.chat.await_count == 1
        return
    _, reply = await replay.send(message)
    assert not reply.get('ui_blocks') and '质数' not in reply['content']
    assert route in reply['content']
    sync = await replay.client.post('/api/chat/send-sync', json={
        'conversation_id': replay.conversation_id, 'message': message})
    assert sync.json()['reply'] == reply['content']
    chat.AIProviderFactory.create_provider.assert_not_awaited()


async def test_dispatch_rejects_undeclared_and_double_question_before_writing(monkeypatch):
    assert learner_turn_used(TEXT_QUESTION)
    assert not learner_turn_used('原题是“你会选哪个？”')
    assert not learner_turn_used('为什么是二？因为它只有两个正因数。')
    write = AsyncMock()
    monkeypatch.setattr('app.services.chat_question_sets.create_coach_question_set', write)
    common = dict(user_id=1, conversation_id=1, turn_id=TURN_ID, selected_skill=None,
                  search_settings=None, search_allowed=False)
    dispatch = build_coach_tool_dispatcher(**common, enabled_tools={})
    with pytest.raises(ValueError, match='unsupported_tool'):
        await dispatch('present_question_set', {'questions': [QUESTION]})
    dispatch = build_coach_tool_dispatcher(**common, question_limit=1, collected_reply=['请你给出自己的判断。'])
    assert (await dispatch('present_question_set', {'questions': [QUESTION]}))['status'] == 'disabled'
    dispatch = build_coach_tool_dispatcher(**common, question_limit=1)
    assert (await dispatch('present_question_set', {'questions': [QUESTION, QUESTION]}))['status'] == 'disabled'
    write.assert_not_awaited()


@pytest.mark.parametrize('text', [
    '在使用除法前，一定要检查输入。请先判断分母是否为零。',
    '二是质数。请你选择合适的方法验证。',
    '原题是“你觉得哪个是质数？”',
    '为什么是二？因为它只有两个正因数。',
    '题设缺少范围。你能否补充范围？',
    '两种情况。你会看到不同结果。',
])
async def test_visible_text_matches_durable_text_across_split_deltas(replay, monkeypatch, text):
    provider = replay.model.provider()

    async def stream(**kwargs):
        for char in text:
            yield char

    provider.chat_stream = stream
    provider.chat = AsyncMock(return_value=text)
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    message = '先给示范，别考我。'
    _, reply = await replay.send(message)
    assert reply['content'] == text
    sync = await replay.client.post('/api/chat/send-sync', json={'message': message})
    assert sync.json()['reply'] == reply['content']


async def test_normal_diagnostic_can_still_use_one_card_and_no_second_question(replay):
    await chapter(replay, 'diagnostic')
    replay.model.native = (QUESTION,)
    replay.model.text = '请看题卡。'
    _, reply = await replay.send('帮我测漏。')
    [card] = reply['ui_blocks']
    assert card['kind'] == 'question_set' and len(card['questions']) == 1
    assert reply['content'] == '请看题卡。'


async def test_requested_mindmap_survives_no_quiz(replay):
    await chapter(replay, 'diagnostic')
    _, reply = await replay.send('请画本章思维导图，别考我。', action='mindmap', material_ids=[17])
    [block] = reply['ui_blocks']
    assert block['kind'] == 'mindmap' and block['chapter_id'] == 18
    assert not reply.get('question_card_available')


@pytest.mark.parametrize('text', [
    '不要给我出关于质数的单选题，只讲概念。',
    '我只有两分钟，用本章举个例子，别考我。',
    '只讲一个例子，帮我保存成笔记。',
    '举个例子，然后帮我安排复习计划。',
    '请根据我的学习进度生成新路线。',
])
async def test_limit_unrelated_operations_only_for_simple_explanations(text):
    from app.services.chat_tool_dispatch import lesson_tools
    from app.services.tool_registry import coach_tools_for_skill

    all_tools = coach_tools_for_skill(None)
    policy = chat._lesson_turn_policy(text, chat._ChatPromptParts(message=text))
    allowed = lesson_tools(all_tools, policy)
    assert set(allowed) == set(all_tools)
    assert {'read_material', 'inspect_material_image', 'search_notes', 'create_note', 'propose_study_plan'} <= set(allowed)
    assert lesson_tools(all_tools, {'teaching_move': 'independent_check', 'allow_questions': 0}) == {}
    assert lesson_tools(all_tools, {'teaching_move': 'independent_evidence_check', 'allow_questions': 0}) == {}


async def test_sync_explicit_count_overrides_diagnostic_opening(replay, monkeypatch):
    await chapter(replay, 'diagnostic')
    provider = replay.model.provider()
    provider.chat = AsyncMock(return_value='一、二是质数吗？\n二、四是质数吗？')
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    response = await replay.client.post('/api/chat/send-sync', json={
        'conversation_id': replay.conversation_id, 'message': '请出两道本章判断题，难一点，答完别再追问。'})
    assert response.json()['reply'] == provider.chat.return_value
    prompt = provider.chat.call_args.kwargs['system_prompt']
    assert '数字二是最小的质数' in prompt and '测漏' not in prompt
    assert '本轮追问上限：0' in prompt and '指定的 2 道题' not in prompt


async def test_self_directed_debugging_keeps_observations_not_prepared_diagnosis(replay, monkeypatch):
    await chapter(replay, 'guided')
    prep = AsyncMock(return_value='旧教案：高亮答案。')
    monkeypatch.setattr('app.services.chapter_lesson.lesson_context', prep)
    monkeypatch.setattr(chat_prompt_assembly, 'build_learning_session_context', AsyncMock(return_value={
        'context_version': 'v1', 'teaching_move': {'move': 'contrastive_examples', 'questions': 1},
        'teaching_resume': {'checkpoint_summary': '旧诊断'}, 'optional_counterexample': {'question': '旧备问'},
    }))
    received = {}

    async def stream(**kwargs):
        received.update(kwargs)
        yield '这是你记录的两组结果。'

    chat.AIProviderFactory.create_provider.return_value.chat_stream = stream
    _, reply = await replay.send('让我自己排查，只列现有记录。')
    prompt = received['system_prompt']
    assert '把判断留给学习者' in prompt and '数字二是最小的质数' in prompt
    assert not any(s in prompt for s in ('旧诊断', '旧教案', '旧备问', '从头带我学'))
    prep.assert_not_awaited()
    assert not reply.get('ui_blocks')


async def test_missing_session_still_respects_demo_in_combined_chapter_block(replay):
    from app.services.chapter_focus_service import build_chapter_focus_context

    await chapter(replay, 'diagnostic')
    async with replay.sessions() as db:
        uid = (await db.get(ChatConversation, replay.conversation_id)).user_id
        focus = await build_chapter_focus_context(db, user_id=uid, chapter_id=18,
                                                  study_mode='diagnostic', is_opening_turn=True)
    assert 'present_question_set' in focus['prompt_block']
    message = '请先给示范。'
    parts = chat._ChatPromptParts(message=message, chapter_focus_block=focus['prompt_block'])
    prompt, _, diag = chat.assemble_chat_prompt_with_budget(
        parts=parts, context_builder=ContextBuilder(), provider=replay.model.provider(),
        current_message={'role': 'user', 'content': message}, supports_tools=True,
        enabled_tool_names=['present_question_set', 'inspect_material_image'], token_budget_override=8192)
    assert '数字二是最小的质数' in prompt and 'present_question_set' not in prompt
    assert '测漏' not in prompt and diag['allow_questions'] == 0 and not diag['degraded_to_safe_fallback']
