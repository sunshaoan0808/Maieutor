"""A real settlement, background drain and next chapter prompt on isolated SQLite."""
import json
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from test_phase3_settlement_continuation import db_factory, FakeProvider  # noqa: F401

from app.models.agent import AgentJob
from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.material import Chapter, Material
from app.services import chapter_lesson as prep
from app.services.chapter_focus_service import build_chapter_focus_context
from app.services.session_settlement_service import settle_conversation_session
from app.utils.utc import utc_now_db

pytestmark = pytest.mark.asyncio


async def settle(factory, uid, mid, cid, *, gap=False):
    lines = ['先学梯度传播，梯度方向不清。' if gap else '先学梯度传播', '这步是链式法则', '局部导数连乘', '来看一个例子']
    last_activity = utc_now_db() - timedelta(minutes=31)
    start = last_activity - timedelta(minutes=len(lines) - 1)
    async with factory.begin() as db:
        conv = ChatConversation(user_id=uid, material_id=mid, chapter_id=cid, study_mode='guided',
                                created_at=start, updated_at=last_activity)
        db.add(conv)
        await db.flush()
        messages = [ChatMessage(conversation_id=conv.id, role='assistant' if i == 3 else 'user',
                                content=text, created_at=start + timedelta(minutes=i))
                    for i, text in enumerate(lines)]
        db.add_all(messages)
        n = Chapter(material_id=mid, title='动量', content='动量累计了历史梯度的方向。', order_index=2)
        last = Chapter(material_id=mid, title='自适应学习率', content='这里是第三章的专属例题。', order_index=3)
        db.add_all([n, last])
    provider = FakeProvider(lambda *_: dict(cards=[], wrong_questions=[], memories=[], summary_note='链式法则之后用例子。',
        chapter_state=dict(mastered_points=['局部导数', '链式法则'], current_stop_point='用例子复核梯度方向',
                           unresolved_confusions=[dict(topic='方向不清', message_ids=[messages[0].id])] if gap else [])))
    async with factory() as db:
        result = await settle_conversation_session(db, uid, conv.id, trigger='idle', provider=provider)
        assert result['status'] == 'settled'
        await db.commit()
    return conv.id, n.id, last.id


async def test_settlement_prepares_a_grounded_diagram_consumed_only_in_matching_chapter(db_factory, monkeypatch):
    sessions, uid, mid, cid = db_factory
    conv, second, third = await settle(sessions, uid, mid, cid)
    provider = FakeProvider(lambda *_: {'lessons': [dict(chapter_id=second, quote='动量累计了历史梯度',
        goal='解释为什么能抑制震荡', bridge='接上刚才的梯度方向', steps=['画出相邻梯度', '合成方向'],
        example='小球在谷底滚动', check='换一个斜率会怎样？', stop_when='能指出惯性造成的偏移',
        visual='flow', links=[dict(source='历史梯度', relation='累计', target='动量')])]})
    monkeypatch.setattr(prep.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    await prep.run_due_chapter_lessons(sessions)
    await prep.run_due_chapter_lessons(sessions)
    assert len(provider.calls) == 1
    inputs = json.loads(provider.calls[0])
    assert [x['chapter_id'] for x in inputs['chapters']] == [cid, second, third]
    assert inputs['checkpoint'] == '用例子复核梯度方向'
    async with sessions() as db:
        ctx = await build_chapter_focus_context(db, user_id=uid, chapter_id=second, is_opening_turn=True)
        block = ctx['prompt_block']
        assert '小球在谷底滚动' in block and 'flowchart LR' in block and '累计' in block
        assert '第三章的专属例题' not in block
        ch, mat = await db.get(Chapter, second), await db.get(Material, mid)
        assert not ch.mindmap_source and not ch.mastery_level
        assert not await prep.lesson_context(db, uid + 1, mat, ch, ch.content)
        assert not await prep.lesson_context(db, uid, mat, ch, '更新后的正文')
        mat.dynamic_roadmap_json = '{}'
        assert not await prep.lesson_context(db, uid, mat, ch, ch.content)
        mat.dynamic_roadmap_json = None
        (await db.get(ChatConversation, conv)).is_archived = True
        await db.flush()
        assert not await prep.lesson_context(db, uid, mat, ch, ch.content)


async def test_blocker_does_not_accelerate_and_fabricated_quote_falls_back(db_factory, monkeypatch):
    sessions, uid, mid, cid = db_factory
    await settle(sessions, uid, mid, cid, gap=True)
    provider = FakeProvider(lambda *_: {'lessons': [dict(chapter_id=cid, quote='这是伪造的句子', goal='虚构目标',
        bridge='假设', steps=['一', '二'], example='凭空例子', check='问题', stop_when='条件',
        visual='framework', links=[dict(source='甲', relation='构成', target='乙')])]})
    monkeypatch.setattr(prep.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    await prep.run_due_chapter_lessons(sessions)
    async with sessions() as db:
        cache = await db.scalar(select(AgentJob).where(AgentJob.agent == 'chapter_lesson'))
        assert list(cache.result['lessons']) == [str(cid)]
        assert cache.result['lessons'][str(cid)]['generated_by'] == 'rules'
        assert '凭空例子' not in str(cache.result)
        assert '方向不清' in cache.result['lessons'][str(cid)]['bridge']


async def test_opt_out_before_idle_drain_prevents_model_and_publication(db_factory, monkeypatch):
    sessions, uid, mid, cid = db_factory
    await settle(sessions, uid, mid, cid)
    async with sessions.begin() as db:
        await db.merge(CoachPreference(user_id=uid, silent_reflection_enabled=False))
    create = AsyncMock()
    monkeypatch.setattr(prep.AIProviderFactory, 'create_provider', create)
    await prep.run_due_chapter_lessons(sessions)
    create.assert_not_called()
    async with sessions() as db:
        assert not await db.scalar(select(AgentJob.result).where(AgentJob.agent == 'chapter_lesson'))


async def test_leaving_after_a_turn_without_settlement_still_prepares_once_when_idle(db_factory, monkeypatch):
    from app.routers.chat import ChatRequest
    from app.services.chat_progress import save_chat_progress
    sessions, uid, mid, cid = db_factory
    async with sessions.begin() as db:
        conv = ChatConversation(user_id=uid, material_id=mid, chapter_id=cid)
        db.add(conv)
        db.add(Chapter(material_id=mid, title='无法识别的图页', content_status='scanned', order_index=2))
        db.add(Chapter(material_id=mid, title='不能跳过前置', content='后续还有可读的正文。', order_index=3))
    for message in ['今天学链式法则', '梯度与方向有什么关系？']:
        body = ChatRequest(conversation_id=conv.id, message=message)
        await save_chat_progress(body=body, user_id=uid, sessionmaker=sessions)
        await save_chat_progress(body=body, user_id=uid,
                                 content='我们先看梯度方向。', status='completed', sessionmaker=sessions)
    create = AsyncMock(side_effect=ValueError('unavailable'))
    monkeypatch.setattr(prep.AIProviderFactory, 'create_provider', create)
    await prep.run_due_chapter_lessons(sessions)
    create.assert_not_called()
    async with sessions.begin() as db:
        row = (await db.scalars(select(AgentJob).where(AgentJob.agent == 'chapter_lesson'))).one()
        assert row.scheduled_for > utc_now_db()
        row.scheduled_for = utc_now_db() - timedelta(seconds=1)
    await prep.run_due_chapter_lessons(sessions)
    create.assert_awaited_once()
    async with sessions() as db:
        result = (await db.get(AgentJob, row.id)).result
        assert list(result['lessons']) == [str(cid)]
        assert result['pace']['turns'] == 2
