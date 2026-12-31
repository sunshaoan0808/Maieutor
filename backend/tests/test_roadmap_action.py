"""Explicit /roadmap requests on an isolated database, with text-only providers."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.goal import Goal, Task
from app.models.learning_roadmap import LearningRoadmapVersion
from app.models.user import User
from app.services import roadmap_action as action
from app.services.chat_skill_registry import BUILTIN_CHAT_SKILLS
from app.services.roadmap_canvas_service import edit_canvas, import_canvas, pending_canvas, save_canvas
from app.services.roadmap_version_service import confirm_draft, create_draft


SKILL = BUILTIN_CHAT_SKILLS['roadmap']
RENAME = '/roadmap 请把节点“向量”改名为“向量基础”。'
CRITERIA = '帮我把节点“向量”的验收标准改得更具体'
OUTLINE = '## 阶段一：预备\n- 向量\n- 复习\n## 阶段二：进阶\n- 复习\n- 线性变换'


@pytest.mark.parametrize('message', [
    RENAME, CRITERIA, '修改 A02 的验收规则', '在第一阶段新增一个“矩阵”节点',
    '请删除节点“复习”', '将“向量”移到第二阶段', '修改路线：把“向量”改为“向量基础”',
    'Please rename node "Vectors" to "Vector Basics".',
])
def test_only_selected_builtin_skill_intercepts_edits(message):
    assert action.is_roadmap_edit(message, SKILL)
    assert action.is_roadmap_edit(message, {'id': 'roadmap', 'source': 'builtin'})
    for skill in (None, {'id': 'roadmap', 'source': 'custom'}, BUILTIN_CHAT_SKILLS['plan']):
        assert not action.is_roadmap_edit(message, skill)


@pytest.mark.parametrize('message', [
    '/roadmap', '请帮我规划学习路线', '讨论一下是否要修改路线', '怎么删除节点“复习”？',
    '别删除节点“复习”', '假如把“复习”改名为“验收”', '请翻译“删除节点”', '讲解修改阶段的影响',
    '把节点“向量”改名为“向量基础”合适吗？', '修改节点的思路', '我想知道如何修改节点的验收标准',
    '把节点“向量”改名为“向量基础”这句话合适吗？', '把“修改A02验收规则”这句话改写得更清楚',
    '“修改 A02 的验收规则”', '`删除节点“复习”`', '> 删除节点“复习”', '老师说：把向量改名为向量基础',
    '请导入路线：把“复习”改名为“验收”', '修改节点：\n' + OUTLINE,
    '```json\n{"stages":[{"title":"新增阶段"}]}\n```', '添加一个学习计划',
])
def test_discussion_quoted_commands_and_external_outlines_stay_in_chat(message):
    assert not action.is_roadmap_edit(message, SKILL)


@pytest_asyncio.fixture
async def route(tmp_path, monkeypatch):
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path}/action.db')
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    factory = AsyncMock(side_effect=ValueError('no provider'))
    monkeypatch.setattr(action.AIProviderFactory, 'create_provider', factory)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions.begin() as db:
            db.add_all(User(id=i, username=f'owner{i}', email=f'{i}@invalid.test', hashed_password='x')
                       for i in (1, 2, 3))
            db.add_all([Goal(id=11, user_id=1, title='线性代数'), Goal(id=22, user_id=2, title='他人的目标')])
            db.add_all([Task(id=3, goal_id=11, title='本次任务'), Task(id=4, goal_id=22, title='他人的任务')])
            await db.flush()
            draft = await import_canvas(db, 1, 11, OUTLINE)
            active = await confirm_draft(db, 1, draft['id'], expected_revision=draft['revision'],
                                         preview_hash=draft['preview_hash'], auto_shift_unlocked=False)
        node = active['route']['stages'][0]['nodes'][0]
        operation = {'action': 'node_edit', 'node_key': node['key'], 'assessment_criteria': '独立计算两组向量的内积'}
        yield SimpleNamespace(sessions=sessions, factory=factory, active=active, node=node, operation=operation)
    finally:
        await engine.dispose()


async def edit(message=CRITERIA, *, uid=1, task_id=None):
    return await action.prepare_roadmap_action(user_id=uid, message=message, provider_name='fake',
                                                model='text-model', task_id=task_id)


async def pending(route):
    async with route.sessions() as db:
        return await pending_canvas(db, 1, 11)


@pytest.mark.asyncio
async def test_polite_edit_is_a_preview_but_comparing_options_is_read_only(route):
    from app.services.tool_registry import coach_tools_for_skill

    for message in ('删掉还是后移？', '第二阶段是删掉还是后移？', '把第二阶段改名为进阶合适吗？',
                    '请翻译“可以把第二阶段改名为进阶吗？”', '先别改路线，只讨论一下。'):
        assert not action.allows_roadmap_draft(message)
        assert not action.is_plain_roadmap_edit(message)
        for skill in (None, SKILL):
            tools = coach_tools_for_skill(skill, message=message)
            assert 'prepare_roadmap_changes' in tools and 'get_learning_roadmap' in tools
        for restricted in ({'id': 'roadmap', 'source': 'custom'}, BUILTIN_CHAT_SKILLS['plan']):
            assert 'prepare_roadmap_changes' not in coach_tools_for_skill(restricted, message=message)
        assert (await edit(message))['type'] == 'not_delivered'
    assert not await pending(route)
    assert not action.is_plain_roadmap_edit('删除节点“根”')
    assert not action.allows_roadmap_draft('把函数名改为 foo')
    message = '可以把第二阶段改名为进阶练习吗？'
    assert action.is_plain_roadmap_edit(message) and action.is_roadmap_edit(message, SKILL)
    assert action.allows_roadmap_draft(message)
    assert (await edit(message))['requires_human_confirmation']
    assert (await pending(route))['route']['stages'][1]['title'] == '进阶练习'
    assert route.active['route']['stages'][1]['title'] == '进阶'


@pytest.mark.asyncio
async def test_native_edit_rejects_replacement_draft_even_with_same_revision(route):
    from fastapi import HTTPException

    async with route.sessions.begin() as db:
        original = await create_draft(db, 1, goal_id=11, diagnostic_run_id=None, use_ai_summary=False)
        replacement = await create_draft(db, 1, goal_id=11, diagnostic_run_id=None, use_ai_summary=False)
    assert original['revision'] == replacement['revision']
    with pytest.raises(HTTPException) as exc:
        await action.tools.execute_roadmap_skill_tool(1, 'prepare_roadmap_changes', {
            'goal_id': 11, 'expected_active_version_id': route.active['id'],
            'expected_draft_id': original['id'], 'expected_draft_revision': original['revision'],
            'operations': [route.operation],
        })
    assert exc.value.status_code == 409
    assert (await pending(route))['route'] == replacement['route']


def provider(route, *responses):
    fake = SimpleNamespace(chat=AsyncMock(side_effect=responses), aclose=AsyncMock())
    route.factory.side_effect = None
    route.factory.return_value = fake
    return fake


@pytest.mark.asyncio
async def test_local_rename_and_followup_edit_use_current_pending_snapshot_without_activation(route):
    first = await edit(RENAME)
    assert first['type'] == 'roadmap_draft_ready'
    assert first['requires_human_confirmation'] and first['formal_route_unchanged']
    assert first['preview_path'] == f"/roadmap?goal_id=11&draft={first['draft_id']}"
    assert first['active_version_id'] == route.active['id']
    assert (await edit(RENAME))['type'] == 'not_delivered'  # Superseded title.
    second = await edit('把“向量基础”节点的说明改为“先掌握几何意义”')
    assert second['draft_id'] == first['draft_id'] and second['revision'] == first['revision'] + 1
    draft = await pending(route)
    assert draft['route']['stages'][0]['nodes'][0] == {**route.node, 'title': '向量基础', 'why': '先掌握几何意义'}
    assert draft['route']['stages'][1] == route.active['route']['stages'][1]
    async with route.sessions() as db:
        active = await db.get(LearningRoadmapVersion, route.active['id'])
        assert active.status == 'active' and active.stages_nodes_snapshot == route.active['route']
        assert (await db.get(Task, 3)).status == 'pending'
    route.factory.assert_not_awaited()


@pytest.mark.asyncio
async def test_unambiguous_stage_and_node_operations_follow_existing_canvas_rules(route):
    assert (await edit('在第一阶段新增一个“矩阵”节点'))['type'] == 'roadmap_draft_ready'
    assert (await edit('将“向量”移到第二阶段'))['type'] == 'roadmap_draft_ready'
    assert (await edit('把第二阶段改名为“线性空间”'))['type'] == 'roadmap_draft_ready'
    assert (await edit('把第一阶段的第一个节点改名为“日常练习”'))['type'] == 'roadmap_draft_ready'
    assert (await edit('删除节点“矩阵”'))['type'] == 'roadmap_draft_ready'
    stages = (await pending(route))['route']['stages']
    assert [n['title'] for n in stages[0]['nodes']] == ['日常练习']
    assert stages[1]['title'] == '线性空间' and stages[1]['nodes'][-1] == route.node
    route.factory.assert_not_awaited()


@pytest.mark.asyncio
async def test_protected_requirements_and_task_links_reject_the_whole_mutation(route):
    def protect(snapshot):
        snapshot['curriculum_id'] = 'ai_app_agent_rag_v2_20261115'
        snapshot['stages'][0]['nodes'][0]['curriculum_code'] = 'A02'

    async with route.sessions.begin() as db:
        draft = await create_draft(db, 1, goal_id=11, diagnostic_run_id=None, use_ai_summary=False)
        protected = await save_canvas(db, 1, draft['id'], draft['revision'], protect)
        await confirm_draft(db, 1, draft['id'], expected_revision=protected['revision'],
                            preview_hash=protected['preview_hash'], auto_shift_unlocked=False)
        (await db.get(Task, 3)).roadmap_node_key = protected['route']['stages'][1]['nodes'][1]['key']
    for message in ('把节点 A02 改为选修', '删除节点 A02', '删除第一阶段'):
        result = await edit(message)
        assert result['type'] == 'not_delivered' and 'P0' in result['message']
    assert '任务' in (await edit('删除节点“线性变换”'))['message']
    assert not await pending(route)
    assert (await edit('把节点“线性变换”设为选修，只生成草案，不要发布。'))['type'] == 'roadmap_draft_ready'
    node = (await pending(route))['route']['stages'][1]['nodes'][1]
    assert not node['required'] and node['title'] == '线性变换'
    route.factory.assert_not_awaited()


@pytest.mark.asyncio
async def test_unique_goal_without_active_route_can_preview_a_template_edit(route):
    async with route.sessions.begin() as db:
        db.add(Goal(id=33, user_id=3, title='AI 应用开发'))
    result = await edit('请把节点“Python async / FastAPI”改名为“API 实践”', uid=3)
    assert result['type'] == 'roadmap_draft_ready'
    assert result['active_version_id'] == 0 and result['goal_id'] == 33
    async with route.sessions() as db:
        draft = await pending_canvas(db, 3, 33)
        assert draft['status'] == 'draft' and draft['base_version_id'] is None
    route.factory.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_implicit_goal_choice_no_fallback_from_an_unowned_task_and_no_guessing_targets(route):
    for message in ('把“复习”改名为“考核”', '把“缺失”改名为“考核”', '请修改这个节点的验收标准',
                    '请删除“向量”，然后新增节点“矩阵”', '帮我修改路线', '把“向量”改名为“向量”',
                    '把“向量”的说明改为“   ”', '修改“向量”的验收标准和“线性变换”的说明'):
        assert (await edit(message))['type'] == 'not_delivered'
    assert (await edit(uid=3))['type'] == 'not_delivered'
    for task_id in (4, 99):
        assert (await edit(task_id=task_id))['type'] == 'not_delivered'
    async with route.sessions.begin() as db:
        db.add(Goal(id=12, user_id=1, title='微积分'))
    assert '多个' in (await edit())['message']
    for goal in (12, 22, 99):
        assert (await edit(f'目标 #{goal}：{CRITERIA}', task_id=3))['type'] == 'not_delivered'
    assert not await pending(route)
    assert (await edit(RENAME, task_id=3))['goal_id'] == 11
    assert (await edit('目标 #11：把“向量基础”改名为“向量入门”'))['goal_id'] == 11
    assert (await edit('目标“线性代数”：把“向量入门”改名为“向量初步”'))['goal_id'] == 11
    route.factory.assert_not_awaited()


@pytest.mark.asyncio
async def test_text_model_gets_only_selected_card_and_returns_only_operations(route):
    fake = provider(route, '{not-json', json.dumps({'operations': [route.operation]}))
    result = await edit()
    assert result['type'] == 'roadmap_draft_ready' and fake.chat.await_count == 2
    assert route.factory.await_args.kwargs['scenario'] == 'chat_main'
    assert route.factory.await_args.kwargs['user_id'] == 1
    assert route.factory.await_args.kwargs['model'] == 'text-model'
    assert route.factory.await_args.kwargs['provider_name'] == 'fake'
    sent = str(fake.chat.await_args_list[0])
    assert route.node['key'] in sent and route.node['assessment_criteria'] in sent
    for private in ('他人的目标', '线性变换', 'goal_id', 'user_id', 'expected_active_version_id', 'revision'):
        assert private not in sent
    fake.aclose.assert_awaited_once()
    after = (await pending(route))['route']['stages'][0]['nodes'][0]
    assert after == {**route.node, 'assessment_criteria': route.operation['assessment_criteria']}


@pytest.mark.asyncio
async def test_invalid_proposals_no_model_or_extra_fields_cannot_create_a_draft(route):
    assert (await edit())['type'] == 'not_delivered'
    op = route.operation
    for response in [
        {}, [], {'operations': []}, {'operations': [op, op]}, {'operations': [op], 'goal_id': 22},
        {'operations': [op], 'expected_active_version_id': 0}, {'operations': [op], 'confirm': True},
        {'operations': [{**op, 'status': 'mastered'}]}, {'operations': [{**op, 'required': False}]},
        {'operations': [{**op, 'node_key': route.active['route']['stages'][1]['nodes'][0]['key']}]},
        {'operations': [{**op, 'assessment_criteria': ' '}]},
        {'operations': [{**op, 'action': 'node_remove'}]},
    ]:
        fake = provider(route, json.dumps(response), json.dumps(response))
        assert (await edit())['type'] == 'not_delivered'
        assert 1 <= fake.chat.await_count <= 2
    fake = provider(route, TimeoutError('private failure'))
    result = await edit()
    assert result['type'] == 'not_delivered' and 'private' not in result['message']
    fake.chat.assert_awaited_once()
    fake = provider(route, json.dumps({'operations': [op]}))
    fake.last_response_truncated = True
    assert (await edit())['type'] == 'not_delivered'
    async with route.sessions() as db:
        assert (await db.scalars(select(LearningRoadmapVersion.status))).all() == ['active']


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['manual', 'replace', 'confirm', 'goal', 'revision'])
async def test_snapshot_conflict_during_generation_is_not_retried_or_overwritten(route, change):
    async with route.sessions.begin() as db:
        original = await create_draft(db, 1, goal_id=11, diagnostic_run_id=None, use_ai_summary=False)
    observed = []

    async def respond(**kwargs):
        assert not route.factory.await_args.kwargs['db'].in_transaction()
        async with route.sessions.begin() as db:
            if change == 'replace':
                replacement = await create_draft(db, 1, goal_id=11, diagnostic_run_id=None, use_ai_summary=False)
                assert original['id'] != replacement['id'] and original['revision'] == replacement['revision']
            elif change == 'confirm':
                await confirm_draft(db, 1, original['id'], expected_revision=original['revision'],
                                    preview_hash=original['preview_hash'], auto_shift_unlocked=False)
            elif change == 'manual':
                await edit_canvas(db, 1, original['id'], original['revision'],
                                  {**route.operation, 'assessment_criteria': '用户手改'})
            elif change == 'goal':
                (await db.get(Goal, 11)).title = '用户修改了目标'
            else:
                (await db.get(LearningRoadmapVersion, original['id'])).revision += 1
        observed.append(await pending(route))
        return json.dumps({'operations': [route.operation]})

    fake = provider(route)
    fake.chat.side_effect = respond
    assert (await edit())['type'] == 'not_delivered'
    assert observed == [await pending(route)]
    if change == 'manual':
        assert '手动' in (await edit())['message']
        assert observed == [await pending(route)]
    fake.chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_imported_unconfirmed_work_is_not_overwritten(route):
    async with route.sessions.begin() as db:
        await import_canvas(db, 1, 11, OUTLINE)
    original = await pending(route)
    result = await edit(RENAME)
    assert result['type'] == 'not_delivered' and '导入' in result['message']
    assert await pending(route) == original
    route.factory.assert_not_awaited()
