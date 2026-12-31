"""PC-01–04/08/10: check effects at delivery, not just the selected enum."""
import json

import pytest

from app.routers import chat
from app.services.learning_intent import parse_turn_constraints
from app.services.prompt_intent_service import detect_implicit_prompt_modes
from app.services.question_action import generate_question_values, question_intent, validate_question_values
from test_cross_model_question_delivery import QUESTION, replay  # noqa: F401
from test_proactive_metacognition_compaction_transfer import transfer_data
from test_external_connector_migration import (  # noqa: F401
    isolated_database_url, migrated_database_url, migrated_database,
)


@pytest.mark.asyncio
@pytest.mark.parametrize('message', [
    '先停一下，刚才这一步为什么能约分？', '暂停键为什么不起作用？',
    '先停一下，帮我总结成三条再结束。', 'Pause the animation and explain the last line.',
])
async def test_conversation_is_not_a_stop_command(replay, message):
    replay.model.text = '先回到你刚才看到的那一步。'
    _, reply = await replay.send(message)
    assert replay.model.calls == 1 and reply['content'] == replay.model.text


@pytest.mark.parametrize('message', ['今天就到这里吧。', '先停一下', '累了，先休息一下', 'Stop here.'])
def test_bare_stops_still_pause(message):
    assert parse_turn_constraints(message).intent == 'stop'


def test_pause_with_recap_finishes_only_after_reply():
    recap = parse_turn_constraints('先总结成三条再结束')
    assert recap.intent != 'stop' and 'end_lesson' in recap.reason_codes and not recap.allow_questions
    assert 'end_lesson' in parse_turn_constraints('先帮我回顾要点，再结束。').reason_codes
    assert 'end_lesson' not in parse_turn_constraints('明天总结，再结束。').reason_codes
    assert 'end_lesson' not in parse_turn_constraints('帮我翻译“今天到这里”').reason_codes
    assert 'end_lesson' not in parse_turn_constraints('暂停键为什么不起作用？').reason_codes
    assert parse_turn_constraints('先停一下，明天怎么安排？').intent != 'stop'


@pytest.mark.parametrize('message', ['费曼是谁？', '苏格拉底为什么被处死？', '今天别考我，我只想听讲',
                                     '请翻译“考考我”', 'Who was Feynman?'])
def test_mentions_and_refusals_do_not_start_or_carry_a_method(message):
    assert not detect_implicit_prompt_modes(message)
    assert not detect_implicit_prompt_modes('还有呢', recent_user_messages=[message])


@pytest.mark.asyncio
async def test_negative_feedback_is_not_an_understanding_signal():
    from app.services.memory_service import detect_progress_feedback
    assert await detect_progress_feedback('我选B', '❌ 不正确。正确答案是 A。', None) is None
    assert await detect_progress_feedback('我确实没懂', '我们换个思路。', None) is None
    assert (await detect_progress_feedback('我选B', '✅ 正确。', None))['feedback_type'] == 'understanding'


@pytest.mark.asyncio
@pytest.mark.parametrize('message,kind', [('今天的任务：复习向量', 'add_daily_plan_items'),
                                          ('可以帮我把“复习向量”放进明天的待办吗？', 'add_daily_plan_items'),
                                          ('创建任务：复习向量', 'create_goal_tasks')])
async def test_explicit_plan_commands_need_one_confirmation_even_without_tools(replay, monkeypatch, message, kind):
    from datetime import timedelta
    from unittest.mock import AsyncMock
    from sqlalchemy import select
    from app.models.goal import Task
    from app.models.daily_plan import DailyPlan
    from app.services.user_today import user_today

    async with replay.sessions() as db:
        today = await user_today(db, 1)
    target_date = (today + timedelta(days=1) if '明天' in message else today).isoformat()
    tool_args = (
        {'date': target_date, 'items': [{'title': '复习向量', 'planned_date': target_date}]}
        if kind == 'add_daily_plan_items'
        else {'goal_title': '线性代数', 'tasks': [{'title': '复习向量'}]}
    )

    replay.model.native = ()
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        declared = {t['function']['name'] for t in body.get('tools') or []}
        has_tool_call = any(c.get('_called') for c in calls)
        if kind not in declared and len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'id': 'load-plan-1', 'type': 'function', 'function': {
                'name': 'load_tools', 'arguments': json.dumps({'names': [kind]}),
            }}]}
        elif not has_tool_call:
            calls[-1]['_called'] = True
            delta = {'tool_calls': [{'index': 0, 'id': 'draft-plan-1', 'type': 'function', 'function': {
                'name': kind, 'arguments': json.dumps(tool_args, ensure_ascii=False),
            }}]}
        else:
            delta = {'content': '已为你准备待确认草案，请确认后再写入。'}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    events, reply = await replay.send(message)
    draft, = [e['draft'] for e in events if e.get('type') == 'draft_created']
    assert draft['intent'] == kind and draft['status'] == 'pending' and '确认' in reply['content']
    assert (draft['payload'].get('items') or draft['payload'].get('tasks'))[0]['title'] == '复习向量'
    if '明天' in message:
        assert draft['payload']['date'] == draft['payload']['items'][0]['planned_date'] == target_date
    calls_before = len(calls)
    assert calls_before >= 2
    _, restored = await replay.send(message)
    assert len(calls) == calls_before
    assert [d['id'] for d in restored['drafts']] == [draft['id']]
    async with replay.sessions() as db:
        assert not await db.scalar(select(Task.id)) and not await db.scalar(select(DailyPlan.id))


@pytest.mark.asyncio
async def test_plain_roadmap_request_previews_only_the_intended_stage(replay, monkeypatch):
    from unittest.mock import AsyncMock
    from app.models.goal import Goal
    from app.services.roadmap_canvas_service import import_canvas, pending_canvas
    from app.services.roadmap_version_service import confirm_draft, current_view
    from test_roadmap_action import OUTLINE

    async with replay.sessions.begin() as db:
        db.add(Goal(id=20, user_id=1, title='向量'))
        await db.flush()
        draft = await import_canvas(db, 1, 20, OUTLINE)
        active = await confirm_draft(db, 1, draft['id'], expected_revision=draft['revision'],
                                     preview_hash=draft['preview_hash'], auto_shift_unlocked=False)
        stage2_key = (await current_view(db, 1, goal_id=20))['stages'][1]['key']

    replay.model.native = ()
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        declared = {t['function']['name'] for t in body.get('tools') or []}
        if 'prepare_roadmap_changes' not in declared and len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'id': 'load-rm-1', 'type': 'function', 'function': {
                'name': 'load_tools', 'arguments': json.dumps({'names': ['prepare_roadmap_changes']}),
            }}]}
        elif not any(c.get('_edited') for c in calls):
            calls[-1]['_edited'] = True
            delta = {'tool_calls': [{'index': 0, 'id': 'edit-rm-1', 'type': 'function', 'function': {
                'name': 'prepare_roadmap_changes',
                'arguments': json.dumps({
                    'goal_id': 20,
                    'expected_active_version_id': active['id'],
                    'operations': [{'action': 'stage_edit', 'stage_key': stage2_key, 'title': '空间变换'}],
                }, ensure_ascii=False),
            }}]}
        else:
            delta = {'content': '已为你生成第二阶段改名草案，请预览确认。'}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    events, reply = await replay.send('可以把第二阶段改名为“空间变换”吗？')
    assert len(calls) >= 2 and reply['roadmap_preview_path']
    assert sum(e.get('type') == 'roadmap_draft_ready' for e in events) == 1
    async with replay.sessions() as db:
        pending = await pending_canvas(db, 1, 20)
        assert pending['route']['stages'][1]['title'] == '空间变换'
        assert pending['route']['stages'][0]['title'] == '预备'
        current = await current_view(db, 1, goal_id=20)
        assert current['active_version']['id'] == active['id']
        assert current['stages'][1]['title'] == '进阶'


@pytest.mark.asyncio
@pytest.mark.parametrize('skill', [None, 'roadmap'])
async def test_alternatives_stay_in_discussion_without_edit_authority(replay, skill):
    from app.services.tool_registry import coach_tools_for_skill

    replay.model.native = ()
    provider = chat.AIProviderFactory.create_provider.return_value
    declared = []

    async def capture(**body):
        declared.extend(tool['function']['name'] for tool in body.get('tools', []))
        return await replay.model.create(**body)

    provider.client.chat.completions.create = capture
    replay.model.text = '如果后面的练习还依赖它，建议先后移。'
    _, reply = await replay.send('路线第二阶段应该删掉还是后移？', skill_id=skill)
    assert reply['content'] == replay.model.text and not reply.get('roadmap_preview_path')
    assert 'get_learning_roadmap' in declared and 'prepare_roadmap_changes' in declared
    custom_tools = coach_tools_for_skill({'id': 'custom_roadmap', 'source': 'custom'}, message='把第二阶段改名')
    assert 'prepare_roadmap_changes' not in custom_tools
    assert all(spec.risk_level == 'read_only' for spec in custom_tools.values())


@pytest.mark.asyncio
async def test_hint_only_reaches_the_actual_request(replay):
    provider = chat.AIProviderFactory.create_provider.return_value
    requests = []

    async def capture(**kwargs):
        requests.append(kwargs)
        yield '只对照一下分子分母中相同的因子。'

    provider.chat_stream = capture
    await replay.send('我十分钟后要走，别直接告诉我答案，只给一点提示。')
    prompt = requests[0]['system_prompt']
    assert '直接给出清晰' not in prompt and '只给' in prompt and '提示' in prompt
    assert parse_turn_constraints('我十分钟后要走，接着学').available_minutes == 10
    assert parse_turn_constraints('I have to leave in 10 minutes.').available_minutes == 10
    assert parse_turn_constraints('我只有一个小时，接着学').available_minutes == 60
    assert parse_turn_constraints('不要直接告诉我答案，改成直接给我答案').direct_style


def test_teaching_preferences_are_distinct_from_hard_constraints():
    from app.services.context_builder import ContextBuilder
    for context in ('第一次学导数，不懂偏导', '已会链式法则，卡在隐藏层', '在排查梯度消失'):
        parts = chat._ChatPromptParts(message='什么是反向传播？', session_state_view=context, has_session_focus=True)
        prompt, _, diag = chat.assemble_chat_prompt_with_budget(parts=parts, context_builder=ContextBuilder(),
            provider=None, current_message={'role': 'user', 'content': parts.message}, token_budget_override=4000)
        assert context in prompt and '不另举例' not in prompt and not diag['degraded_to_safe_fallback']
    for minutes in (10, 11):
        text = f'我只有{minutes}分钟，解释微分的实际含义'
        assert not chat._lesson_turn_policy(text, chat._ChatPromptParts(message=text))['allow_questions']
    assert parse_turn_constraints('这是一段十分钟的视频').available_minutes is None
    assert parse_turn_constraints('不要直接告诉我答案，先让我试试').hint_only
    assert not parse_turn_constraints('直接告诉我答案').hint_only


def test_revised_speaker_time_is_shared_but_cannot_raise_an_explicit_cap():
    from app.services.learning_intent import parse_available_minutes, parse_turn_intent
    message = '我只有两分钟，不对，我还有十五分钟。这是个二十分钟的视频。'
    assert parse_available_minutes(message) == parse_turn_constraints(message).available_minutes == 15
    assert parse_turn_intent(message, explicit_minutes=8).available_minutes == 8


@pytest.mark.parametrize('message', ['给我出三道单选题，不，改成两道判断题',
                                     '出三道单选，不，改成两道判断',
                                     'Give me 3 MCQs, actually make it 2 true/false questions.'])
def test_revised_card_replaces_only_the_superseded_request(message):
    question, blocked, _ = question_intent(message)
    assert not blocked and question and not question.error
    assert (question.format, question.count) == ('boolean', 2)


@pytest.mark.parametrize('message', ['给我出两道单选题，算了，只讲解吧。', '先讲讲这个，别出题。',
                                     '不要再给我出两道单选题', '先解释概念不要再出题'])
def test_cancelled_practice_does_not_offer_a_card(message):
    assert question_intent(message) == (None, True, False)


@pytest.mark.asyncio
@pytest.mark.parametrize('broken', [False, True])
async def test_explain_before_practice_order_persistence_and_replay(replay, monkeypatch, broken):
    from unittest.mock import AsyncMock

    message = '先讲一下质数，再给我出一道单选题。'
    explanation = '质数是恰好有两个正因数的正整数。'
    replay.model.native = ()
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        declared = {t['function']['name'] for t in body.get('tools') or []}
        if 'present_question_set' not in declared and len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'id': 'load-q-1', 'type': 'function', 'function': {
                'name': 'load_tools', 'arguments': json.dumps({'names': ['present_question_set']}),
            }}]}
        elif not any(c.get('_called_q') for c in calls):
            calls[-1]['_called_q'] = True
            payload = (
                {'questions': [{'text': '下列哪个数是质数？', 'format': 'single_choice', 'options': ['4']}]}
                if broken else {'questions': [QUESTION]}
            )
            delta = {'tool_calls': [{'index': 0, 'id': 'call-q-1', 'type': 'function', 'function': {
                'name': 'present_question_set', 'arguments': json.dumps(payload, ensure_ascii=False),
            }}]}
        else:
            suffix = '\n本次题卡未生成，请直接回复你的想法。' if broken else '\n请在题卡上作答。'
            delta = {'content': explanation + suffix}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    events, reply = await replay.send(message)
    assert reply['content'].startswith(explanation) and len(calls) >= 2
    if broken:
        assert not reply.get('ui_blocks') and '未生成' in reply['content']
    else:
        card, = reply['ui_blocks']
        assert card['questions'][0]['text'] == QUESTION['text']
        assert any(e.get('type') == 'ui_block_created' and e['block_id'] == card['block_id'] for e in events)
    n = len(calls)
    _, saved = await replay.send(message)
    assert len(calls) == n and saved.get('ui_blocks') == reply.get('ui_blocks') and saved['content'] == reply['content']


@pytest.mark.asyncio
async def test_transfer_question_needs_a_task_not_just_a_subject_label():
    from test_question_action import TextModel
    request = '给我出一道关于勾股定理的简答题'
    q, _, _ = question_intent(request)
    task = '直角三角形的两条直角边分别是 3 和 4，求斜边长并说明依据。'
    item = {'format': 'free_text', 'text': task, 'options': []}
    def model(cue):
        target = {'cue': cue, 'objective': '运用勾股定理中直角边与斜边的平方关系'}
        return TextModel(json.dumps({'questions': [dict(item, application=target)]}))
    card = await generate_question_values(model('两条直角边'), action=q, message=request, context='', max_attempts=1)
    assert card['questions'] == [item] and '勾股定理' not in str(card)
    with pytest.raises(ValueError):
        await generate_question_values(model('两条平行线'), action=q, message=request, context='', max_attempts=1)
    with pytest.raises(ValueError):
        validate_question_values({'questions': [dict(item, text='勾股定理这个词有几个汉字？')]}, q)


@pytest.mark.asyncio
async def test_scoped_transfer_uses_confirmed_bank_link_without_naming_method(replay):
    from app.models.concept import Concept, ConceptLink
    from app.models.question import Question
    from app.services.question_action import local_question_values
    from test_cross_model_question_delivery import bind_chapter
    await bind_chapter(replay)
    async with replay.sessions.begin() as db:
        q = Question(user_id=1, chapter_id=18, content='直角三角形两直角边分别为3和4，求斜边长。',
                     question_type='short_answer', answer='5')
        c = Concept(user_id=1, name='勾股定理', name_normalized='勾股定理', review_status='confirmed')
        db.add_all([q, c])
        await db.flush()
        db.add(ConceptLink(user_id=1, concept_id=c.id, target_type='question', target_id=q.id, link_type='tests'))
    request = '请给我一道关于勾股定理的简答题。'
    action_q, blocked, _ = question_intent(request)
    assert not blocked and action_q and not action_q.error
    async with replay.sessions() as db:
        values = await local_question_values(
            db, user_id=1, conversation_id=replay.conversation_id,
            action=action_q, message=request, material_ids=[17], task_id=None,
        )
    assert values and values['questions'][0]['text'] == q.content
    replay.model.text = q.content
    _, reply = await replay.send(request)
    assert replay.model.calls == 1 and reply['content'] == q.content


@pytest.mark.asyncio
async def test_interactive_card_skill_replaces_hardcoded_scenes_across_any_domain(replay):
    """Any subject (e.g. finance, probability, calculus) gets load_skill(interactive_card) without fixed scene lock-in."""
    replay.model.native = ()
    provider = chat.AIProviderFactory.create_provider.return_value
    captured_tools = []
    captured_prompts = []

    async def capture(**body):
        captured_tools.append([tool['function'] for tool in body.get('tools', [])])
        sys_msg = next((m.get('content', '') for m in body.get('messages', []) if m.get('role') == 'system'), '')
        captured_prompts.append(sys_msg)
        return await replay.model.create(**body)

    provider.client.chat.completions.create = capture
    replay.model.text = '毛利润 = 收入 - 直接成本；净利润进一步扣除经营费用与税费。'
    _, reply = await replay.send('给我讲一下毛利率、利润、净利润、毛利的区别')
    assert reply['content'] == replay.model.text
    tool_names = [t['name'] for t in captured_tools[0]]
    assert len(tool_names) <= 10
    assert 'load_skill' in tool_names
    load_skill_desc = next(t['description'] for t in captured_tools[0] if t['name'] == 'load_skill')
    assert 'interactive_card' in load_skill_desc
    assert 'interactive_card' in captured_prompts[0]


@pytest.mark.asyncio
async def test_no_visual_preference_suppresses_interactive_card_skill(replay):
    from app.services.chat_tool_dispatch import lesson_tools
    from app.services.tool_registry import coach_tools_for_skill

    replay.model.native = ()
    provider = chat.AIProviderFactory.create_provider.return_value
    captured_tools = []

    async def capture(**body):
        captured_tools.append([tool['function'] for tool in body.get('tools', [])])
        return await replay.model.create(**body)

    provider.client.chat.completions.create = capture
    replay.model.text = '只用文字解释：毛利只扣直接成本，净利扣全部费用。'
    _, reply = await replay.send('不要图，纯文字解释一下毛利和净利润的区别')
    load_skill = next((t for t in captured_tools[0] if t['name'] == 'load_skill'), None)
    # No prose-regex skill stripping: Coach AI retains load_skill and obeys plain-text preference directly.
    assert load_skill is not None and 'interactive_card' in load_skill['description']
    assert reply['content'] == replay.model.text and not reply.get('ui_blocks')
    # Only formal server-bound independent retest locks down skills/tools.
    assert lesson_tools(coach_tools_for_skill(None), {'teaching_move': 'independent_check', 'allow_questions': 0}) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize('message', [
    '我只有两分钟，帮我画图解释条件概率',
    '我不想看正方体，给我演示一下抛物线的切线怎么变',
    '为什么 y=x² 在原点附近越来越平？用动画演示一下',
])
async def test_media_choice_is_about_the_question_not_time_or_exclusions(replay, message):
    from app.services.teaching_demo import PROMPTS
    replay.client.headers['X-Mnemox-Teaching-Demo'] = '2'
    provider = chat.AIProviderFactory.create_provider.return_value
    prompts = []

    async def capture(**kwargs):
        prompts.append(kwargs['system_prompt'])
        yield '观察变化。'

    provider.chat_stream = capture
    await replay.send(message)
    assert [k for k, value in PROMPTS.items() if value in prompts[0]] == []
    assert 'mermaid' in prompts[0].lower() or 'visual-html' in prompts[0]


@pytest.mark.asyncio
async def test_different_archetypes_require_verification_and_reusable_evidence(migrated_database):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.models.concept import Concept
    from app.models.user import User
    from app.services.cross_domain_transfer_service import find_cross_domain_transfer_bridges
    from app.utils.utc import utc_now_db

    factory = async_sessionmaker(migrated_database, expire_on_commit=False)
    async with factory.begin() as db:
        learner = User(username='transfer', email='transfer@example.test', hashed_password='no-login')
        db.add(learner)
    env = SimpleNamespace(factory=factory, owner=learner.id, now=utc_now_db())
    a, b = await transfer_data(env)
    async with env.factory() as db:
        old, new = await db.get(Concept, a), await db.get(Concept, b)
        old.name, old.domain_tag, old.structural_archetype = '机会成本', '经济学', 'resource_tradeoff'
        old.description = old.mechanism_abstract = '有限资源投入一个选项，会放弃其他选项的收益。'
        new.name, new.domain_tag, new.structural_archetype = '架构选型', '计算机', 'bottleneck_compression'
        new.description = new.mechanism_abstract = '有限资源优先分配给一个瓶颈，会放弃其他选项带来的收益。'
        await db.commit()
        provider = AsyncMock()
        provider.chat.return_value = json.dumps({'is_isomorphic': True, 'confidence': 0.85,
            'shared_mechanism': '有限资源下必须在互斥的选项之间进行取舍。',
            'key_difference': '架构的瓶颈可随负载改变，不能直接套用经济收益的单位。'})
        opts = dict(user_id=env.owner, message='解释一下架构选型', now=env.now)
        assert not await find_cross_domain_transfer_bridges(db, **opts, persist_edges=False)
        result = await find_cross_domain_transfer_bridges(db, **opts, allow_llm=True, provider=provider)
        await db.commit()
        assert provider.chat.await_count == 1 and result and not result[0]['grants_mastery']
        assert await find_cross_domain_transfer_bridges(db, **opts, persist_edges=False)
        assert not await find_cross_domain_transfer_bridges(db, env.owner, message='不要类比，讲架构选型')
        new = await db.get(Concept, b)
        new.mechanism_abstract = '新的机制和原先的认知完全无关'
        await db.flush()
        assert not await find_cross_domain_transfer_bridges(db, **opts, persist_edges=False)
        new.mechanism_abstract = '有限资源投入一个瓶颈，其他选项的收益就会损失。'
        await db.commit()
        # A correction to the old skill during verification must win over a late answer.
        async def revoke(*args, **kwargs):
            from sqlalchemy import delete
            from app.models.learner_model import UserConceptState
            async with env.factory.begin() as other:
                await other.execute(delete(UserConceptState).where(UserConceptState.concept_id == a))
            return provider.chat.return_value
        provider.chat.side_effect = revoke
        assert not await find_cross_domain_transfer_bridges(db, **opts, allow_llm=True, provider=provider,
                                                             release_db_during_llm=True)
        assert provider.chat.await_count == 2
