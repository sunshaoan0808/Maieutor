"""Post-lesson integration with the real prompt, durable proposals and SQLite."""
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from test_phase3_settlement_continuation import FakeProvider, db_factory

from app.config import settings
from app.models.ai_settings import AIProviderSetting
from app.models.anki import AnkiCard
from app.models.chat import ChatActionDraft, ChatConversation, ChatMessage
from app.models.coach_session_state import CoachSessionState
from app.models.coach_settlement import CoachLessonWakeup, CoachSettlementProposal
from app.models.memory import ConversationSummary, UserMemory
from app.services.chat_turn_persistence import enrich_streamed_chat_turn
from app.services.coach_idle_digest_worker import (
    queue_desktop_lesson,
    run_idle_digest_iteration,
    run_idle_settlement_iteration,
)
from app.services.conversation_digest_service import digest_due
from app.services.session_settlement_service import settle_conversation_session
from app.utils.utc import utc_now_db

__all__ = ['db_factory']
pytestmark = pytest.mark.asyncio
EMPTY = {'cards': [], 'wrong_questions': [], 'memories': [], 'checkpoint': '第二章：缓存复用'}


async def seed(db_factory, lines, *, bound=False):
    factory, uid, mid, chapter = db_factory
    async with factory.begin() as db:
        conv = ChatConversation(user_id=uid, material_id=mid if bound else None,
                                chapter_id=chapter if bound else None, title='第二章',
                                updated_at=utc_now_db() - timedelta(hours=1))
        db.add(conv)
        await db.flush()
        rows = []
        turn = 0
        for role, text in lines:
            if role == 'user':
                turn += 1
            rows.append(ChatMessage(role=role, content=text, conversation_id=conv.id, turn_id=f'turn-{turn}',
                                    created_at=conv.updated_at))
        db.add_all(rows)
    return conv.id, rows


async def test_no_classroom_distillation_even_for_large_turn_or_explicit_confusion(db_factory, monkeypatch):
    factory, uid, *_ = db_factory
    cid, rows = await seed(db_factory, [('user', '我对前缀缓存不太懂。' * 100), ('assistant', '其实这是核心区别。')] * 16)
    assert settings.COACH_POST_LESSON_ENABLED and not digest_due(rows)
    wrong, gaps, digest = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr('app.services.chat_turn_persistence.capture_realtime_self_reported_gaps', gaps)
    monkeypatch.setattr('app.services.coach_idle_digest_worker.run_digest_job', digest)
    monkeypatch.setattr('app.services.coach_chat_store.proactive_compact_conversation', AsyncMock())
    await enrich_streamed_chat_turn(conversation_id=cid, message=rows[-2].content, full_reply=rows[-1].content,
                                   chat_mode='coach', turn_id='turn-16', user_id=uid, sessionmaker=factory,
                                   detect_wrong_questions_fn=wrong)
    for call in (wrong, gaps, digest):
        call.assert_not_called()


async def test_combined_lesson_verifies_state_and_replays_only_failed_write(db_factory, monkeypatch):
    from app.services import conversation_digest_service as digest
    factory, uid, *_ = db_factory
    phrase = '我喜欢先看例子再讲定义'
    cid, rows = await seed(db_factory, [('user', phrase), ('assistant', '这里用梯度传播与链式法则来说明。')], bound=True)
    async with factory.begin() as db:
        db.add(CoachSessionState(user_id=uid, conversation_id=cid, revision=3,
                                 focus={'scope': '本窗独有范围'}, observations={}))
    output = {**EMPTY, 'memories': [{'key': 'example_first', 'value': phrase, 'kind': 'stated',
                                    'evidence_text': phrase, 'evidence_message_ids': [rows[0].id]}],
              'cards': [{'front': '梯度传播用什么法则？', 'back': '链式法则', 'distill_tier': 'key_point',
                         'reference_quote': '梯度传播与链式法则', 'review_reason': '后续推导的前提',
                         'evidence_message_ids': [rows[1].id]}]}
    provider = FakeProvider(lambda *_: output)
    real_apply = digest._apply_memory_candidate
    monkeypatch.setattr(digest, '_apply_memory_candidate', AsyncMock(side_effect=RuntimeError('temporary failure')))
    async with factory() as db:
        res = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert res['status'] == 'partial' and len(res['created_cards']) == 1
        assert '本窗独有范围' in provider.calls[0]
        assert (await db.scalar(select(CoachSettlementProposal))).payload
    monkeypatch.setattr(digest, '_apply_memory_candidate', real_apply)
    async with factory() as db:
        result = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert result['status'] == 'settled' and result['memory_complete']
        assert (await settle_conversation_session(db, uid, cid, provider=provider))['status'] == 'nothing_to_settle'
        assert len(provider.calls) == 1
        assert await db.scalar(select(func.count(AnkiCard.id))) == 1
        assert await db.scalar(select(func.count(UserMemory.id))) == 1
        summary = await db.scalar(select(ConversationSummary))
        assert summary.digest_until_message_id == summary.settled_until_message_id == rows[-1].id
        assert summary.covers_until_message_id is None


@pytest.mark.parametrize('change', ['turn', 'revision'])
async def test_idle_publication_fenced_if_student_returns_mid_inference(db_factory, change):
    factory, uid, *_ = db_factory
    cid, _ = await seed(db_factory, [('user', '继续第二章'), ('assistant', '这次学习缓存复用')])

    async def model_call(**kwargs):
        async with factory.begin() as tx:
            if change == 'turn':
                tx.add(ChatMessage(conversation_id=cid, role='user', content='我刚才表达错了'))
            else:
                tx.add(CoachSessionState(user_id=uid, conversation_id=cid, revision=1,
                                         focus={'point': '已纠正'}, observations={}))
        return json.dumps(EMPTY)

    provider = FakeProvider(None)
    provider.chat = AsyncMock(side_effect=model_call)
    result = await run_idle_settlement_iteration(factory, provider=provider)
    provider.chat.assert_awaited_once()
    assert not result['settled'] and not result['failed']
    async with factory() as db:
        assert await db.scalar(select(ConversationSummary)) is None
        assert (await db.scalar(select(CoachSettlementProposal))).status == 'stale'


async def test_wrong_question_without_chapter_is_one_actionable_draft_not_a_card(db_factory):
    factory, uid, *_ = db_factory
    question, response, answer = '速度是标量还是向量？', '速度是标量', '速度是向量'
    cid, rows = await seed(db_factory, [('assistant', question), ('user', response),
                                       ('assistant', '不正确，' + answer)])
    provider = FakeProvider(lambda *_: {**EMPTY, 'wrong_questions': [{
        'content': question, 'user_answer': response, 'answer': answer, 'evidence_message_ids': [r.id for r in rows]}]})
    async with factory() as db:
        result = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert result['status'] == 'settled'
        draft = await db.scalar(select(ChatActionDraft))
        assert draft.status == 'pending' and draft.message_id == rows[-1].id
        assert result['pending_wrong_draft_ids'] == [draft.id]
        assert not result['created_wrong_questions'] and not await db.scalar(select(AnkiCard))


async def test_idle_worker_uses_one_review_for_both_cursors_and_respects_reactivation(db_factory, monkeypatch):
    factory, uid, *_ = db_factory
    cid, rows = await seed(db_factory, [('user', '这里学的是上下文工程'), ('assistant', '继续比较缓存。')])
    now = utc_now_db()
    async with factory.begin() as db:
        db.add(AIProviderSetting(user_id=uid, provider_name='test', display_name='test', enabled=True,
                                 credential_source='user', api_key='synthetic', model='test'))
        (await db.get(ChatConversation, cid)).updated_at = now - timedelta(minutes=29)
    monkeypatch.setattr('app.services.coach_idle_digest_worker._user_has_configured_ai_key', AsyncMock(return_value=True))
    provider = FakeProvider(lambda *_: EMPTY)
    monkeypatch.setattr('app.ai.factory.AIProviderFactory.create_provider', AsyncMock(return_value=provider))
    assert not (await run_idle_digest_iteration(factory, now=now))['attempted']
    assert (await run_idle_digest_iteration(factory, now=now + timedelta(minutes=2)))['digested'] == 1
    assert not (await run_idle_digest_iteration(factory, now=now + timedelta(minutes=4)))['attempted']
    assert len(provider.calls) == 1
    async with factory() as db:
        summary = await db.scalar(select(ConversationSummary))
        assert summary.digest_until_message_id == summary.settled_until_message_id == rows[-1].id


async def test_invalid_memory_does_not_erase_valid_card_or_advance_memory_cursor(db_factory):
    factory, uid, *_ = db_factory
    cid, rows = await seed(db_factory, [('user', '我还是不太懂链式法则'), ('assistant', '再看这条关系。')], bound=True)
    provider = FakeProvider(lambda *_: {**EMPTY, 'memories': [{'value': 'unsupported'}], 'cards': [
        {'front': '链式法则用在哪里？', 'back': '对复合函数求导。', 'evidence_message_ids': [rows[0].id]}]})
    async with factory() as db:
        result = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert result['status'] == 'partial' and len(result['created_cards']) == 1
        summary = await db.scalar(select(ConversationSummary))
        assert summary.settled_until_message_id == rows[-1].id and summary.digest_until_message_id is None
        assert not await db.scalar(select(UserMemory))


async def test_desktop_only_drains_the_latest_enqueued_window(db_factory, monkeypatch):
    factory, uid, *_ = db_factory
    cid, _ = await seed(db_factory, [('user', '读第二章')])
    await seed(db_factory, [('user', '这是一份未排队的历史记录')])
    now = utc_now_db()
    async with factory.begin() as db:
        db.add(AIProviderSetting(user_id=uid, provider_name='test', display_name='test', enabled=True,
                                 credential_source='user', api_key='synthetic', model='test'))
        await queue_desktop_lesson(db, uid, cid, now)
        await queue_desktop_lesson(db, uid, cid, now + timedelta(minutes=15))
    monkeypatch.setattr('app.services.coach_idle_digest_worker._user_has_configured_ai_key', AsyncMock(return_value=True))
    provider = FakeProvider(lambda *_: EMPTY)
    monkeypatch.setattr('app.ai.factory.AIProviderFactory.create_provider', AsyncMock(return_value=provider))
    await run_idle_digest_iteration(factory, retry_only=True, now=now + timedelta(minutes=31))
    assert not provider.calls
    await run_idle_digest_iteration(factory, retry_only=True, now=now + timedelta(minutes=46))
    assert len(provider.calls) == 1 and '未排队的历史记录' not in provider.calls[0]
    async with factory() as db:
        assert not await db.scalar(select(CoachLessonWakeup))
        assert (await db.scalars(select(ConversationSummary.conversation_id))).all() == [cid]


async def test_handoff_opens_with_return_point_before_background_inference(db_factory, monkeypatch):
    from app.routers.conversations import continue_chapter_endpoint
    from app.services.background_runner import chat_turn_enrichment_runner

    factory, uid, *_ = db_factory
    cid, _ = await seed(db_factory, [('user', '类比 CPU Cache 呢？'), ('assistant', '可以作类比。')], bound=True)
    async with factory.begin() as db:
        db.add(CoachSessionState(user_id=uid, conversation_id=cid, revision=2,
                                 focus={'detour': 'CPU Cache', 'return_to': '稳定前缀'}, observations={}))
    pending = []
    monkeypatch.setattr(chat_turn_enrichment_runner, 'submit', lambda key, work: pending.append(work))
    provider = FakeProvider(lambda *_: EMPTY)
    monkeypatch.setattr('app.ai.factory.AIProviderFactory.create_provider', AsyncMock(return_value=provider))
    async with factory() as db:
        result = await continue_chapter_endpoint(cid, db, SimpleNamespace(id=uid))
        assert result['status'] == 'created' and result['handoff']['current_stop_point'] == '稳定前缀'
    assert not provider.calls and len(pending) == 1
    async with factory.begin() as db:
        db.add(ChatMessage(role='user', conversation_id=cid, content='先别总结，刚才说错了'))
    await pending[0]()
    assert not provider.calls
