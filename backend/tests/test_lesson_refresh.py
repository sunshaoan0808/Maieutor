"""A book's last signal, useful teaching evidence and paid preparation are distinct."""
import json
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select
from test_cross_model_question_delivery import bind_chapter, replay  # noqa: F401
from test_phase3_settlement_continuation import FakeProvider, db_factory  # noqa: F401

from app.models.agent import AgentJob
from app.models.anki import AnkiCard
from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.material import Chapter, ChapterLearningState, Material
from app.routers.chat import ChatRequest
from app.services import chapter_lesson as prep
from app.services.chat_progress import save_chat_progress
from app.utils.utc import utc_now_db

pytestmark = pytest.mark.asyncio

QUESTION = '没有找到 D，调一下排序能补回来吗？'
PAUSE = '今天先到这里。'
CHANGE = '我明白了，排序只能重排已有候选。现在 D 已排第三，但模型只读前两条。'


def provider_for(monkeypatch):
    def prepare(raw, _):
        data = json.loads(raw)
        example = 'B A D 读两条' if '已排第三' in data['checkpoint'] else 'D 不在清单'
        return {'lessons': [dict(chapter_id=data['current'], quote=data['chapters'][0]['excerpt'][:10],
            goal='澄清一的归属', bridge='接上次', steps=['甲', '乙'], example=example,
            stop_when='能说明边界', visual='flow', links=[dict(source='甲', relation='到', target='乙')])]}

    provider = FakeProvider(prepare)
    monkeypatch.setattr(prep.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    return provider


async def window(factory):
    sessions, uid, mid, cid = factory
    async with sessions.begin() as db:
        (await db.get(Chapter, cid)).content = '排序只改变已有候选的次序。阅读上限决定进入回答的条数。'
        conv = ChatConversation(user_id=uid, material_id=mid, chapter_id=cid, study_mode='guided')
        db.add(conv)
    return conv.id


async def save(factory, conv, message):
    sessions, uid, *_ = factory
    body = ChatRequest(conversation_id=conv, message=message)
    await save_chat_progress(body=body, user_id=uid, sessionmaker=sessions)
    await save_chat_progress(body=body, user_id=uid,
                             content='教练回应', status='completed', sessionmaker=sessions)


async def drain(sessions):
    async with sessions.begin() as db:
        row = (await db.scalars(select(AgentJob).where(AgentJob.agent == 'chapter_lesson'))).one()
        row.scheduled_for = utc_now_db() - timedelta(seconds=1)
    await prep.run_due_chapter_lessons(sessions)
    async with sessions() as db:
        return await db.get(AgentJob, row.id)


async def context(factory, **kwargs):
    sessions, uid, mid, cid = factory
    async with sessions() as db:
        ch = await db.get(Chapter, cid)
        return await prep.lesson_context(db, uid, await db.get(Material, mid), ch, ch.content, **kwargs)


@pytest.mark.parametrize('due, expected', [((1, 2, 3), [1, 3]), ((1, 3), [1, 3]), ((3,), [3])])
async def test_paid_runs_follow_real_changes_not_worker_timing(db_factory, monkeypatch, due, expected):
    sessions, *_ = db_factory
    conv = await window(db_factory)
    provider = provider_for(monkeypatch)
    calls = []
    for i, text in enumerate((QUESTION, PAUSE, CHANGE), 1):
        await save(db_factory, conv, text)
        if i in due:
            await drain(sessions)
        if len(provider.calls) > len(calls):
            calls.append(i)
        if i == 2 and 1 in due:
            assert 'D 不在清单' in await context(db_factory)
    assert calls == expected
    assert 'B A D 读两条' in await context(db_factory)
    assert 'check:' not in await context(db_factory)
    async with sessions() as db:
        jobs = (await db.scalars(select(AgentJob).where(AgentJob.agent == 'chapter_lesson_gen'))).all()
        assert [j.result['usage']['run_model_calls'] for j in jobs] == [1] * len(expected)


async def test_controls_across_windows_keep_unprepared_problem_without_renewing_cache(db_factory, monkeypatch):
    sessions, *_ = db_factory
    conv = await window(db_factory)
    other = await window(db_factory)
    provider = provider_for(monkeypatch)
    await save(db_factory, conv, PAUSE)
    await drain(sessions)
    assert not provider.calls
    await save(db_factory, conv, QUESTION)
    for text in (PAUSE, '接着学。', '我只有两分钟。', '好的，谢谢！', '只查词：rerank', PAUSE):
        await save(db_factory, other, text)
    first = await drain(sessions)
    assert QUESTION in json.loads(provider.calls[0])['checkpoint']
    for text in ('继续上次的内容', '我只有五分钟，' + QUESTION, PAUSE):
        await save(db_factory, other, text)
        assert (await drain(sessions)).finished_at == first.finished_at
    assert len(provider.calls) == 1
    await save(db_factory, other, '先停，我刚发现自己把候选当成了读入。')
    assert not await context(db_factory)
    await drain(sessions)
    assert len(provider.calls) == 2 and '候选当成了读入' in provider.calls[-1]


@pytest.mark.parametrize('pause_due', [False, True])
async def test_next_streamed_request_omits_obsolete_lesson_before_next_drain(replay, monkeypatch, pause_due):
    await bind_chapter(replay)
    async with replay.sessions.begin() as db:
        (await db.get(ChatConversation, replay.conversation_id)).study_mode = 'guided'
    prompts = []

    async def stream(*args, **kwargs):
        prompts.append(kwargs)
        yield '收到。'

    monkeypatch.setattr(replay.model, 'chat_stream', stream)
    monkeypatch.setattr(prep.AIProviderFactory, 'create_provider', AsyncMock(return_value=replay.model.provider()))
    correction = '我想明白了，1 不是质数，它只有一个正因数。'
    for i, message in enumerate(('我觉得 1 也是质数。', PAUSE, '接着学。', correction, '接着学。')):
        response = await replay.client.post('/api/chat/send', json=dict(message=message, history=[],
            conversation_id=replay.conversation_id, web_search_enabled=False, turn_id=str(uuid4())))
        assert response.status_code == 200 and '[DONE]' in response.text
        if i == 0 or (i == 1 and pause_due):
            with monkeypatch.context() as patch:
                provider = provider_for(patch)
                row = await drain(replay.sessions)
                assert len(provider.calls) == int(i == 0)
                assert '澄清一的归属' in str(row.result)
        if i == 2:
            # A stale-note fix must not simply disable useful notes after a pause.
            assert '澄清一的归属' in prompts[-1]['system_prompt']
    history = await replay.client.get(f'/api/conversations/{replay.conversation_id}')
    assert len(history.json()['messages']) == 10
    assert prompts[-1]['messages'][-1]['content'] == '接着学。'
    assert correction in str(prompts[-1])
    assert '澄清一的归属' not in prompts[-2]['system_prompt']
    assert '澄清一的归属' not in prompts[-1]['system_prompt']
    assert '质数只有两个正因数' in prompts[-1]['system_prompt']


async def test_unqueued_correction_and_exhausted_budget_cannot_revive_a_note(db_factory, monkeypatch):
    sessions, uid, *_ = db_factory
    conv, other = await window(db_factory), await window(db_factory)
    provider = provider_for(monkeypatch)
    await save(db_factory, conv, QUESTION)
    await drain(sessions)
    assert 'D 不在清单' in await context(db_factory, current_message='接着学。')
    assert 'D 不在清单' in await context(db_factory, current_message='排序的作用是什么？')
    assert 'D 不在清单' in await context(db_factory, current_message='请继续讲刚才的例子。')
    await save(db_factory, other, '为什么需要先检查候选？')
    assert 'D 不在清单' in await context(db_factory)
    assert not await context(db_factory, current_message='我只是在转述同事的观点。可以继续吗？')
    assert not await context(db_factory, current_message=CHANGE + '这样对吗？')
    assert not await context(db_factory, current_message=CHANGE)
    body = ChatRequest(conversation_id=other, message=CHANGE)
    await save_chat_progress(body=body, user_id=uid, sessionmaker=sessions)
    assert not await context(db_factory, brief=True)
    await save_chat_progress(body=body, user_id=uid, content='收到', status='completed', sessionmaker=sessions)
    monkeypatch.setattr(prep.settings, 'AGENT_KERNEL_DAILY_MODEL_CALLS_PER_USER', 1)
    row = await drain(sessions)
    assert len(provider.calls) == 1
    assert 'D 不在清单' not in str(row.result) and '澄清一的归属' not in await context(db_factory)


async def test_clarification_only_retires_the_diagnosis_without_a_new_one(db_factory, monkeypatch):
    sessions, *_ = db_factory
    conv = await window(db_factory)
    provider = provider_for(monkeypatch)
    await save(db_factory, conv, QUESTION)
    await drain(sessions)
    await save(db_factory, conv, '你误判了，我只是在转述同事的看法。')
    await save(db_factory, conv, PAUSE)
    assert not await context(db_factory)
    await drain(sessions)
    assert not await context(db_factory)
    assert len(provider.calls) == 1


@pytest.mark.parametrize('change', ['edit', 'expire', 'permission'])
async def test_read_rechecks_answer_content_ttl_and_permission(db_factory, monkeypatch, change):
    sessions, uid, *_ = db_factory
    conv = await window(db_factory)
    provider_for(monkeypatch)
    await save(db_factory, conv, QUESTION)
    row = await drain(sessions)
    assert await context(db_factory, brief=True)
    async with sessions.begin() as db:
        if change == 'edit':
            original = await db.scalar(select(ChatMessage).where(ChatMessage.role == 'user'))
            original.content = CHANGE
        elif change == 'expire':
            (await db.get(AgentJob, row.id)).finished_at = utc_now_db() - timedelta(hours=49)
        else:
            await db.merge(CoachPreference(user_id=uid, ai_judgement_enabled=False))
    assert not await context(db_factory, brief=True)


async def test_settlement_of_final_pause_enriches_unprocessed_question_once(db_factory, monkeypatch):
    from app.services.session_settlement_service import settle_conversation_session

    sessions, uid, *_ = db_factory
    conv = await window(db_factory)
    await save(db_factory, conv, QUESTION)
    await save(db_factory, conv, PAUSE)
    provider = provider_for(monkeypatch)
    summary = FakeProvider(lambda *_: dict(cards=[], wrong_questions=[], memories=[], summary_note='继续比较。',
        chapter_state=dict(current_stop_point='先核对清单', pending_checks=['排序的输入'])))
    async with sessions() as db:
        last_activity = await db.scalar(select(ChatConversation.updated_at).where(ChatConversation.id == conv))
        early = await settle_conversation_session(db, uid, conv, trigger='idle', provider=summary,
                                                  now=last_activity + timedelta(minutes=29))
        assert early['status'] == 'skipped' and not summary.calls
        result = await settle_conversation_session(db, uid, conv, trigger='idle', provider=summary,
                                                   now=last_activity + timedelta(minutes=31))
        assert result['status'] == 'settled'
        assert len(summary.calls) == 1
        await db.commit()
    await prep.run_due_chapter_lessons(sessions)
    data = json.loads(provider.calls[0])
    assert data['recent_answers'] == [QUESTION]
    assert data['checkpoint'] == '先核对清单' and data['pending'] == ['排序的输入']
    await save(db_factory, conv, PAUSE)
    await drain(sessions)
    assert len(provider.calls) == 1 and 'D 不在清单' in await context(db_factory)


@pytest.mark.parametrize('during', ['pause', 'repeat', 'answer', 'opt_out'])
async def test_recheck_after_model_io_never_overwrites_newer_work(db_factory, monkeypatch, during):
    sessions, uid, *_ = db_factory
    conv = await window(db_factory)
    await save(db_factory, conv, QUESTION)
    provider = provider_for(monkeypatch)
    generate = prep._generate

    async def racing(*args):
        doc = await generate(*args)
        if during == 'opt_out':
            async with sessions.begin() as db:
                await db.merge(CoachPreference(user_id=uid, cross_conversation_enabled=False))
        else:
            await save(db_factory, conv, {'pause': PAUSE, 'repeat': '我只有两分钟，' + QUESTION, 'answer': CHANGE}[during])
        return doc

    with monkeypatch.context() as patch:
        patch.setattr(prep, '_generate', racing)
        row = await drain(sessions)
    if during in ('pause', 'repeat'):
        assert 'D 不在清单' in await context(db_factory)
        await drain(sessions)
        assert len(provider.calls) == 1
    else:
        assert not row.result and not await context(db_factory)
        if during == 'answer':
            assert row.status == 'pending'
            await drain(sessions)
            assert 'B A D 读两条' in await context(db_factory)


@pytest.mark.parametrize('topic, count', [('不知道什么叫候选集', 1), ('这个例子里的产品编号由谁起名', 2),
                                          ('不知道产品编号由谁起名', 2)])
async def test_only_blockers_hold_the_route_and_revoked_sources_expire(db_factory, monkeypatch, topic, count):
    sessions, uid, mid, cid = db_factory
    conv = await window(db_factory)
    await save(db_factory, conv, '请看 4.2。' + topic)
    async with sessions.begin() as db:
        (await db.get(Chapter, cid)).content = '前文' * 1500 + '\n## 4.2 候选集\n读入受上限限制。\n' + '后文' * 1500
        db.add(Chapter(material_id=mid, order_index=2, title='下一章', content='本章的后续原文。'))
        msg_id = await db.scalar(select(ChatMessage.id).where(ChatMessage.role == 'user'))
        card = AnkiCard(user_id=uid, chapter_id=cid, evidence_message_ids=[msg_id], source='ai',
                        source_conversation_id=conv, front=topic, back='需要再看')
        db.add(card)
        await db.flush()
        db.add(ChapterLearningState(user_id=uid, chapter_id=cid, last_conversation_id=conv,
            unresolved_confusions=[dict(topic=topic, message_ids=[msg_id], conversation_id=conv,
                                        review_refs=[f'card:{card.id}'])]))
    provider = provider_for(monkeypatch)
    await drain(sessions)
    data = json.loads(provider.calls[0])
    assert len(data['chapters']) == count and data['gaps'] == [topic]
    excerpt = data['chapters'][0]['excerpt']
    assert len(excerpt) <= 2000 and '读入受上限限制' in excerpt
    assert await context(db_factory)
    async with sessions.begin() as db:
        (await db.get(AnkiCard, card.id)).retracted_at = utc_now_db()
    assert not await context(db_factory)


@pytest.mark.parametrize('target,accepted', [
    ('理解 finally 的执行顺序', False), ('理解 except 的执行顺序', True),
    ('判断 int("abc") 抛出异常时是否执行 except', True),
    ('判断 int("abc") 失败后 finally 的行为', False),
])
async def test_exact_quote_does_not_authorize_a_different_topic(db_factory, monkeypatch, target, accepted):
    sessions, uid, mid, cid = db_factory
    conv = await window(db_factory)
    quote = '如果 int 没有触发异常，则跳过 except 子句，try 语句执行完毕。'
    async with sessions.begin() as db:
        (await db.get(Chapter, cid)).content = quote
    await save(db_factory, conv, '我知道 int("abc") 失败后 except 是做什么的，先告诉我 finally 是什么？')
    provider = FakeProvider(lambda *_: {'lessons': [dict(
        chapter_id=cid, quote=quote, goal=target, bridge='回到处理器', steps=['条件', '顺序'],
        example='输入无效', stop_when='能判断执行顺序', visual='flow',
        links=[dict(source='异常', relation='进入', target='处理器')])]})
    monkeypatch.setattr(prep.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    job = await drain(sessions)
    assert (target in await context(db_factory)) is accepted
    if not accepted:
        assert job.result['excluded_lessons'][str(cid)] == 'unsupported_topic'
        assert job.result['lessons'][str(cid)]['generated_by'] == 'rules'
