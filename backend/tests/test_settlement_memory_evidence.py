"""Settlement receipts and automatic memories need evidence from the actual learner turn."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from test_phase3_settlement_continuation import FakeProvider, db_factory  # noqa: F401

from app.auth import get_current_user
from app.database import get_db
from app.models.anki import AnkiCard
from app.models.chat import ChatConversation, ChatMessage
from app.models.material import ChapterLearningState
from app.models.memory import ConversationSummary, UserMemory
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.routers.conversations import router
from app.services.chat_turn_persistence import capture_realtime_self_reported_gaps
from app.services.conversation_digest_service import MemoryCandidate, _apply_memory_candidate, run_conversation_digest
from app.services.session_settlement_service import get_conversation_settlement, settle_conversation_session
from app.utils.ai_errors import DigestFormatError

pytestmark = pytest.mark.asyncio
EMPTY = {'cards': [], 'wrong_questions': [], 'memories': []}
GAP = '在刚才的坐标练习中，我总把向量和标量弄混了，不太清楚具体区别。'


async def conversation(db_factory, text=GAP, *, count=2):
    return await dialogue(db_factory, ['向量有方向' if i % 2 else (text if i == 0 else f'继续讨论第{i}点')
                                       for i in range(count)])


async def dialogue(db_factory, lines):
    factory, uid, material_id, chapter_id = db_factory
    async with factory.begin() as db:
        conv = ChatConversation(user_id=uid, chapter_id=chapter_id, material_id=material_id)
        db.add(conv)
        await db.flush()
        msgs = [ChatMessage(conversation_id=conv.id, turn_id=f'turn-{i // 2}',
                            role='assistant' if i % 2 else 'user', content=text)
                for i, text in enumerate(lines)]
        db.add_all(msgs)
    return conv.id, [msg.id for msg in msgs]


def card(mid):
    return {'front': '向量与标量有何区别？', 'back': '向量有大小和方向，标量只有大小。',
            'evidence_message_ids': [mid]}


async def test_manual_settlement_rechecks_until_both_lists_explicitly_empty(db_factory, monkeypatch):
    factory, uid, *_ = db_factory
    cid, (mid, aid) = await conversation(db_factory)
    invalid = [
        {}, {'summary_note': '已掌握'}, {'cards': [], 'memories': []}, {'wrong_questions': [], 'memories': []},
        {**EMPTY, 'cards': None}, {**EMPTY, 'wrong_questions': {}}, {**EMPTY, 'cards': [{}]},
        {**EMPTY, 'cards': [card(aid)]}, {**EMPTY, 'cards': [card(True)]},
        {**EMPTY, 'cards': [{**card(mid), 'back': '    '}]},
        {**EMPTY, 'wrong_questions': [{'content': '什么是导数', 'answer': '变化率', 'evidence_message_ids': [mid]}]},
        {**EMPTY, 'retract_card_ids': [9999]}, '[{"cards":[],"wrong_questions":[],"memories":[]}]',
        '{"cards":[{}],"cards":[],"wrong_questions":[],"memories":[]}', '不是 JSON',
    ]
    replies = iter([*invalid, '```json\n{"cards":[],"wrong_questions":[],"memories":[]}\n```'])
    provider = FakeProvider(lambda *_: next(replies))
    monkeypatch.setattr('app.ai.factory.AIProviderFactory.create_provider', AsyncMock(return_value=provider))

    async def db_session():
        async with factory() as db:
            yield db
            await db.commit()

    app = FastAPI()
    app.include_router(router, prefix='/api/conversations')
    app.dependency_overrides[get_db] = db_session
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uid)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test/api/conversations/') as client:
        for item in invalid:
            result = (await client.post(f'/{cid}/settle')).json()
            assert result['status'] == 'inconclusive', item
            assert result['settled_until_message_id'] == 0 and result['summary_note'] == ''
            assert not result['created_cards'] and not result['created_wrong_questions']
        assert (await client.get(f'/{cid}/settlement')).json()['unsettled_message_count'] == 2
        async with factory() as db:
            assert await db.scalar(select(ChapterLearningState)) is None
            assert await db.scalar(select(ReviewSchedule)) is None
        result = (await client.post(f'/{cid}/settle')).json()
        assert result['status'] == 'settled' and result['settled_until_message_id'] == aid
        assert result['review_complete'] and result['memory_complete']
        assert (await client.post(f'/{cid}/settle')).json()['status'] == 'nothing_to_settle'
        assert len(provider.calls) == len(invalid) + 1


@pytest.mark.parametrize('memory_fields', [{}, {'memory_candidates': []}], ids=['missing', 'legacy-alias'])
async def test_missing_memories_keeps_digest_pending_until_explicitly_reviewed(db_factory, memory_fields):
    factory, uid, *_ = db_factory
    cid, (_, aid) = await conversation(db_factory)
    replies = iter([{'cards': [], 'wrong_questions': [], **memory_fields}, EMPTY])
    provider = FakeProvider(lambda *_: next(replies))
    async with factory() as db:
        first = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert first['status'] == 'partial' and first['review_complete'] and not first['memory_complete']
        summary = await db.scalar(select(ConversationSummary))
        assert summary.settled_until_message_id == aid and summary.digest_until_message_id is None
        retry = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert retry['status'] == 'settled' and retry['memory_complete']
        await db.refresh(summary)
        assert summary.digest_until_message_id == summary.settled_until_message_id == aid
        assert len(provider.calls) == 2


@pytest.mark.parametrize('response,feedback,excerpt', [
    ('我总把速度和速率弄混了。', '回答不正确。速度是向量。', None),
    ('我还没作答，只想说一下以前的误区：我之前一直以为速度是标量。', '回答不正确。速度是向量。', '速度是标量。'),
    ('速度是标量。', '对照定义：速度是向量。', None),
    ('速度是标量。', '回答不正确。位移是向量。', None),
], ids=['self-report', 'clipped-self-report', 'no-verdict', 'different-answer'])
async def test_self_report_or_unverified_answer_cannot_create_a_wrong_question(db_factory, response, feedback, excerpt):
    factory, uid, *_ = db_factory
    question = '速度是标量还是向量？'
    cid, (_, qid, mid, aid) = await dialogue(db_factory, ['出一道题。', question, response, feedback])
    wrong = dict(content=question, user_answer=excerpt or response, answer='速度是向量。',
                 evidence_message_ids=[qid, mid, aid])
    async with factory() as db:
        result = await settle_conversation_session(db, uid, cid, provider=FakeProvider(
            lambda *_: {**EMPTY, 'wrong_questions': [wrong]}))
        await db.commit()
        assert result['status'] == 'inconclusive' and result['settled_until_message_id'] == 0
        assert not result['created_wrong_questions'] and not result['created_cards']
        assert await db.scalar(select(WrongQuestion)) is None
        assert await db.scalar(select(ReviewSchedule)) is None


async def test_partial_retry_rewords_wrong_question_but_does_not_duplicate_or_reschedule(db_factory):
    factory, uid, *_ = db_factory
    question, restatement = '速度和速率如何区分？', '速度与速率哪个有方向？'
    response, answer = '速度是标量，速率是向量。', '速度是向量，速率是标量。'
    cid, (_, qid, mid, aid) = await dialogue(db_factory, [
        '请出一道向量和标量的题。', f'{question}换句话说，{restatement}', response, f'回答不正确。{answer}',
    ])
    wrong = {'content': question, 'user_answer': response, 'answer': answer,
             'knowledge_point': '标量和向量', 'evidence_message_ids': [qid, mid, aid]}
    replies = iter([
        {**EMPTY, 'cards': [{}], 'wrong_questions': [wrong], 'chapter_state': {'mastered_points': ['无依据']}},
        {**EMPTY, 'cards': [card(mid)], 'wrong_questions': [wrong, {'answer': '缺少题干'}]},
        {**EMPTY, 'wrong_questions': [{**wrong, 'content': restatement}]},
    ])
    provider = FakeProvider(lambda *_: next(replies))
    async with factory() as db:
        first = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert first['status'] == 'partial' and len(first['created_wrong_questions']) == 1
        assert first['created_wrong_questions'][0]['evidence_message_ids'] == [qid, mid, aid]
        assert await db.scalar(select(ChapterLearningState)) is None
        assert (await get_conversation_settlement(db, uid, cid))['unsettled_message_count'] == 4
        schedule = await db.scalar(select(ReviewSchedule))
        schedule.status, schedule.is_archived = 'skipped', True
        await db.commit()
        second = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert second['status'] == 'partial' and second['settled_until_message_id'] == 0
        assert not second['created_cards'] and not second['created_wrong_questions']
        last = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert last['status'] == 'settled' and last['settled_until_message_id'] == aid
        assert last['already_saved'] == 1 and not last['created_wrong_questions']
        assert len(provider.calls) == 3
    async with factory() as db:
        for table in (WrongQuestion, Question, ReviewSchedule):
            assert await db.scalar(select(func.count()).select_from(table)) == 1
        schedule = await db.scalar(select(ReviewSchedule))
        assert schedule.is_archived and schedule.status == 'skipped'
        assert await db.scalar(select(AnkiCard)) is None


async def test_window_failure_preserves_old_cursor_and_rechecks_only_visible_evidence(db_factory):
    factory, uid, *_ = db_factory
    cid, ids = await conversation(db_factory, count=28)
    async with factory() as db:
        db.add(ConversationSummary(user_id=uid, conversation_id=cid, settled_until_message_id=ids[1],
                                   covers_until_message_id=ids[-1], digest_until_message_id=ids[-1]))
        (await db.get(ChatMessage, ids[2])).content = GAP
        await db.commit()
        proposal = {**EMPTY, 'cards': [card(ids[2])]}
        provider = FakeProvider(lambda _, i: EMPTY if i == 1 else proposal)
        res = await settle_conversation_session(db, uid, cid, provider=provider)
        assert res['status'] == 'inconclusive' and not res['created_cards']
        await db.commit()
        assert len(provider.calls) == 2 and GAP not in provider.calls[1]

        # A re-endorsed card alone is insufficient if the last window omits the wrong-question review.
        provider = FakeProvider(lambda _, i: proposal if i == 1 else {'cards': proposal['cards'], 'memories': []})
        res = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert len(provider.calls) == 2 and proposal['cards'][0]['front'] in provider.calls[1]
        assert res['status'] == 'inconclusive' and not res['created_cards']
        assert await db.scalar(select(AnkiCard)) is None
        assert await db.scalar(select(ReviewSchedule)) is None
        summary = await db.scalar(select(ConversationSummary))
        assert summary.settled_until_message_id == ids[1]
        assert summary.covers_until_message_id == summary.digest_until_message_id == ids[-1]

        provider = FakeProvider(lambda *_: proposal)
        res = await settle_conversation_session(db, uid, cid, provider=provider)
        await db.commit()
        assert len(provider.calls) == 2 and proposal['cards'][0]['front'] in provider.calls[1]
        assert res['status'] == 'settled' and len(res['created_cards']) == 1
        assert res['created_cards'][0]['evidence_message_ids'] == [ids[2]]
        await db.refresh(summary)
        assert summary.settled_until_message_id == ids[-1]
        assert summary.covers_until_message_id == summary.digest_until_message_id == ids[-1]


async def test_concurrent_partial_write_and_late_source_edit_are_rechecked_under_lock(db_factory):
    """The second caller must skip before inference; a subsequent source edit fences retraction."""
    factory, uid, *_ = db_factory
    cid, (mid, aid) = await conversation(db_factory)
    async with factory() as slow:
        duplicate = FakeProvider(lambda *_: {**EMPTY, 'cards': [card(mid)]})

        async def reply(**kwargs):
            assert not slow.in_transaction()
            async with factory() as fast:
                result = await settle_conversation_session(fast, uid, cid, provider=duplicate)
                assert result['status'] == 'skipped'
                await fast.commit()
            return json.dumps({**EMPTY, 'cards': [{**card(mid), 'front': '向量是否带有方向？'}]})

        provider = SimpleNamespace(chat=AsyncMock(side_effect=reply))
        result = await settle_conversation_session(slow, uid, cid, provider=provider)
        await slow.commit()
        provider.chat.assert_awaited_once()
        assert not duplicate.calls
        assert result['status'] == 'settled' and result['already_saved'] == 0
        card_id = (await slow.scalars(select(AnkiCard.id))).one()
        assert [c['id'] for c in result['created_cards']] == [card_id]
        async with factory.begin() as db:
            msg = ChatMessage(conversation_id=cid, role='user', content='你误判了，我说的是向量有方向。')
            db.add(msg)

        async def corrected(**kwargs):
            async with factory.begin() as db:
                (await db.get(ChatMessage, msg.id)).content = '继续讨论向量'
            return json.dumps({**EMPTY, 'retract_card_ids': [card_id], 'retract_reason': '误判'})

        result = await settle_conversation_session(slow, uid, cid, provider=SimpleNamespace(chat=corrected))
        await slow.commit()
        assert result['status'] == 'inconclusive' and not result['retracted_card_ids']
        summary = await slow.scalar(select(ConversationSummary))
        assert summary.settled_until_message_id == summary.digest_until_message_id == aid
        assert (await slow.scalar(select(AnkiCard))).retracted_at is None


async def test_realtime_requires_verbatim_gap_from_the_owned_turn_and_survives_rewording(db_factory):
    factory, uid, *_ = db_factory
    cid, (mid, _) = await conversation(db_factory)
    item = {'front': '如何区分向量和标量？', 'back': '向量有方向而标量没有方向。', 'topic': '标量与向量'}
    async with factory() as db:
        async def capture(evidence, *, turn='turn-0', text=GAP):
            model = FakeProvider(lambda *_: json.dumps([{**item, 'evidence': evidence}]))
            result = await capture_realtime_self_reported_gaps(
                text, '准确地说，向量有方向。', cid, db, uid, turn_id=turn,
                create_provider_fn=AsyncMock(return_value=model))
            await db.commit()
            return result

        for quote in ('', '刚才的坐标练习', '我忘了速度公式', ['弄混了']):
            assert not await capture(quote)
        assert not await capture('弄混了', turn='missing')
        assert not await capture('弄混了', text=GAP + '新增一句')
        assert len(await capture('我总把向量和标量弄混了')) == 1
        result = await settle_conversation_session(db, uid, cid, provider=FakeProvider(
            lambda *_: {**EMPTY, 'cards': [card(mid)]}))
        await db.commit()
        assert result['already_saved'] == 1 and not result['created_cards']
        saved = await db.scalar(select(AnkiCard))
        saved_id = saved.id
        db.add(ChatMessage(conversation_id=cid, role='user', content='你误判了，我说的是链式法则。'))
        await db.commit()
        retract = FakeProvider(lambda *_: {**EMPTY, 'retract_card_ids': [saved_id], 'retract_reason': '向量误判'})
        result = await settle_conversation_session(db, uid, cid, provider=retract)
        assert result['status'] == 'inconclusive' and not result['retracted_card_ids']
        await db.commit()
        assert (await db.get(AnkiCard, saved_id)).retracted_at is None
        db.add(ChatMessage(conversation_id=cid, role='user', content='不要撤回向量那张卡，并不是误判。'))
        await db.commit()
        result = await settle_conversation_session(db, uid, cid, provider=retract)
        assert result['status'] == 'inconclusive' and not result['retracted_card_ids']


async def test_model_cannot_recast_a_learner_correction_as_an_error(db_factory):
    factory, uid, *_ = db_factory
    cid, (mid, _) = await conversation(db_factory, '我并没有弄混向量和标量，向量有方向。')
    async with factory() as db:
        result = await settle_conversation_session(db, uid, cid, provider=FakeProvider(
            lambda *_: {**EMPTY, 'cards': [{**card(mid), 'distill_tier': 'explicit_self_report'}]}))
        await db.commit()
        assert result['status'] == 'inconclusive'
        assert not result['created_cards'] and await db.scalar(select(ReviewSchedule)) is None


@pytest.mark.parametrize('text,value,evidence,category,kind', [
    ('我喜欢先看例子', '我喜欢先背公式', '我喜欢先看例子', 'preference', 'stated'),
    ('我不喜欢先看例子', '喜欢先看例子', '喜欢先看例子', 'preference', 'stated'),
    ('如果我喜欢图解，应该怎么学？', '我喜欢图解', '我喜欢图解', 'style', 'stated'),
    ('我开始学习第二章', '我掌握了第二章', '我开始学习第二章', 'goal', 'stated'),
    ('我正在学向量', '我准备转行向量数据库开发', '我正在学向量', 'goal', 'inferred'),
    ('这次我弄混了向量', '这次我弄混了向量', '弄混了向量', 'weakness', 'stated'),
])
async def test_quote_or_goal_overlap_cannot_authorize_a_different_memory(db_factory, text, value, evidence, category, kind):
    factory, uid, *_ = db_factory
    cid, (mid, aid) = await conversation(db_factory, text)
    async with factory.begin() as db:
        row = await db.get(ChatMessage, mid)
        outcome = await _apply_memory_candidate(db, user_id=uid, conversation_id=cid,
            user_rows={mid: row}, assistant_id=aid, corroborating_corpus='向量数据库开发',
            candidate=MemoryCandidate(key='current_topic', value=value, category=category, kind=kind,
                                      evidence_message_ids=[mid], evidence_text=evidence))
        assert outcome == 'observed_tentative'
        memory = await db.scalar(select(UserMemory))
        assert memory.status == memory.review_status == 'tentative' and memory.confirmed_by is None
        assert memory.confidence < 0.78


async def test_do_not_stage_opt_out_or_join_quote_and_value_from_separate_turns(db_factory):
    factory, uid, *_ = db_factory
    cid, (mid, aid) = await conversation(db_factory, '请不要记住我喜欢图解')
    async with factory.begin() as db:
        row = await db.get(ChatMessage, mid)
        candidate = MemoryCandidate(key='format', value='我喜欢图解', kind='stated',
                                    evidence_message_ids=[mid], evidence_text='我喜欢图解')
        assert await _apply_memory_candidate(db, user_id=uid, conversation_id=cid,
            user_rows={mid: row}, assistant_id=aid, candidate=candidate) is None
        assert await db.scalar(select(UserMemory)) is None
        row.content = '我喜欢图解'
        other = ChatMessage(conversation_id=cid, role='user', content='我喜欢练习')
        db.add(other)
        await db.flush()
        candidate.evidence_message_ids.append(other.id)
        candidate.evidence_text = other.content
        outcome = await _apply_memory_candidate(db, user_id=uid, conversation_id=cid,
            user_rows={mid: row, other.id: other}, assistant_id=aid, candidate=candidate)
        assert outcome == 'observed_tentative'


async def test_digest_cannot_confirm_from_truncated_or_outdated_evidence(db_factory, monkeypatch):
    factory, uid, *_ = db_factory
    cid, (mid, _) = await conversation(db_factory, '我喜欢举例')
    payload = {'summary': '喜欢举例', 'memory_candidates': [{
        'key': 'style', 'value': '喜欢举例', 'kind': 'stated',
        'evidence_text': '我喜欢举例', 'evidence_message_ids': [mid],
    }]}
    provider = FakeProvider(lambda *_: payload)
    monkeypatch.setattr('app.ai.factory.AIProviderFactory.create_provider', AsyncMock(return_value=provider))
    async with factory() as db:
        provider.last_response_truncated = True
        with pytest.raises(DigestFormatError):
            await run_conversation_digest(db, uid, cid, force=True)
        provider.last_response_truncated = False

        async def revise(**kwargs):
            async with factory.begin() as editor:
                (await editor.get(ChatMessage, mid)).content = '我不喜欢举例'
            return json.dumps(payload)

        provider.chat = revise
        assert (await run_conversation_digest(db, uid, cid, force=True))['status'] == 'concurrent_digest'
        await db.commit()
        assert await db.scalar(select(ConversationSummary)) is None
        assert await db.scalar(select(UserMemory)) is None
