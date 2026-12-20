"""Replay the lesson-prep counterexamples with real receipts and original answers."""
from datetime import timedelta
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select
import test_g2_open_evidence_f8 as g2
from test_phase3_settlement_continuation import FakeProvider, db_factory  # noqa: F401
from test_settlement_memory_evidence import EMPTY, conversation, dialogue

from app.models.anki import AnkiCard
from app.models.chat import ChatMessage
from app.models.coach import CoachPreference
from app.models.goal import Goal
from app.models.material import Chapter, ChapterLearningState
from app.models.memory import ConversationSummary
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.side_thread import ChatSideThread
from app.services.chapter_continuation_service import (
    build_chapter_continuation_context, get_chapter_learning_state, upsert_chapter_learning_state,
)
from app.services.chat_turn_persistence import capture_realtime_self_reported_gaps
from app.services.chapter_focus_service import build_chapter_focus_context
from app.services.learning_handoff_service import (
    _build_heuristic_handoff, _collect_daily_study_evidence, get_or_generate_auto_daily_handoff,
    read_handoff, refresh_withdrawn_handoff,
)
from app.services.session_settlement_service import _gap_topics, settle_conversation_session
from app.services.side_thread_service import build_side_thread_context_block
from app.utils.utc import utc_now_db


TOPIC = '召回和重排的分工'
FRONT = '召回和重排各自做什么？'
BACK = '重排只能给已有的召回候选排序。'


@pytest.mark.parametrize('text', [
    '同事说：“我把召回和重排搞混了”。请把这段话翻译成英文。',
    '假设我把召回和重排搞混了，你打算用什么反例帮助初学者？',
    '以前我把召回和重排搞混了，现在我知道了，重排只能调整已召回候选的顺序。',
    '我并没有把召回和重排搞混了，重排只能调整候选顺序。',
    '我不确定召回和重排在这篇论文中的时间是分开统计的，图注没有写。',
    '召回和重排的区别我完全清楚，只是缓存淘汰我不太明白。',
])
def test_not_the_learners_gap(text):
    assert not _gap_topics([1], {1: text}, FRONT + BACK)
    assert _gap_topics([1], {1: '我不太明白「重排」的意思。'}, FRONT + BACK)


@pytest.mark.asyncio
@pytest.mark.parametrize('independent', [False, True])
async def test_retraction_rebuilds_chapter_and_handoff_from_live_sources(db_factory, monkeypatch, independent):
    factory, uid, _, chapter = db_factory
    monkeypatch.setattr('app.services.review_auto_tag_service.schedule_anki_auto_tag', lambda *_: None)
    text = '我把召回和重排搞混了，请帮我讲清它们的区别。'
    cid, (mid, _) = await conversation(db_factory, text)
    async with factory() as db:
        provider = FakeProvider(lambda *_: json.dumps([dict(front=FRONT, back=BACK, topic=TOPIC,
                                                            evidence='我把召回和重排搞混了')]))
        card_id, = await capture_realtime_self_reported_gaps(
            text, BACK, cid, db, uid, turn_id='turn-0', create_provider_fn=AsyncMock(return_value=provider))
        await db.commit()
        await settle_conversation_session(db, uid, cid, provider=FakeProvider(lambda *_: EMPTY))
        await db.commit()
        if independent:
            another, (other_mid, _) = await conversation(db_factory, text)
            db.add(AnkiCard(user_id=uid, source='ai', chapter_id=chapter, front=FRONT, back=BACK,
                            evidence_message_ids=[other_mid], source_conversation_id=another))
            await db.flush()
            await upsert_chapter_learning_state(db, user_id=uid, chapter_id=chapter,
                unresolved_confusions=[dict(topic=TOPIC, conversation_id=another, message_ids=[other_mid])],
                pending_checks=[TOPIC, '独立检查'])
        db.add(ChatMessage(conversation_id=cid, role='user', content='你误判了，我说的是同事把召回和重排搞混了。'))
        await db.commit()
        stop = '下一步看截断位置'
        result = await settle_conversation_session(db, uid, cid, provider=FakeProvider(lambda *_: {
            **EMPTY, 'retract_card_ids': [card_id], 'chapter_state': {'current_stop_point': stop,
                'unresolved_confusions': [], 'pending_checks': []}}))
        await db.commit()
        assert result['retracted_card_ids'] == [card_id]
        assert (await db.get(ChatMessage, mid)).content == text
        state = await db.scalar(select(ChapterLearningState))
        assert state.current_stop_point == stop and not state.mastered_points
        assert [g['message_ids'] for g in state.unresolved_confusions] == ([[other_mid]] if independent else [])
        assert state.pending_checks == ([TOPIC, '独立检查'] if independent else [])
        schedule = await db.scalar(select(ReviewSchedule))
        assert (schedule.status == 'pending') == independent
        ctx = await build_chapter_continuation_context(db, user_id=uid, chapter_id=chapter,
                                                       current_conversation_id=None)
        assert (TOPIC in ctx['prompt_block']) == independent
        if not independent:
            card = (await get_or_generate_auto_daily_handoff(db, uid, conversation_id=cid, allow_llm=False))['handoff']
            assert not card['pending_verification'] and stop in card['next_step']
            assert not _build_heuristic_handoff({}, {'pending_verification': [TOPIC], 'next_step': FRONT})['pending_verification']


@pytest.mark.asyncio
async def test_manual_retraction_before_settlement_filters_legacy_mirrors_only(db_factory):
    factory, uid, _, chapter = db_factory
    cid, (mid, _) = await conversation(db_factory)
    async with factory.begin() as db:
        db.add(ConversationSummary(user_id=uid, conversation_id=cid, summary='旧判断：' + TOPIC))
        db.add(ChapterLearningState(user_id=uid, chapter_id=chapter, last_conversation_id=cid,
            pending_checks=[TOPIC, '独立复测'], unresolved_confusions=[
                dict(topic=TOPIC, conversation_id=cid, message_ids=[mid]),
                dict(topic='缓存淘汰', conversation_id=cid, message_ids=[mid]),
            ]))
        db.add(AnkiCard(user_id=uid, chapter_id=chapter, source_conversation_id=cid, source='ai',
                        front=FRONT, back=BACK, evidence_message_ids=[mid], retracted_at=utc_now_db()))
    async with factory() as db:
        state = await get_chapter_learning_state(db, uid, chapter)
        assert [g['topic'] for g in state['unresolved_confusions']] == ['缓存淘汰']
        assert state['pending_checks'] == ['独立复测']
        now = utc_now_db()
        evidence = await _collect_daily_study_evidence(db, uid, goal=None, conversation_id=cid,
            start=now - timedelta(hours=1), end=now + timedelta(hours=1))
        assert TOPIC not in str(evidence)
        view = {'handoff': {'pending_verification': [TOPIC], 'next_step': '先看例题'},
                'next_step_overridden': True, 'auto_next_step': FRONT, 'generated_by': 'heuristic'}
        await refresh_withdrawn_handoff(db, uid, view, evidence)
        assert TOPIC not in str(view) and FRONT not in str(view)
        assert view['handoff']['next_step'] == '先看例题'
        assert view['handoff']['pending_verification'] == ['独立复测', '缓存淘汰']


@pytest.mark.asyncio
async def test_partial_wrong_question_retraction_does_not_publish_chapter_or_lose_other_check(db_factory, monkeypatch):
    factory, uid, _, _ = db_factory
    monkeypatch.setattr('app.services.review_auto_tag_service.schedule_wrong_question_auto_tag', lambda *_: None)
    response = '重排会把缺少的文档从库中找回来。'
    cid, (_, qid, mid, aid) = await dialogue(db_factory, [
        '考考我召回和重排的分工。', FRONT, response, f'回答有误。召回负责找出候选。{BACK}',
    ])
    async with factory() as db:
        initial = await settle_conversation_session(db, uid, cid, provider=FakeProvider(lambda *_: {
            **EMPTY, 'wrong_questions': [dict(content=FRONT, user_answer=response, answer=BACK, knowledge_point=TOPIC,
                                             evidence_message_ids=[qid, mid, aid])],
            'chapter_state': dict(current_stop_point='看文档', pending_checks=[TOPIC, '独立复测'],
                                  unresolved_confusions=[dict(topic=TOPIC, message_ids=[mid, aid])]),
        }))
        await db.commit()
        assert initial['status'] == 'settled'
        wrong, = initial['created_wrong_questions']
        assert wrong['evidence_message_ids'] == [qid, mid, aid]
        wid = wrong['id']
        db.add(ChatMessage(conversation_id=cid, role='user', content='你误判了，我说的是同事把召回和重排搞混了。'))
        await db.commit()
        result = await settle_conversation_session(db, uid, cid, provider=FakeProvider(lambda *_: {
            **EMPTY, 'retract_wrong_question_ids': [wid, 999], 'chapter_state': {'current_stop_point': '不可发布'},
        }))
        await db.commit()
        assert result['status'] == 'partial' and result['settled_until_message_id'] == aid
        assert result['retracted_wrong_question_ids'] == [wid]
        assert (await db.get(WrongQuestion, wid)).retracted_at is not None
        state = await db.scalar(select(ChapterLearningState))
        assert state.current_stop_point == '看文档' and not state.unresolved_confusions
        assert state.pending_checks == ['独立复测']
        assert (await db.scalar(select(ReviewSchedule))).is_archived


@pytest.mark.asyncio
async def test_saved_auto_handoff_revalidates_later_wrong_question_retraction(db_factory):
    factory, uid, material, chapter = db_factory
    cid, _ = await conversation(db_factory)
    now = utc_now_db()
    async with factory.begin() as db:
        goal = Goal(user_id=uid, title='查找问题', material_id=material, status='active')
        source = Question(user_id=uid, chapter_id=chapter, content=FRONT, answer=BACK)
        db.add_all([goal, source])
        await db.flush()
        wrong = WrongQuestion(user_id=uid, question_id=source.id, knowledge_point=TOPIC,
                              source_conversation_id=cid, first_wrong_at=now, last_wrong_at=now)
        db.add(wrong)
    async with factory.begin() as db:
        initial = await get_or_generate_auto_daily_handoff(db, uid, goal_id=goal.id, allow_llm=False, now=now)
        assert TOPIC in initial['handoff']['next_step']
    async with factory.begin() as db:
        (await db.get(WrongQuestion, wrong.id)).retracted_at = now + timedelta(seconds=1)
    async with factory() as db:
        current = await read_handoff(db, uid, goal.id, now=now + timedelta(seconds=2))
        assert current['handoff'] and TOPIC not in str(current['handoff'])
        assert not db.dirty


@pytest.mark.asyncio
async def test_recent_side_thread_respects_both_opt_outs(db_factory):
    factory, uid, *_ = db_factory
    cid, _ = await conversation(db_factory)
    other, _ = await conversation(db_factory)
    async with factory.begin() as db:
        row = ChatSideThread(user_id=uid, conversation_id=cid, term='私有词', resolution_summary='解释',
                             inject_main_context=False, status='needs_review')
        db.add(row)
        await db.flush()
        for target in (cid, other, None):
            assert not await build_side_thread_context_block(db, uid, target)
        row.inject_main_context = True
        db.add(CoachPreference(user_id=uid, cross_conversation_enabled=False))
        await db.flush()
        assert '私有词' in await build_side_thread_context_block(db, uid, cid)
        assert not await build_side_thread_context_block(db, uid, other)


@pytest_asyncio.fixture
async def textbook():
    case = g2.G2OpenEvidenceF8Tests()
    await case.asyncSetUp()
    try:
        yield case
    finally:
        await case.asyncTearDown()


SUM = '分量相乘再求和，结果是一个标量'
ZERO = '正交向量的点积为零'
COMMUTE = '交换两个向量不改变点积'
CANCEL = '正负乘积大小相等可抵消'


async def answer(db, t, i, text, rubric, *, error=None):
    turn = await t._add_practice_turn(db, conv_id=t.conv_id, answer=text)
    chapter = await db.get(Chapter, t.chapter_id)
    result = await g2.record_coach_practice_result(db, t.uid, t.conv_id, turn, {
        'question': '请解释点积的计算方法和几何边界。', 'user_answer': text, 'goal_id': t.goal_id,
        'concept_id': t.concept_id, 'chapter_id': chapter.id, 'reference_quote': chapter.content,
        'reference_answer': SUM, 'verdict': 'wrong' if error else 'partial', 'confidence': 'high',
        'hint_exposure': 'none', 'attempt_id': f'trial-{i}', 'turn_seq': i,
        'observed_at': t.base_now + timedelta(minutes=i), 'misconception_key': error,
        'facets': [{'facet': 'mechanism', 'verdict': 'contradicted' if error else 'covered',
                    'attributed_to': 'learner', 'evidence_quote': text}],
        'rubric_points': [dict(point_id=pid, label=label, status=status) for pid, label, status in rubric],
    })
    assert result['recorded'] and result['durable_diagnostic_allowed'], result
    return result['event_id']


async def move(db, t):
    return await g2.teaching_move(db, t.uid, goal_id=t.goal_id, task_id=None, adjustment=None,
                                  topic='解释点积', now=t.base_now + timedelta(days=1))


@pytest.mark.asyncio
async def test_split_explanations_are_not_new_omissions_or_a_verified_pass(textbook):
    t = textbook
    async with t.sessions() as db:
        first = await answer(db, t, 1, '两个非零向量如果互相垂直，它们的点积就等于零。',
                             [('sum', SUM, 'omitted'), ('zero', ZERO, 'covered')])
        assert (await move(db, t))['target_uncovered_points'] == ['sum']
        second = await answer(db, t, 2, '先把两个向量相同位置的数相乘，再把乘积加起来就得到一个标量。',
                              [('sum', SUM, 'covered'), ('zero', ZERO, 'omitted')])
        signal = await move(db, t)
        assert signal['target_uncovered_points'] == [] and not signal['can_claim_independent']
        assert {r['point_id']: r['basis_event_id'] for r in signal['rubric_evidence']} == {'zero': first, 'sum': second}
        await g2.revoke_coach_practice_evidence(db, t.uid, event_id=first)
        assert (await move(db, t))['target_uncovered_points'] == ['zero']
        await t._assert_no_l2_or_fsrs_writes(db)


@pytest.mark.asyncio
async def test_same_name_different_claim_is_not_a_repair(textbook):
    t = textbook
    async with t.sessions() as db:
        async def triage():
            return await g2.evaluate_concept_review_triage(db, t.uid, concept_id=t.concept_id,
                scope_key=f'goal:{t.goal_id}', now=t.base_now + timedelta(minutes=15))

        (await db.get(Chapter, t.chapter_id)).content += f'{CANCEL}；{COMMUTE}。'
        await answer(db, t, 1, '点积为零要求每一对分量的乘积都得是零。',
                     [('cancel', CANCEL, 'contradicted')], error='all_products_zero')
        await answer(db, t, 2, '因为只要有一项乘积非零，点积也就不可能等于零。',
                     [('cancel', CANCEL, 'contradicted')], error='zero_required_in_each_term')
        assert (await triage())['triage'] == 'repair'
        await answer(db, t, 3, '把向量左右互换后每一项乘积不变，所以和也不变。', [('cancel', COMMUTE, 'covered')])
        assert (await triage())['triage'] == 'repair'
        signal = await move(db, t)
        assert signal['consecutive_contradictions'] == 2 and signal['target_contradicted_points'] == ['cancel']
        await db.commit()
        ctx = await build_chapter_focus_context(db, user_id=t.uid, chapter_id=t.chapter_id, teaching_move=signal)
        assert '待辨别的教材要点：' + CANCEL in ctx['source_block']
        assert '待辨别的教材要点：' + COMMUTE not in ctx['source_block']
        await answer(db, t, 4, '一个乘积是三另一个是负三，正负两项加在一起就变成零。', [('sum0', CANCEL, 'covered')])
        assert (await triage())['triage'] == 'normal'
        assert (await move(db, t))['consecutive_contradictions'] == 0
        await t._assert_no_l2_or_fsrs_writes(db)


@pytest.mark.asyncio
async def test_ungraded_correction_abstains_and_changed_original_invalidates_l1(textbook):
    t = textbook
    async with t.sessions() as db:
        await answer(db, t, 1, '把向量拼起来，结果就是一个更长的向量。',
                     [('sum', SUM, 'contradicted')], error='concatenate')
        assert (await move(db, t))['move'] == 'contrastive_examples'
        correction = await g2.teaching_move(db, t.uid, goal_id=t.goal_id, task_id=None, adjustment=None,
            topic='我只是转述同事的说法，点积并不是拼接。', now=t.base_now + timedelta(minutes=10))
        assert correction['questions'] == 0 and 'basis_event_id' not in correction
        msg = await db.scalar(select(ChatMessage).where(ChatMessage.role == 'user'))
        msg.content = '已编辑，原回答不再可查。'
        await db.flush()
        assert 'basis_event_id' not in await move(db, t)
        await t._assert_no_l2_or_fsrs_writes(db)


@pytest.mark.asyncio
async def test_distinct_numerical_slips_do_not_accumulate_as_formula_errors(textbook):
    t = textbook
    async with t.sessions() as db:
        (await db.get(Chapter, t.chapter_id)).content += '3+8=11；10+6=16。'
        for i, (calculation, expected) in enumerate([('3+8=12', '3+8=11'), ('10+6=15', '10+6=16')], 1):
            await answer(db, t, i, f'我先把对应坐标相乘，再把这两项相加，算出{calculation}。',
                         [('sum', SUM, 'covered'), ('value', expected, 'contradicted')], error='numerical')
        signal = await move(db, t)
        assert signal['consecutive_contradictions'] == 1 and signal['target_covered_points'] == ['sum']
        assert signal['move'] == 'contrastive_examples'
