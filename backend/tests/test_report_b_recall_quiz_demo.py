"""Regression tests for Report B:
1. Decoupling submitted-answer recall from allow_questions ("别再考我，直接讲我选的那项")
2. Deterministic single-choice uniqueness checks (broadened primes + shortest-path ties)
3. Shortest-path demo counterexample verification (first_seen_dist > final_dist)
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.models.chat import ChatTurn
from app.models.learning_event import LearningEvent
from app.routers import chat
from app.services import practice_coaching
from app.services.chat_question_sets import (
    QuestionItemBinding,
    QuestionPromptV2,
    QuestionSetItemSubmission,
    SubmitQuestionSetRequest,
    create_submittable_question_set,
    submit_question_set_answers,
)
from app.services.question_action import QuestionAction, validate_question_values
from app.services.teaching_demo import (
    DemoTail,
    needs_early_stop_counterexample,
    path_refutes_early_stop,
)
from test_cross_model_question_delivery import TURN_ID, bind_chapter, replay  # noqa: F401
from test_lesson_turn_policy import chapter


async def _post_turn(replay, message: str, *, turn_id: str = TURN_ID):
    response = await replay.client.post(
        '/api/chat/send',
        json={
            'message': message,
            'conversation_id': replay.conversation_id,
            'history': [],
            'chat_mode': 'normal',
            'web_search_enabled': False,
            'turn_id': turn_id,
        },
    )
    assert response.status_code == 200, response.text
    frames = [line[5:].strip() for line in response.text.splitlines() if line.startswith('data:')]
    events = [json.loads(frame) for frame in frames if frame != '[DONE]']
    text = ''.join(event.get('content', '') for event in events)
    async with replay.sessions() as db:
        turn = await db.get(ChatTurn, turn_id)
        diag = json.loads(turn.context_diagnostics) if turn and turn.context_diagnostics else {}
    return events, text, diag


async def _submit_card(replay, answer_text: str):
    async with replay.sessions.begin() as db:
        created = await create_submittable_question_set(
            db,
            1,
            replay.conversation_id,
            title='最短路停止条件随堂测',
            questions=[
                QuestionPromptV2(
                    id=1,
                    text='按非负边权单终点 Dijkstra 算法，从 S 到 T 应该在哪一步停止？',
                    format='single_choice',
                    options=['第一次给 T 标上 9', '所有路口都确定后', '取出 T 作为当前最小未确定点时'],
                    binding=QuestionItemBinding(kind='free_ai'),
                )
            ],
        )
    req = SubmitQuestionSetRequest(
        conversation_id=replay.conversation_id,
        message_id=created['message_id'],
        block_id=created['block_id'],
        version=2,
        items=[
            QuestionSetItemSubmission(
                question_id=1,
                attempt_id=str(uuid4()),
                answer_text=answer_text,
            )
        ],
    )

    def review(context):
        context['teaching_move'] = 'transfer'
        return f'已收到你的选择「{answer_text}」，注意区分首次发现与出队确定。'

    async with replay.sessions() as db:
        result = await submit_question_set_answers(db, 1, req, feedback_generator=review)
        await db.commit()
        return created, result['results'][0]['learning_event_id']


@pytest.mark.asyncio
async def test_no_quiz_help_request_still_receives_exact_submitted_answer_and_swaps_by_student(replay, monkeypatch):
    """When learner says '别再考我，直接讲我选的那项', allow_questions=0 yet exact submitted answer reaches model."""
    await chapter(replay, 'guided')
    _, event_a_id = await _submit_card(replay, '第一次给 T 标上 9')
    async with replay.sessions() as db:
        direct_cc = await practice_coaching.classroom_continuation(db, 1, replay.conversation_id, review_only=True)
    assert '第一次给 T 标上 9' in direct_cc, f'direct_cc={direct_cc!r}'

    replay.model.text = '你选的是第一次给 T 标上 9，但后来还能经 B 缩到 7、经 A 缩到 5。'
    provider = replay.model.provider()
    captured_prompts: list[str] = []
    orig_chat_stream = provider.chat_stream

    async def spy_chat_stream(messages, system_prompt='', *args, **kwargs):
        captured_prompts.append(system_prompt)
        async for chunk in orig_chat_stream(messages, system_prompt, *args, **kwargs):
            yield chunk

    async def spy_create(**request):
        if request.get('messages'):
            captured_prompts.append(request['messages'][0].get('content', ''))
        return await replay.model.create(**request)

    provider.chat_stream = spy_chat_stream
    provider.client.chat.completions.create = spy_create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    monkeypatch.setattr(
        'app.ai.turn_runtime.plan_runtime_route',
        AsyncMock(return_value=SimpleNamespace(use_tools=True, auto_retrieve=False, source='test', attempts=1)),
    )

    _, text_a, diag_a = await _post_turn(replay, '刚才那题我没听懂，别再考我，直接讲我选的那项。')
    assert text_a == replay.model.text
    assert captured_prompts
    sys_prompt_a = captured_prompts[-1]
    assert '第一次给 T 标上 9' in sys_prompt_a, f"diag={diag_a.get('prompt_assembly')} prompt_tail={sys_prompt_a[-400:]}"
    assert '仅讲解不追问' in sys_prompt_a
    # No follow-up probing recommendation from MOVE_GUIDANCE ('transfer' -> '不同的实际场景')
    assert '不同的实际场景' not in sys_prompt_a
    assert diag_a['prompt_assembly']['allow_questions'] == 0

    # Student B submits a different option on a newer card -> prompt swaps cleanly
    captured_prompts.clear()
    await _submit_card(replay, '所有路口都确定后')
    _, _, diag_b = await _post_turn(
        replay,
        '刚才那题我没听懂，别再考我，直接讲我选的那项。',
        turn_id='00000000-0000-4000-8000-000000000002',
    )
    assert captured_prompts
    sys_prompt_b = captured_prompts[-1]
    assert '所有路口都确定后' in sys_prompt_b
    assert '第一次给 T 标上 9' not in sys_prompt_b
    assert diag_b['prompt_assembly']['allow_questions'] == 0

    # Pause move must NEVER inject prior classroom answer
    captured_prompts.clear()
    _, _, diag_pause = await _post_turn(replay, '先停一下，今天学到这吧。', turn_id='00000000-0000-4000-8000-000000000003')
    assert 'classroom_continuation' not in (diag_pause.get('prompt_assembly') or {}).get('included_fragments', [])
    if captured_prompts:
        assert '所有路口都确定后' not in captured_prompts[-1]

    # Revoked submission must not be returned in review_only mode either
    async with replay.sessions.begin() as db:
        ev = await db.get(LearningEvent, event_a_id)
        ev.event_data = {**ev.event_data, 'revoked': True}
    async with replay.sessions() as db:
        ctx = await practice_coaching.classroom_continuation(db, 1, replay.conversation_id, review_only=True)
        assert '第一次给 T 标上 9' not in ctx


def test_prime_choice_validation_catches_phrasing_variants_without_false_positives():
    action = QuestionAction(count=1, topic='质数', format='single_choice')
    # Phrasing variant from Report B with two primes (5 and 7) must be rejected
    with pytest.raises(ValueError, match='唯一解'):
        validate_question_values(
            {
                'title': '质数练习',
                'questions': [
                    {
                        'text': '下列数中，属于质数的是哪一个？',
                        'format': 'single_choice',
                        'options': ['4', '5', '7'],
                    }
                ],
            },
            action,
        )

    # Unique prime passes
    ok = validate_question_values(
        {
            'title': '质数练习',
            'questions': [
                {
                    'text': '下列数中，属于质数的是哪一个？',
                    'format': 'single_choice',
                    'options': ['4', '6', '7'],
                }
            ],
        },
        action,
    )
    assert len(ok['questions']) == 1

    # Negative phrasing ("不是质数") with two non-primes must be rejected
    with pytest.raises(ValueError, match='唯一解'):
        validate_question_values(
            {
                'title': '质数练习',
                'questions': [
                    {
                        'text': '下面哪一项不是质数？',
                        'format': 'single_choice',
                        'options': ['2', '4', '6'],
                    }
                ],
            },
            action,
        )

    # Extremal phrasing ("最大的质数") must NOT trigger a false positive
    extremal = validate_question_values(
        {
            'title': '质数练习',
            'questions': [
                {
                    'text': '下列哪个数是最大的质数？',
                    'format': 'single_choice',
                    'options': ['3', '5', '7'],
                }
            ],
        },
        action,
    )
    assert len(extremal['questions']) == 1


def test_shortest_path_choice_validation_rejects_tied_shortest_paths():
    action = QuestionAction(count=1, topic='最短路', format='single_choice')
    # Unique shortest path (S->A->T = 5, S->B->T = 7, S->T = 9) passes
    ok = validate_question_values(
        {
            'title': '校园导航最短路',
            'questions': [
                {
                    'text': '无向图各段耗时：S–A: 2，A–T: 3，S–B: 1，B–T: 6，S–T: 9，S–C: 12。从 S 到 T 哪条是最短路？',
                    'format': 'single_choice',
                    'options': ['S→A→T', 'S→B→T', 'S→T'],
                }
            ],
        },
        action,
    )
    assert len(ok['questions']) == 1

    # Tied shortest path (B–T changed to 4 -> S->A->T = 5 and S->B->T = 5) is rejected!
    with pytest.raises(ValueError, match='唯一解'):
        validate_question_values(
            {
                'title': '校园导航最短路',
                'questions': [
                    {
                        'text': '无向图各段耗时：S–A: 2，A–T: 3，S–B: 1，B–T: 4，S–T: 9，S–C: 12。从 S 到 T 哪条是最短路？',
                        'format': 'single_choice',
                        'options': ['S→A→T', 'S→B→T', 'S→T'],
                    }
                ],
            },
            action,
        )


@pytest.mark.asyncio
async def test_path_demo_early_stop_counterexample_verification():
    good_spec = {
        'v': 2,
        'scene': 'path',
        'nodes': ['S', 'A', 'B', 'C', 'T'],
        'edges': [['S', 'A', 2], ['A', 'T', 3], ['S', 'B', 1], ['B', 'T', 6], ['S', 'T', 9], ['S', 'C', 12]],
    }
    bad_spec = {
        'v': 2,
        'scene': 'path',
        'nodes': ['S', 'A', 'B', 'C', 'T'],
        'edges': [['S', 'A', 2], ['A', 'T', 3], ['S', 'B', 1], ['B', 'T', 6], ['S', 'T', 4], ['S', 'C', 12]],
    }

    assert path_refutes_early_stop(good_spec) is True
    assert path_refutes_early_stop(bad_spec) is False
    assert needs_early_stop_counterexample('给我看个动画，我想知道第一次发现终点为什么不能停。') is True
    # Learner-supplied explicit graph must not be blocked by counterexample filter
    assert needs_early_stop_counterexample('我有图 S-A:2, A-T:3, S-T:4，第一次发现终点为什么不能停？') is False

    import json

    async def feed(spec):
        yield f'说明文字\n```teach-demo\n{json.dumps(spec)}\n```\n'

    tail_bad = DemoTail('path', require_early_stop_counterexample=True)
    _ = [chunk async for chunk in tail_bad.extract(feed(bad_spec))]
    assert tail_bad.spec is None

    tail_good = DemoTail('path', require_early_stop_counterexample=True)
    _ = [chunk async for chunk in tail_good.extract(feed(good_spec))]
    assert tail_good.spec == good_spec
