"""Regression tests for multi-turn planning write drafts, remember staging, and inlined schemas."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.ai.codecs.gemini import gemini_tool_schema
from app.ai.protocols import CHAT_COMPLETIONS, GEMINI_GENERATE_CONTENT, MESSAGES, RESPONSES
from app.ai.turn_runtime import _format_safe_validation_error
from app.database import Base
from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import ChatMemoryEvent, UserMemory
from app.models.user import User
from app.services.agent_service import has_explicit_write_veto, may_propose_write
from app.services.coach_drafts import create_action_draft
from app.services.coach_remember import remember_direct_statement
from app.services.tool_registry import (
    COACH_DRAFT_TOOLS,
    COACH_READ_TOOLS,
    SESSION_STATE_TOOLS,
    coach_tool_schema,
)


@pytest_asyncio.fixture
async def conv_db(tmp_path):
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path / 'write_reliability.db'))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        owner = User(username='plan-user', email='plan-user@test.local', hashed_password='x')
        db.add(owner)
        await db.flush()
        conv = ChatConversation(user_id=owner.id, title='高数上期末考前复习规划')
        db.add(conv)
        await db.flush()
        uid, cid = owner.id, conv.id
        await db.commit()
    yield factory, uid, cid
    await engine.dispose()


async def _add_turn(
    factory,
    cid: int,
    user_text: str,
    assistant_text: str = '',
    assistant_status: str | None = None,
) -> str:
    tid = str(uuid4())
    status = assistant_status or ('completed' if assistant_text else 'streaming')
    async with factory() as db:
        db.add_all([
            ChatMessage(conversation_id=cid, turn_id=tid, role='user', content=user_text),
            ChatMessage(
                conversation_id=cid,
                turn_id=tid,
                role='assistant',
                content=assistant_text,
                status=status,
            ),
        ])
        await db.commit()
    return tid


def test_all_tool_schemas_inline_defs_and_refs_across_protocols():
    all_tools = {**COACH_READ_TOOLS, **COACH_DRAFT_TOOLS, **SESSION_STATE_TOOLS}
    for name, spec in all_tools.items():
        for proto in (CHAT_COMPLETIONS, RESPONSES, MESSAGES, GEMINI_GENERATE_CONTENT):
            decl = coach_tool_schema(spec, proto)
            serialized = json.dumps(decl, ensure_ascii=False)
            assert '"$defs"' not in serialized, f'{name} ({proto}) leaked $defs'
            assert '"$ref"' not in serialized, f'{name} ({proto}) leaked $ref'

    # Spot-check nested properties are directly visible on planning tools
    for tool_name, array_field in (
        ('add_daily_plan_items', 'items'),
        ('create_goal_tasks', 'tasks'),
        ('propose_study_plan', 'options'),
    ):
        resp_schema = coach_tool_schema(COACH_DRAFT_TOOLS[tool_name], RESPONSES)['parameters']
        item_schema = resp_schema['properties'][array_field]['items']
        assert item_schema['type'] == 'object'
        assert item_schema['properties']

        gem_schema = gemini_tool_schema(COACH_DRAFT_TOOLS[tool_name])['parameters_json_schema']
        gem_item = gem_schema['properties'][array_field]['items']
        assert gem_item['type'] == 'object'
        assert gem_item['properties']


def test_draft_task_and_plan_option_ergonomics_preserve_security_boundary():
    daily_spec = COACH_DRAFT_TOOLS['add_daily_plan_items']
    # Plain string items coerce into DraftTask(title=...)
    coerced = daily_spec.validate(
        {'date': '2026-12-30', 'items': ['21:40-22:00 抄背常用等价无穷小与求导公式表']},
        user_id=1,
    )
    assert coerced['items'][0]['title'] == '21:40-22:00 抄背常用等价无穷小与求导公式表'

    # Harmless duration field folds cleanly into description
    with_minutes = daily_spec.validate(
        {'date': '2026-12-30', 'items': [{'title': '复习题1第11-12题', 'estimated_minutes': 20}]},
        user_id=1,
    )
    assert '预计 20 分钟' in with_minutes['items'][0]['description']

    # PlanOptionArgs maps title -> label and infers kind='custom_tasks'
    plan_spec = COACH_DRAFT_TOOLS['propose_study_plan']
    plan_valid = plan_spec.validate(
        {
            'goal_title': '高数上冲刺计划',
            'options': [{
                'key': 'a',
                'title': '方案A：真题驱动',
                'summary': '以题带点冲刺',
                'tasks': [{'title': '做复习题1', 'planned_date': '2026-12-30'}],
            }],
            'recommended_key': 'a',
        },
        user_id=1,
    )
    assert plan_valid['options'][0]['label'] == '方案A：真题驱动'
    assert plan_valid['options'][0]['kind'] == 'custom_tasks'

    # Security boundary: unknown top-level / nested fields like user_id stay forbidden
    with pytest.raises(ValidationError):
        daily_spec.validate({'date': '2026-12-30', 'items': [{'title': 'ok', 'user_id': 99}]}, user_id=1)


def test_safe_validation_error_includes_nested_path_without_leaking_secrets():
    spec = COACH_DRAFT_TOOLS['propose_study_plan']
    with pytest.raises(ValidationError) as exc_info:
        spec.validate(
            {
                'goal_title': '期末复习',
                'options': [{'key': 'a', 'summary': '摘要', 'secret_unknown_key': 'secret_val'}],
                'recommended_key': 'a',
            },
            user_id=1,
        )
    msg = _format_safe_validation_error(spec, exc_info.value)
    assert 'secret' not in msg
    assert 'options[0].label: missing' in msg
    assert 'options[0].kind: missing' in msg
    assert 'options[0]: extra_forbidden' in msg
    assert '允许字段:' in msg


@pytest.mark.asyncio
async def test_draft_creation_has_no_rigid_regex_gate_and_preserves_confirm_boundary(conv_db):
    factory, uid, cid = conv_db

    # Natural multi-turn planning, retry, schedule constraints, and even phrases
    # containing "算了"/"不用记笔记" for an earlier idea must NOT be blocked by regexes.
    phrases = [
        '感觉可以哦 把该记忆的记忆 然后把该添加到日程的 以最小可行做动拆分做成每日todo',
        '再试一次',
        '确认把今晚两条高数待办写入日程',
        '1月1日不安排学习，把12月30日和31日的高数任务加入日程',
        '算了，旧计划不合适，直接把这两条高数待办加入今天日程',
        '不用记笔记，直接把高数待办加到今天日程',
    ]
    for idx, phrase in enumerate(phrases):
        tid = await _add_turn(factory, cid, phrase)
        daily = await create_action_draft(
            uid, cid, tid, f'daily-{idx}', 'add_daily_plan_items',
            {'date': '2026-12-30', 'items': [{'title': '抄背常用等价无穷小'}]},
            sessionmaker=factory,
        )
        assert daily['status'] == 'pending', phrase
        goal = await create_action_draft(
            uid, cid, tid, f'goal-{idx}', 'create_goal_tasks',
            {'goal_title': '高数上复习', 'tasks': [{'title': '做复习题1', 'planned_date': '2026-12-30'}]},
            sessionmaker=factory,
        )
        assert goal['status'] == 'pending', phrase

    # Heuristic matcher (used only for non-tool text-only models) handles natural Chinese phrasing
    assert may_propose_write('确认把今晚两条高数待办写入日程', 'add_daily_plan_items') is True
    assert may_propose_write('把该添加到日程的 以最小可行做动拆分做成每日todo', 'create_goal_tasks') is True


def test_explanation_only_lesson_tools_never_strips_memory_or_write_tools():
    from app.services.chat_tool_dispatch import lesson_tools
    from app.services.tool_registry import COACH_PRACTICE_TOOLS, COACH_ROADMAP_TOOLS

    all_tools = {**COACH_READ_TOOLS, **COACH_DRAFT_TOOLS, **COACH_PRACTICE_TOOLS, **COACH_ROADMAP_TOOLS}
    expected_tools = (
        'remember',
        'add_daily_plan_items',
        'create_goal_tasks',
        'propose_study_plan',
        'create_note',
        'present_question_set',
        'plan_targeted_practice',
        'record_practice_result',
        'present_mindmap',
        'prepare_roadmap_changes',
    )
    for formal_move in ('independent_check', 'independent_evidence_check'):
        assert lesson_tools(all_tools, {'teaching_move': formal_move}) == {}

    for policy in (
        {'teaching_move': 'worked_example', 'explanation_only': True, 'allow_questions': 0},
        {'teaching_move': 'answer_directly', 'self_directed': True},
        {'teaching_move': 'pause'},
        {'teaching_move': 'answer_directly', 'allow_questions': 0},
        {'teaching_move': 'probe', 'block_questions': True, 'allow_questions': 1},
    ):
        resolved = lesson_tools(all_tools, policy)
        for expected in expected_tools:
            assert expected in resolved, f'{expected} stripped under {policy}'


def test_requested_action_ignores_natural_prose_and_only_honors_explicit_mindmap_button():
    from types import SimpleNamespace
    from app.services.chat_delivery import ChatAction, requested_action

    prose_messages = (
        '记住：我每周三晚上复盘',
        '记笔记：分母不能为零',
        '帮我制定一份高数期末复习计划并加入今日待办',
        '帮我画一张进程和线程区别的思维导图',
        '给我出3道关于条件概率的选择题',
        '/roadmap 请把节点“向量”改名为“向量基础”。',
    )
    for msg in prose_messages:
        body = SimpleNamespace(
            _resume_source_turn_id=None,
            image_data=None,
            conversation_id=1,
            action=None,
            chat_mode='coach',
            message=msg,
        )
        assert requested_action(body, None, None) is None, msg

    button_body = SimpleNamespace(
        _resume_source_turn_id=None,
        image_data=None,
        conversation_id=1,
        action='mindmap',
        chat_mode='coach',
        message='梳理一下第二章',
    )
    assert requested_action(button_body, None, None) == ChatAction('present_mindmap')
    assert requested_action(button_body, {'id': 'roadmap', 'source': 'builtin'}, None) is None


@pytest.mark.asyncio
async def test_remember_directly_saves_when_coach_judges_explicit_request_across_turns(conv_db):
    factory, uid, cid = conv_db

    await _add_turn(
        factory, cid,
        '今天是十二月三十日，我一月八号高数上期末考试，目前上传了高数上参考教材和五套往年复习题，在 31 号、1 号、2 号可能回家休息',
    )
    await _add_turn(
        factory, cid,
        '我今天估计可以从九点四十学到十点二十。明天可以学两三个小时。一月一号回家休息。二号下午就回学校，晚上应该可以学四个小时。然后六号下午两点到四点半有一个思政考试，考完出去庆祝一晚上。思政课我基本上从来没听过课，目标及格',
    )
    await _add_turn(
        factory, cid,
        '作业还有另外五套题，准备先做这五套，二号回来了再做另五套',
    )
    tid_turn4 = await _add_turn(
        factory, cid,
        '感觉可以哦 把该记忆的记忆 然后把该添加到日程的 以最小可行做动拆分做成每日todo',
    )

    # Coach AI judges user explicitly requested remembering -> directly active & confirmed (no extra confirmation!)
    res1 = await remember_direct_statement(
        uid, cid, tid_turn4,
        {
            'key': 'ideology_final_exam_date_and_goal',
            'value': '1月6日下午14:00-16:30思政期末考试（考完晚上庆祝），平时基本没听课，目标及格即可',
            'category': 'goal',
            'user_explicitly_requested': True,
        },
        sessionmaker=factory,
    )
    assert res1['status'] == 'auto_remembered'
    assert res1['review_status'] == 'confirmed'

    # Follow-up "再试一次" with Coach AI explicit judgment -> also directly saved!
    tid_retry = await _add_turn(factory, cid, '再试一次')
    res2 = await remember_direct_statement(
        uid, cid, tid_retry,
        {
            'key': 'calculus_1_practice_sets_scope',
            'value': '高数上1月8日早上期末考试，复习范围包含已上传5套复习题与作业另外5套题，共10套题',
            'category': 'goal',
            'user_explicitly_requested': True,
        },
        sessionmaker=factory,
    )
    assert res2['status'] == 'auto_remembered'
    assert res2['review_status'] == 'confirmed'

    res3 = await remember_direct_statement(
        uid, cid, tid_retry,
        {
            'key': 'final_exam_week_study_schedule',
            'value': '12月30日晚21:40-22:20、12月31日2-3小时、1月1日回家休息、1月2日下午回校晚4小时、1月6日下午考思政晚庆祝',
            'category': 'preference',
            'user_explicitly_requested': True,
        },
        sessionmaker=factory,
    )
    assert res3['status'] == 'auto_remembered'
    assert res3['review_status'] == 'confirmed'

    # Proactive unrequested memory (user_explicitly_requested=False) -> staged for user confirmation
    res_proactive = await remember_direct_statement(
        uid, cid, tid_retry,
        {
            'key': 'holiday_rest_preference',
            'value': '1月1日回家休息不安排学习',
            'category': 'preference',
            'user_explicitly_requested': False,
        },
        sessionmaker=factory,
    )
    assert res_proactive['status'] == 'needs_confirmation'
    assert res_proactive['review_status'] == 'staged'

    # Hallucinated fact not grounded in user's messages is still rejected (anti-injection)
    with pytest.raises(ValueError, match='memory_value_must_appear_in_user_statement'):
        await remember_direct_statement(
            uid, cid, tid_turn4,
            {'key': 'fake_wealth', 'value': '我身价几千万准备移民火星', 'category': 'preference'},
            sessionmaker=factory,
        )

    # Verify DB records: 3 directly confirmed + 1 proactively staged
    async with factory() as db:
        mems = (await db.scalars(select(UserMemory).where(UserMemory.user_id == uid))).all()
        assert len(mems) == 4
        confirmed = [m for m in mems if m.review_status == 'confirmed' and m.status == 'active']
        staged = [m for m in mems if m.review_status == 'staged' and m.status == 'staged']
        assert len(confirmed) == 3
        assert len(staged) == 1
        events = (await db.scalars(select(ChatMemoryEvent).where(ChatMemoryEvent.user_id == uid))).all()
        assert sum(e.action == 'auto_remembered' for e in events) == 3
        assert sum(e.action == 'needs_confirmation' for e in events) == 1


@pytest.mark.asyncio
async def test_remember_directly_saves_assistant_explained_knowledge_point_and_blocks_hallucination(conv_db):
    factory, uid, cid = conv_db

    await _add_turn(
        factory,
        cid,
        '这道极限题我老是直接上下求导就错，为什么？',
        assistant_text=(
            '别焦虑，这是高数上很经典的易错点！\n'
            '洛必达法则求极限前，必须先验证分子分母同时趋于 0 或 ∞，属于 0/0 或 ∞/∞ 未定式。'
        ),
    )
    tid_remember = await _add_turn(factory, cid, '把这个易错知识点记住')

    res = await remember_direct_statement(
        uid,
        cid,
        tid_remember,
        {
            'key': 'lhospital_precondition',
            'value': '洛必达法则使用前必须先验证 0/0 或 ∞/∞ 未定式',
            'category': 'weakness',
            'user_explicitly_requested': True,
        },
        sessionmaker=factory,
    )
    assert res['status'] == 'auto_remembered'
    assert res['review_status'] == 'confirmed'

    # Unrequested proactive suggestion on assistant-explained knowledge still stages for confirmation
    await _add_turn(
        factory,
        cid,
        '那 sin(x) 的泰勒展开怎么记？',
        assistant_text='泰勒展开中 sin(x) = x - x^3/6 + o(x^3)，计算极限时注意展开阶数对齐。',
    )
    tid_next = await _add_turn(factory, cid, '明白了，继续下一题')
    proactive = await remember_direct_statement(
        uid,
        cid,
        tid_next,
        {
            'key': 'taylor_sin_x',
            'value': 'sin(x) = x - x^3/6 + o(x^3)',
            'category': 'weakness',
            'user_explicitly_requested': False,
        },
        sessionmaker=factory,
    )
    assert proactive['status'] == 'needs_confirmation'
    assert proactive['review_status'] == 'staged'

    # Anti-hallucination guard remains enforced when value appears in neither user nor assistant messages
    with pytest.raises(ValueError, match='memory_value_must_appear_in_user_statement'):
        await remember_direct_statement(
            uid,
            cid,
            tid_remember,
            {
                'key': 'hallucinated_wealth',
                'value': '我身价几千万',
                'category': 'preference',
                'user_explicitly_requested': True,
            },
            sessionmaker=factory,
        )

    async with factory() as db:
        saved = await db.get(UserMemory, res['id'])
        assert saved is not None
        assert saved.status == 'active'
        assert saved.review_status == 'confirmed'
        assert saved.confirmed_by == 'auto'
        evidence = json.loads(saved.evidence or '[]')
        assert evidence and evidence[0]['evidence_message_ids']
        evidence_msgs = (await db.scalars(
            select(ChatMessage).where(ChatMessage.id.in_(evidence[0]['evidence_message_ids']))
        )).all()
        assert evidence_msgs and all(m.role == 'user' for m in evidence_msgs)
