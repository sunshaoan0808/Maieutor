"""Regression: a CPU cache analogy must not erase the lesson being taught."""
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from test_cross_model_question_delivery import TURN_ID, replay

from app.models.chat import ChatMessage, ChatToolCall, ChatTurn
from app.models.material import Material
from app.routers import chat
from app.services import chat_prompt_assembly
from app.services.context_builder import ContextBuilder
from app.services.learning_intent import parse_turn_constraints
from app.services.memory_retention_service import project_experience
from app.services.prompt_assembler import (
    PromptAssembler,
    PromptFragment,
    verify_assembled_prompt,
)
from app.utils.prompt_safety import wrap_untrusted_context

__all__ = ['replay']


def test_context_projection_preserves_quotes_and_does_not_disable_a_lesson():
    builder = ContextBuilder()
    text = '教材定义 policy_version，举例 worked_example 和 active_recall'
    original = project_experience({'text': text}, now=datetime.now(UTC))
    builder.add('experience:example', 'experience', original)
    builder.add('hypothesis:example', 'hypothesis', {
        'policy_version': 'private', 'selection': {'scanned': 999}, 'details': [{'policy_version': 'private'}],
    })
    parts = chat._ChatPromptParts(
        message='接下来学啥', conversation_digest='已经比较 KV Cache 与 CPU Cache。',
        session_state_view='继续第二章「上下文工程」', session_state_revision=4,
        time_line='动态时钟', persona_prompt='教练人格',
        auto_appendix='内部污染：policy_version=private',
    )
    prompt, bundle, diag = chat.assemble_chat_prompt_with_budget(
        parts=parts, context_builder=builder, provider=None,
        current_message={'role': 'user', 'content': parts.message}, token_budget_override=20000,
    )
    assert not diag['degraded_to_safe_fallback'] and diag['verification_ok']
    assert diag['isolated_fragments'] == ['auto_activated_method']
    assert text in prompt and 'private' not in prompt and 'scanned' not in prompt
    assert 'policy_version' in original['retention']
    assert prompt.index('教练人格') < prompt.index('继续第二章') and '已经比较 KV Cache' in prompt
    assert prompt.index('教练人格') < prompt.index('动态时钟')
    assert text not in json.dumps(bundle.diagnostics, ensure_ascii=False)


def test_quoted_content_does_not_bypass_reserved_answer_check():
    quoted = wrap_untrusted_context('原文', 'active_recall / protected sample')
    assembled = PromptAssembler().assemble(
        teaching_move='worked_example',
        fragments=[PromptFragment('material', 2, 'material:1', quoted)],
    )
    check = verify_assembled_prompt(assembled, teaching_move='worked_example', allow_questions=1,
                                    forbidden_substrings=('protected sample',))
    assert check.violations == ('forbidden_substring_leaked:0',)


def test_degraded_prompt_recovers_only_verified_focus():
    parts = chat._ChatPromptParts(
        message='从哪里继续', session_state_view='第二章：KV Cache',
        session_context={'goal_summary': {'title': 'policy_version=private'}},
    )
    for secret in ((), ('KV Cache',)):
        parts.forbidden_substrings = secret
        text, _, diag = chat.assemble_chat_prompt_with_budget(
            parts=parts, context_builder=ContextBuilder(), provider=None,
            current_message={'role': 'user', 'content': parts.message}, token_budget_override=4000,
        )
        assert diag['degraded_to_safe_fallback'] and 'private' not in text
        assert ('第二章' in text) == diag['session_state_included'] == (not secret)


def test_local_direction_overrides_handoff_and_keeps_answer_style_independent():
    builder = ContextBuilder()
    builder.add('agent:brief', 'state', '跨窗默认建议')
    parts = chat._ChatPromptParts(
        message='这里的缓存是什么？', session_state_view='缓存服务：数据库更新顺序',
        has_session_focus=True, session_switched=True, chapter_continuation_block='旧章节交接',
        session_context={'goal_summary': {'title': '旧学习目标'},
                         'teaching_resume': {'checkpoint_summary': '跨窗旧停点'}},
    )
    text, _, diag = chat.assemble_chat_prompt_with_budget(
        parts=parts, context_builder=builder, provider=None,
        current_message={'role': 'user', 'content': parts.message}, token_budget_override=6000,
    )
    assert '数据库更新顺序' in text and not any(s in text for s in ('跨窗默认建议', '旧学习目标', '跨窗旧停点', '旧章节交接'))
    assert diag['allow_questions'] == 1 and '本窗语境' in text


def test_hard_constraints_do_not_infer_subject_from_unmatched_text():
    for text in ('接下来学什么', '好的，那接下来学啥', '这种缓存呢？', '我指的是 Agent 方面的呀',
                 '今天换成数据库', '他举例说「今天先停」'):
        constraint = parse_turn_constraints(text)
        assert constraint.intent == 'conversation' and constraint.explicit_topic is None
    short = parse_turn_constraints('只有十分钟，直接告诉我，不要出题')
    assert short.available_minutes == 10 and not short.allow_questions and short.direct_style
    assert parse_turn_constraints('今天就到这里').intent == 'stop'
    assert 'end_lesson' in parse_turn_constraints('今天就到这里').reason_codes
    assert 'end_lesson' not in parse_turn_constraints('先停一下').reason_codes
    assert parse_turn_constraints('翻译：今天就到这里').intent != 'stop'


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['send', 'send-sync'])
async def test_full_history_at_provider_includes_original_scope_and_analogy(replay, monkeypatch, path):
    pairs = [
        ('继续学 Agent 第二章上下文工程', '这节讲稳定前缀。'),
        *((f'追问 {n}', f'讲解 {n}') for n in range(16)),
        ('前缀缓存有何用？', '复用已经计算出的 KV。'),
        ('类似 CPU Cache 吗？', '都是复用，但对象不同。'),
        ('那举个例子', '比如商品数据库的旁路缓存。'),
    ]
    async with replay.sessions.begin() as db:
        for question, reply in pairs:
            db.add_all([ChatMessage(conversation_id=replay.conversation_id, role=role, content=text)
                        for role, text in [('user', question), ('assistant', reply)]])
    captured = {}

    async def stream(**kwargs):
        captured.update(kwargs)
        yield '先接回第二章。'

    provider = chat.AIProviderFactory.create_provider.return_value
    provider.chat_stream = stream
    provider.chat = AsyncMock(return_value='先接回第二章。')
    monkeypatch.setattr('app.ai.turn_runtime.plan_runtime_route', AsyncMock(return_value=SimpleNamespace(
        use_tools=False, auto_retrieve=False, source='test', attempts=1)))
    response = await replay.client.post(f'/api/chat/{path}', json={
        'conversation_id': replay.conversation_id, 'turn_id': TURN_ID, 'message': '好的，那接下来学啥',
    })
    assert response.status_code == 200 and '先接回第二章' in response.text
    if path == 'send-sync':
        captured.update(provider.chat.call_args.kwargs)
    assert '类比' in captured['system_prompt']
    assert [m['content'] for m in captured['messages']] == [
        *(text for pair in pairs for text in pair), '好的，那接下来学啥',
    ]


@pytest.mark.asyncio
async def test_fallback_removes_actual_runtime_tools(replay, monkeypatch):
    replay.model.native = ()
    replay.model.text = '直接答复。'
    monkeypatch.setattr('app.ai.turn_runtime.plan_runtime_route', AsyncMock(return_value=SimpleNamespace(
        use_tools=True, auto_retrieve=True, source='test', attempts=1)))
    monkeypatch.setattr(chat_prompt_assembly, 'build_learning_session_context', AsyncMock(return_value={
        'context_version': 'v', 'goal_summary': {'title': 'policy_version=private'},
        'teaching_move': {'move': 'worked_example', 'questions': 1},
    }))
    tool_loop = AsyncMock()
    monkeypatch.setattr('app.ai.turn_runtime.run_turn', tool_loop)
    _, reply = await replay.send('接着刚才的例子。')
    assert reply['content'] == replay.model.text
    tool_loop.assert_not_called()
    async with replay.sessions() as db:
        diag = json.loads((await db.get(ChatTurn, TURN_ID)).context_diagnostics)['prompt_assembly']
        assert diag['degraded_to_safe_fallback'] and diag['runtime_tools'] == []


@pytest.mark.asyncio
async def test_direct_route_can_keep_a_lesson_and_correct_after_a_detour(replay, monkeypatch):
    """Exercise the SSE codec, private write, actual save, replay and next request."""
    replay.model.native = ()
    calls = []
    lesson = '第二章 上下文工程'
    prompt = f'继续学习 Agent {lesson}的 KV Cache'
    mock_route = SimpleNamespace(use_tools=False, auto_retrieve=False, source='test', attempts=1)
    monkeypatch.setattr('app.ai.turn_runtime.plan_runtime_route', AsyncMock(return_value=mock_route))

    async def answer(**request):
        calls.append(request)
        change = {'op': 'set_focus', 'mode': 'initial', 'scope': lesson, 'point': 'KV Cache',
                  'evidence': [{'ref': 'current_user', 'quote': lesson}]}

        async def frames():
            yield {'choices': [{'delta': {'content': '先看稳定前缀。'}, 'finish_reason': None}]}
            if len(calls) == 1:
                tool = {'index': 0, 'id': 'keep_focus', 'type': 'function', 'function': {
                    'name': 'update_session_state', 'arguments': json.dumps({'changes': [change]})}}
                yield {'choices': [{'delta': {'tool_calls': [tool]}, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if len(calls) == 1 else 'stop'}]}

        return frames()

    provider = chat.AIProviderFactory.create_provider.return_value
    provider.client.chat.completions.create = answer
    for text in [prompt, '直接回答我，不要追问。和 CPU Cache 是一样的吗？', '我指的是 Agent 方面的呀']:
        response = await replay.client.post('/api/chat/send', json={
            'conversation_id': replay.conversation_id, 'message': text, 'turn_id': str(uuid4()),
        })
        assert response.status_code == 200 and '[DONE]' in response.text
        assert 'update_session_state' not in response.text and 'keep_focus' not in response.text
    assert len(calls) == 3
    for request in calls:
        assert {item['function']['name'] for item in request['tools']} == {
            'read_session_state', 'update_session_state',
        }
    for request in calls[1:]:
        system = request['messages'][0]['content']
        assert lesson in system and 'KV Cache' in system and '本窗主线' in system
    assert '本轮追问上限：0' in calls[1]['messages'][0]['content']


@pytest.mark.asyncio
async def test_legacy_unbound_window_only_offers_actual_owned_reads(replay):
    from app.models.chat import ChatConversation

    async with replay.sessions.begin() as db:
        cid = replay.conversation_id
        uid = (await db.get(ChatConversation, cid)).user_id
        sources = [Material(user_id=uid, title=title, file_type='md') for title in (
            '第 2 章 上下文工程', '第 1 章 Agent Loop', '无效来源',
        )]
        db.add_all(sources)
        await db.flush()
        for source, tool, status in zip(sources, ('read_material', 'search_materials', 'read_material'),
                                        ('ok', 'ok', 'failed'), strict=True):
            db.add(ChatToolCall(user_id=uid, conversation_id=cid, turn_id='source', call_id=str(source.id),
                                tool_name=tool, status=status, round=1, call_index=source.id,
                                args=json.dumps({'material_id': source.id})))
        await db.flush()
        hint = await chat._lesson_source_hint(db, uid, cid)
        assert '上下文工程' in hint and 'Agent Loop' not in hint and '无效来源' not in hint
        assert not await chat._lesson_source_hint(db, uid + 1, cid)
