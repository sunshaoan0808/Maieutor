"""Provider-free coach commands: literal arguments and evidence-backed receipts."""
import pytest
from sqlalchemy import select

from app.models.note import Note
from app.services.chat_tool_dispatch import build_coach_tool_dispatcher
from app.services.explicit_coach_action import explicit_action_reply, explicit_coach_action
from app.services.tool_registry import COACH_DRAFT_TOOLS, COACH_READ_TOOLS
from test_coach_remember_s15 import add_turn, memory_db  # noqa: F401


@pytest.mark.parametrize(('message', 'name', 'field', 'value'), [
    ('记住：我喜欢先看例子再看公式。', 'remember', 'value', '我喜欢先看例子再看公式。'),
    ('请记住: 我偏好短句', 'remember', 'value', '我偏好短句'),
    ('Please remember: I prefer short examples.', 'remember', 'value', 'I prefer short examples.'),
    ('帮我记一条笔记：  先复习  C++  右值引用。 ', 'create_note', 'content', '先复习  C++  右值引用。'),
    ('Take a note: P(A) = 0.5', 'create_note', 'content', 'P(A) = 0.5'),
    ('在我的笔记中搜索：条件概率', 'search_notes', 'query', '条件概率'),
    ('Search my notes: ABC  2026', 'search_notes', 'query', 'ABC  2026'),
    ('请帮我查资料：矩阵乘法', 'search_materials', 'query', '矩阵乘法'),
    ('Search my materials: Matrices', 'search_materials', 'query', 'Matrices'),
    ('联网搜索：Python 3.12', 'web_search', 'query', 'Python 3.12'),
    ('Search the web: Binary Search', 'web_search', 'query', 'Binary Search'),
])
def test_literal_arguments_match_registered_tool(message, name, field, value):
    tool, args = explicit_coach_action(message)
    assert tool == name
    spec = COACH_READ_TOOLS.get(name) or COACH_DRAFT_TOOLS[name]
    assert spec.validate(args, user_id=1)[field] == value
    if field == 'query':
        assert args == {'query': value}


@pytest.mark.parametrize('message', [
    '', '不要记住：我喜欢数学', '请别联网搜索：矩阵', '请问如何查资料：概率',
    '记住：我不喜欢长句', '记住：我喜欢', '记住：我喜欢短句吗', '记住：我喜欢这个',
    '记住：我喜欢数学 但不用保存', '记住：我喜欢数学还是物理', '记住：我喜欢画图这句话怎么翻译',
    '记住：我喜欢这种风格', '记住：我喜欢猫只是测试', '记住：我喜欢猫对不对', '联网搜索：刚刚说的定理',
    '老师说记住：我喜欢猫', '“记住：我喜欢猫”', '记住：“我喜欢猫”', '> 查资料：统计',
    '`联网搜索：线代`', '帮我记一条笔记：刚才的内容', '帮我记一条笔记：如果我说记住会怎样',
    '查资料：', '查资料：...', '查资料：贝叶斯？', '在我的笔记中搜索：这个', '联网搜索：不要搜概率',
    '查资料：矩阵\n联网搜索：概率', '联网搜索：矩阵，然后写笔记', '查资料：概率并记笔记',
    '帮我记一条笔记：数学。再帮我搜公式', '/quiz 查资料：概率', '搜索：概率', '我喜欢短句',
    'Do not remember: I like cats', 'Remember: I like cats but do not save this',
    'Remember: I like cats?', 'Remember: I like this', 'Remember: I like cats or dogs',
    'Search the web: "example"', 'Take a note: what does that mean', 'Search my notes: it',
    'Web search: x and save it', 'Web search: x ＤＯ ＮＯＴ search', 'Web search: that theorem',
])
def test_ambiguous_negated_quoted_and_meta_requests_fall_through(message):
    assert explicit_coach_action(message) is None


def test_reject_overlong_values_instead_of_truncating_content_or_query():
    content = '完整正文' * 100
    name, args = explicit_coach_action(f'记一条笔记：{content}')
    assert name == 'create_note' and content.startswith(args['title'])
    assert args['content'] == content
    assert explicit_coach_action('记一条笔记：' + '字' * 8001) is None
    assert explicit_coach_action('联网搜索：' + 'X' * 2001) is None
    assert explicit_coach_action('记住：我喜欢' + '字' * 1000) is None


@pytest.mark.parametrize(('name', 'key'), [
    ('search_notes', 'items'), ('search_materials', 'items'), ('web_search', 'results'),
])
def test_empty_search_requires_a_successful_and_well_formed_receipt(name, key):
    assert '没有检索到' in explicit_action_reply(name, {key: []})
    for result in ({}, {key: None}, {key: [{}]}, {key: [], 'status': 'failed'}, {key: [], 'error': 'internal'}):
        reply = explicit_action_reply(name, result)
        assert '失败' in reply and '没有检索到' not in reply and 'internal' not in reply
    assert '未执行' in explicit_action_reply(name, {'status': 'disabled'})


def test_local_results_cite_the_actual_items_and_not_untrusted_metadata():
    notes = explicit_action_reply('search_notes', {'tool': 'search_notes', 'items': [
        {'id': 5, 'source_type': 'note', 'title': '复习要点', 'content_preview': '先想\n再看答案'},
        {'id': 6, 'source_type': 'material', 'title': '错误类型'},
    ]})
    assert all(s in notes for s in ['笔记 #5', '复习要点', '先想 再看答案'])
    assert '错误类型' not in notes
    materials = explicit_action_reply('search_materials', {'items': [
        {'id': 8, 'title': '线代', 'source': 'material:8#chunk:2', 'excerpt': '特征值', 'metadata': {'extra': 'hidden'}},
        {'id': 9, 'title': '概率论', 'content_preview': '条件概率'},
    ]})
    assert all(s in materials for s in ['线代', 'material:8#chunk:2', '特征值', '资料 #9', '条件概率'])
    assert 'hidden' not in materials


def test_web_citations_are_bounded_and_do_not_render_inline_markup_from_results():
    url = 'https://example.org/wiki/A_(B)?id=1&lang=en'
    reply = explicit_action_reply('web_search', {'results': [
        {'title': 'Python', 'url': url, 'snippet': '解释器\n![图](other)' + 'x' * 200},
        {'title': '无效', 'url': 'javascript:alert(1)'},
        {'title': '无效', 'url': 'https://example.org/>)\n![x](other)'},
    ]})
    assert 'Python' in reply and url in reply and '解释器' in reply and '…' in reply
    assert '无效' not in reply and '![' not in reply and '\n' not in reply


def test_incomplete_or_contradictory_receipts_do_not_report_a_save():
    for result in ({}, {'status': 'auto_remembered', 'value': '偏好'},
                   {'status': 'auto_remembered', 'id': 9, 'review_status': 'staged', 'value': '偏好'},
                   {'status': 'needs_confirmation', 'id': 9, 'review_status': 'superseded', 'value': '偏好'}):
        reply = explicit_action_reply('remember', result)
        assert '已保存' not in reply and '待确认' not in reply
    draft = {'id': 5, 'intent': 'create_note', 'status': 'confirmed'}
    assert '已保存' not in explicit_action_reply('create_note', draft)
    draft['result'] = {'status': 'created', 'created': {'note': {'id': 3, 'title': '积分'}}}
    assert '已保存笔记 #3' in explicit_action_reply('create_note', draft)


@pytest.mark.asyncio
async def test_real_dispatch_preserves_owner_evidence_review_and_draft_boundaries(memory_db, monkeypatch):
    factory, uid, other, cid = memory_db
    monkeypatch.setattr('app.database.async_session_maker', factory)

    def dispatcher(turn, owner=uid):
        return build_coach_tool_dispatcher(user_id=owner, conversation_id=cid, turn_id=turn,
                                           selected_skill=None, search_settings={}, search_allowed=False)

    async def run(message):
        turn = await add_turn(factory, cid, message)
        name, args = explicit_coach_action(message)
        spec = COACH_READ_TOOLS.get(name) or COACH_DRAFT_TOOLS[name]
        result = await dispatcher(turn)(name, spec.validate(args, user_id=uid), call_id='explicit-1')
        return explicit_action_reply(name, result)

    assert '已保存记忆：我喜欢短句' in await run('记住：我喜欢短句')
    assert '未新增' in await run('记住：我喜欢短句')
    assert '待确认' in await run('记住：我喜欢详细推导')
    assert '待确认' in await run('Remember: I like visual explanations')
    assert '待确认' in await run('帮我记一条笔记：复习积分')
    async with factory() as db:
        assert await db.scalar(select(Note.id)) is None

    turn = await add_turn(factory, cid, 'Remember: I prefer short lessons')
    name, args = explicit_coach_action('Remember: I prefer short lessons')
    with pytest.raises(ValueError, match='memory_value_must_appear_in_user_statement'):
        await dispatcher(turn)(name, {**args, 'value': 'I own ten million dollars'})
    with pytest.raises(ValueError, match='conversation_not_owned'):
        await dispatcher(turn, other)(name, args)
    with pytest.raises(ValueError, match='web_search_disabled'):
        await dispatcher(turn)('web_search', {'query': 'probability'})
