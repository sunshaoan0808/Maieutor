"""A practice bridge is a suggestion, independent of book order and the learner's stop."""
import json
from datetime import date, timedelta

import pytest
from sqlalchemy import delete, func, select
from test_first_party_outcome_loop import (  # noqa: F401
    BASE, bank, isolated_database_url, migrated_database, migrated_database_url, site, submission,
)

from app.models.goal import Goal, Task
from app.models.material import Chapter, ChapterLearningState, Material
from app.models.question import Question
from app.services import material_workspace_service as workspace
from app.services.chapter_focus_service import build_chapter_focus_context
from app.services.chapter_prep_service import chapter_prefetch_order, select_first_lesson_entry


def _save_route(material, chapters):
    route = workspace._build_deterministic_dynamic_roadmap(material.title, chapters)
    route.update(generated_by='ai', reordered=True)
    material.dynamic_roadmap_json = json.dumps(route)


@pytest.mark.asyncio
async def test_first_click_binds_real_text_chapter_without_planning_or_duplicates(site):
    source = '# 异常的处理\n如果发生异常，则跳过该子句中剩下的部分，执行匹配的处理器。\n\n' \
             '# 触发异常\n使用 raise 语句可强制触发指定的异常，未处理异常会向外传播。\n\n' \
             '# 定义清理操作\nfinally 子句用于清理，通常无论是否触发异常都会执行。'
    async with site.sessions.begin() as db:
        book = Material(user_id=1, title='Python 教程', file_type='md', content=source, content_status='extracted')
        db.add(book)
        await db.flush()
        mid = book.id
    url = f'/api/materials/{mid}/first-lesson'
    assert (await site.request('GET', url)).json()['chapter_id'] is None
    assert (await site.request('POST', url + '/start', user_id=2)).status_code == 404
    async with site.sessions() as db:
        assert not await db.scalar(select(Chapter.id).where(Chapter.material_id == mid))
    first = await site.request('POST', url + '/start')
    assert first.status_code == 200, first.text
    entry = first.json()
    assert entry['chapter_id'] and entry['chapter_title'] == '异常的处理'
    assert not entry['auto_send_prompt']
    assert (await site.request('POST', url + '/start')).json()['chapter_id'] == entry['chapter_id']
    async with site.sessions() as db:
        assert await db.scalar(select(func.count(Chapter.id)).where(Chapter.material_id == mid)) == 3
        assert not await db.scalar(select(Goal.id).where(Goal.material_id == mid))
        assert (await db.get(Material, mid)).dynamic_roadmap_json is None


@pytest.mark.parametrize('title', ['倒排索引原理', '数据库索引优化', 'Database Index Optimization', 'Index Structures'])
def test_technical_index_is_a_lesson_but_book_index_is_optional(title):
    material = Material(title='检索')
    chapters = [Chapter(id=i, order_index=i, title=name, content='比较两种检索结构如何定位一个词所在的文档。')
                for i, name in enumerate(['概念', title, '评估', '索引', '附录 A 参数表', 'Index'], 1)]
    steps = workspace.material_route(material, chapters)['steps']
    assert [s['chapter_id'] for s in steps if not s['skippable']] == [1, 2, 3]
    assert select_first_lesson_entry(chapters[1:])['chapter_id'] == 2

    # Previous versions persisted the false positive as a rules-generated appendix.
    chapters[1].title = '索引'
    old = workspace._build_deterministic_dynamic_roadmap(material.title, chapters)
    chapters[1].title = title
    next(s for s in old['steps'] if s['chapter_id'] == 2)['title'] = title
    material.dynamic_roadmap_json = json.dumps(old)
    assert workspace.next_route_chapter(material, chapters, 1).id == 2
    assert workspace.next_route_chapter(material, chapters, 3) is None


def test_successor_uses_validated_route_and_keeps_child_order_local():
    material = Material(title='检索')
    a, b, c = [Chapter(id=i, order_index=i, title=t, content_status='pending')
               for i, t in enumerate(['召回', '故障', '截断'], 1)]
    children = [Chapter(id=i, parent_id=b.id, order_index=i, title=f'小节{i}') for i in (4, 5)]
    outline = [a, b, *children, c]
    _save_route(material, [b, a, c])
    assert workspace.next_route_chapter(material, outline, b.id) is a
    assert workspace.next_route_chapter(material, outline, 4) is children[1]
    assert workspace.next_route_chapter(material, outline, 5) is None
    route = json.loads(material.dynamic_roadmap_json)
    route['steps'][1].update(skippable=True, priority='optional', skip_reason='只在需要时查阅')
    material.dynamic_roadmap_json = json.dumps(route)
    assert workspace.next_route_chapter(material, outline, b.id) is c
    assert chapter_prefetch_order(material, outline, b.id) == [c]
    _save_route(material, [b, a, c])
    a.title = '新版本'
    assert workspace.next_route_chapter(material, outline, b.id) is c
    assert chapter_prefetch_order(material, outline, b.id) == [c]


@pytest.mark.asyncio
async def test_start_focus_practice_return_and_resume_use_distinct_positions(site, bank):
    mid = bank.material_id
    start = f'/api/materials/{mid}/first-lesson'
    questions = f'{BASE}/tasks/{bank.task_id}/questions'
    async with site.sessions.begin() as db:
        material = await db.get(Material, mid)
        b = await db.get(Chapter, bank.chapter_id)
        b.title, b.order_index, b.content = 'B 异常', 2, '转换失败时，要先看输入是什么类型。'
        a = Chapter(material_id=mid, title='A 类型', order_index=1, content='字符串可以表示一个整数，也可以表示名字。')
        c = Chapter(material_id=mid, title='C 捕获', order_index=3, content='捕获异常后可以提示用户重新输入。')
        db.add_all([a, c])
        await db.flush()
        _save_route(material, [b, a, c])
        await db.execute(delete(Question).where(Question.id.in_([bank.alternate_id, bank.subjective_id])))

    assert (await site.request('GET', start)).json()['chapter_id'] == b.id
    async with site.sessions() as db:
        ctx = await build_chapter_focus_context(db, user_id=1, chapter_id=b.id)
        assert b.content in ctx['prompt_block'] and c.title in ctx['prompt_block']
        assert '下一章：C 捕获' in ctx['prompt_block'] and '学习路线下一主干：A 类型' in ctx['prompt_block']
        assert a.content not in ctx['prompt_block']
    q = (await site.questions(bank))[bank.initial_id]
    assert (await site.submit(bank, submission(q, answer='B'))).json()['passed']

    async def bridge():
        return (await site.request('GET', questions)).json()['followup']

    assert (await bridge())['route'] == f'/?material_id={mid}&chapter_id={a.id}'
    async with site.sessions.begin() as db:
        db.add(ChapterLearningState(user_id=1, chapter_id=a.id, current_stop_point='字符串表示'))
    assert (await site.request('GET', f'{start}?chapter_id={c.id}')).json()['chapter_id'] == c.id
    assert (await site.request('GET', start)).json()['chapter_id'] == a.id
    assert (await bridge())['route'].endswith(f'chapter_id={a.id}')

    async with site.sessions.begin() as db:
        (await db.get(Chapter, a.id)).content = '  '
    blocked = await bridge()
    assert not blocked.get('route') and a.title in blocked['guidance'] and '正文' in blocked['guidance']
    stopped = (await site.request('GET', start)).json()
    assert stopped['status'] == 'recovery_required' and stopped['chapter_id'] == a.id
    async with site.sessions.begin() as db:
        target = await db.get(Chapter, a.id)
        target.source_start, target.source_end = 0, len(material.content)
    assert (await bridge())['route'].endswith(f'chapter_id={a.id}')
    assert (await site.request('GET', start)).json()['excerpt'] == material.content

    async with site.sessions.begin() as db:
        day = date(2026, 12, 14)
        (await db.get(Task, bank.task_id)).planned_date = day
        db.add_all([Task(goal_id=bank.goal_id, title='补学', planner_origin='remediation'),
                    Task(goal_id=bank.goal_id, title='锁定', date_locked=True),
                    Task(goal_id=bank.goal_id, title='早于当前任务', planned_date=day - timedelta(days=1))])
        planned = Task(goal_id=bank.goal_id, title='已排期', chapter_id=c.id, planned_date=day + timedelta(days=1))
        db.add(planned)
    assert (await bridge())['route'] == f'/practice/{planned.id}'
    async with site.sessions.begin() as db:
        (await db.get(Task, planned.id)).status = 'completed'
        _save_route(await db.get(Material, mid), [b, c, a])
    assert (await bridge())['route'].endswith(f'chapter_id={c.id}')
    async with site.sessions.begin() as db:
        _save_route(await db.get(Material, mid), [a, c, b])
    assert not (await bridge()).get('route')  # Route end, even with a later book neighbor.
    assert (await site.request('GET', questions, user_id=2)).status_code == 404


@pytest.mark.asyncio
async def test_required_start_is_not_replaced_by_optional_or_later_readable_chapter(site, bank):
    mid = bank.material_id
    async with site.sessions.begin() as db:
        material = await db.get(Material, mid)
        first = await db.get(Chapter, bank.chapter_id)
        first.content_status = 'scanned'
        later = Chapter(material_id=mid, title='后续', order_index=2, content='这里已经在使用前一章解释过的那些条件。')
        db.add(later)
        await db.flush()
        optional = Chapter(material_id=mid, title='补充案例', order_index=0, content='仅在想了解其他使用场景时才需要阅读本节。')
        db.add(optional)
        await db.flush()
        _save_route(material, [optional, first, later])
        route = json.loads(material.dynamic_roadmap_json)
        route['steps'][0].update(skippable=True, priority='optional', skip_reason='可按需阅读')
        material.dynamic_roadmap_json = json.dumps(route)
    start = f'/api/materials/{mid}/first-lesson'
    entry = (await site.request('GET', start)).json()
    assert entry['status'] == 'recovery_required' and entry['chapter_id'] == first.id
    assert (await site.request('GET', f'{start}?chapter_id={optional.id}')).json()['chapter_id'] == optional.id
    assert (await site.request('GET', f'{start}?chapter_id={later.id}')).json()['chapter_id'] == later.id
