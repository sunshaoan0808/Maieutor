"""PC-17/18: actual bank delivery -> submitted answer -> rendered feedback -> next check."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.coach import CoachPreference
from app.models.concept import Concept, ConceptLink
from app.models.learning_event import LearningEvent
from app.models.material import Chapter
from app.models.question import Question
from app.routers.chat import ChatRequest, _ChatPromptParts, assemble_chat_prompt_with_budget, chat_send_sync
from app.services import chat_question_sets as cards
from app.services import g7_chat_service
from app.services.g7_evidence_service import _bank_method
from app.services.coach_answer_feedback import record_coach_practice_result, undo_coach_practice
from app.services.coach_learning_service import build_teaching_feedback_loop_report
from app.services.context_builder import ContextBuilder
from app.services.learning_event_service import record_learning_event
from app.services.g7_chat_service import prepare_feedback, record_chat_receipt, turn_metadata
from app.services.teaching_feedback_loop_service import evaluate_layer2_task_type_observation, pair_execution_receipts
from app.utils.utc import utc_now_db
from test_first_party_outcome_loop import (  # noqa: F401
    bank, clock, isolated_database_url, migrated_database, migrated_database_url, site, submission,
)
from test_g2_prompt_assembler_chat import _make_sync_provider, _sample_session_context
from test_g7_metacognition_and_metrics import _posttest, _receipt


async def exercises(site, bank):
    async with site.sessions.begin() as db:
        conv = ChatConversation(user_id=1, title='类型与值')
        other = Concept(user_id=1, name='索引异常', name_normalized='索引异常', review_status='confirmed')
        db.add_all([other, conv])
        await db.flush()
        items = []
        for contrast in (False, True):
            for index, (cid, error, left, right, reason) in enumerate([
                (bank.concept_id, 'ValueError', "int('x')", 'int([])', '字符串的值不合法'),
                (other.id, 'IndexError', '[1][2]', "{}['k']", '序列的下标超出范围'),
            ]):
                if contrast:
                    left, right = left.replace('x', 'z').replace('[2]', '[3]'), right.replace('[]', '{}').replace('k', 'n')
                explanation = (f'{left} 会触发 {error}，因为{reason}；{right} 则不会触发 {error}，违反的是另一个条件。'
                               if contrast else f'因为{reason}，因此这里会触发 {error}。')
                drill = Question(user_id=1, chapter_id=bank.chapter_id, question_type='choice', difficulty=3,
                                 content=f'哪个表达式会抛出 {error}？第 {int(contrast)+1} 组',
                                 options=[f'A. {left}', f'B. {right}'], answer='A', explanation=explanation)
                check = Question(user_id=1, chapter_id=bank.chapter_id, question_type='fill_blank', difficulty=3,
                                 content=f'{left.replace("z", "xyz").replace("x", "abc").replace("[1]", "[0]")} 的异常名称？',
                                 answer=error)
                db.add_all([drill, check])
                await db.flush()
                for q in (drill, check):
                    db.add(ConceptLink(user_id=1, concept_id=cid, target_type='question', target_id=q.id, link_type='covers'))
                items.append((drill, check, error if contrast or index else 'TypeError'))
        return conv.id, items


async def give_feedback(site, bank, conv_id, question, hint='none', *, intervening_help=False):
    async with site.sessions() as db:
        created = await cards.create_submittable_question_set(db, 1, conv_id, title='辨析异常', questions=[{
            'id': 1, 'text': question.content, 'format': 'single_choice', 'options': question.options,
            'binding': {'kind': 'summary_cited', 'task_id': bank.task_id, 'question_id': question.id,
                        'chapter_id': bank.chapter_id, 'material_id': bank.material_id, 'hint_exposure': hint,
                        'content_revision': cards._content_revision(question)},
        }])
        await db.commit()
        created.pop('block')
        await cards.record_question_display(db, 1, cards.DisplayQuestionRequest(**created, question_id=1))
        if intervening_help:
            db.add(ChatMessage(conversation_id=conv_id, role='assistant', content='先看参数的类型，再核对它的值。'))
            await db.commit()
        aid = str(uuid4())
        body = cards.SubmitQuestionSetRequest(**created, items=[{'question_id': 1, 'answer_text': 'B',
                                                               'hint_exposure': 'none', 'attempt_id': aid}])
        receipt = (await cards.submit_question_set_answers(db, 1, body))['results'][0]
        assert not receipt['l2_credited'] and question.explanation in receipt['feedback_text']
        assert (await cards.submit_question_set_answers(db, 1, body))['results'][0]['idempotent_replay']
        return receipt, dict(**created, question_id=1, feedback_attempt_id=aid)


async def report(db, bank):
    return await build_teaching_feedback_loop_report(
        db, 1, task_type='discrimination', difficulty_band='medium', hint_exposure='none',
        current_strategy='explain_first', outcome_type='objective_answer')


@pytest.mark.asyncio
async def test_intervening_help_prevents_unaided_inference(site, bank):
    conv_id, items = await exercises(site, bank)
    receipt, _ = await give_feedback(site, bank, conv_id, items[0][0], intervening_help=True)
    assert receipt['hint_exposure'] == 'unknown' and not receipt['l2_credited']


def test_method_label_and_unrelated_examples_are_not_an_executed_comparison():
    q = Question(question_type='choice', content='Which call raises ValueError?',
                 options=["A. int('x')", 'B. int([])'], answer='A')
    for text in ('我使用了正反对照。', '请留意两个条件。',
                 "int('x') 会触发 ValueError，因为值不合法；int([]) 也会触发 ValueError。",
                 "int('x') 不会触发 ValueError，因为值不合法；int([]) 会触发 ValueError。",
                 "int('x') 会触发 ValueError，因为值不合法；另一个示例不会触发 ValueError。"):
        assert _bank_method(q, text) is None


def test_comparison_requires_matching_concepts_scope_and_last_exposure():
    receipts, tests = [], []
    for i, passed in enumerate((False, True, True, True, False, False)):
        attrs = dict(capability_id=i % 2 + 1, material_id=15, source_question_id=i+1)
        receipts.append(replace(_receipt(f'r{i}', offset_hours=i*3, task_type='discrimination',
                                          strategy='explain_first' if i < 2 else 'contrastive_examples'), **attrs))
        tests.append(replace(_posttest(f'p{i}', passed=passed, offset_hours=i*3+2),
                             **{**attrs, 'source_question_id': i+20}))

    def observe(rs, ps):
        return evaluate_layer2_task_type_observation(pair_execution_receipts(rs, ps), user_id=1,
            task_type='discrimination', difficulty_band='medium', hint_exposure='none',
            current_strategy='explain_first', outcome_type='independent_retest')

    assert observe(receipts[:4], tests[:4]).single_trial_suggestion.suggested_strategy == 'contrastive_examples'
    assert observe(receipts, tests).status == 'stopped_by_counter_evidence'
    assert not observe(receipts[1:4], tests[:4]).single_trial_suggestion
    assert not observe(receipts[:4], tests[:3]).single_trial_suggestion
    assert not observe(receipts[:3] + [replace(receipts[3], scope_key='goal:8', goal_id=8)],
                       tests[:3] + [replace(tests[3], scope_key='goal:8', goal_id=8)]).single_trial_suggestion
    for changes in ({'difficulty_band': 'hard'}, {'hint_exposure': 'unknown'}, {'answer_revealed_before_attempt': True}):
        latest = replace(receipts[3], receipt_id='newer', occurred_at=receipts[3].occurred_at + timedelta(minutes=1), **changes)
        assert not observe([*receipts[:4], latest], tests[:4]).single_trial_suggestion
    assert not observe(receipts[:4], [*tests[:3], replace(tests[3], answer_revealed_before_attempt=True)]).single_trial_suggestion


@pytest.mark.asyncio
async def test_visible_bank_explanations_reach_next_chat_only_with_live_comparable_sources(site, bank, clock, monkeypatch):
    cid, items = await exercises(site, bank)
    clock.advance(-10)
    monkeypatch.setattr(cards, 'utc_now_db', clock.now)
    questions = await site.questions(bank)
    for drill, check, answer in items:
        receipt, display = await give_feedback(site, bank, cid, drill)
        async with site.sessions() as db:
            for _ in range(2):
                await cards.record_question_display(db, 1, cards.DisplayQuestionRequest(**display))
        clock.advance(1)
        resp = await site.submit(bank, submission(questions[check.id], answer=answer))
        assert resp.status_code == 200, resp.text
        clock.advance(1)
    async with site.sessions() as db:
        result = await report(db, bank)
        assert [r['strategy'] for r in result['pairing']['attributions']].count('contrastive_examples') == 2
        trial = result['layer2_observation']['single_trial_suggestion']
        assert trial['suggested_strategy'] == 'contrastive_examples' and trial['baseline_pass_rate_pct'] == 50
        assert len(trial['evidence_event_ids']) == 2 and trial['reversible']
        assert not (await build_teaching_feedback_loop_report(db, 2))['pairing']['attributions']
        basis = await db.scalar(select(LearningEvent.id).where(LearningEvent.event_type == 'outcome.objective_assessed',
            LearningEvent.event_data['concept_ids'][0].as_integer() == bank.concept_id).order_by(LearningEvent.id.desc()))
        ctx = dict(goal_summary=dict(id=bank.goal_id), teaching_move=dict(move='worked_example',
                   concept_id=bank.concept_id, basis_event_id=basis, task_type='discrimination'))
        async def suggested(message):
            turn = turn_metadata(ctx, message)
            await prepare_feedback(db, 1, turn, move='worked_example', message=message)
            return turn.prompt

        assert not await suggested('这次想自己推导')
        assert '用正反例辨析' in await suggested('继续')
        turn = turn_metadata(ctx, '继续')
        await prepare_feedback(db, 1, turn, move='worked_example', message='继续')
        assert '仅本次' in turn.prompt and '撤销' in turn.prompt
        parts = _ChatPromptParts(chat_mode='coach', message='继续', session_context=_sample_session_context(
            move='worked_example'), g7_turn=turn)
        kwargs = dict(parts=parts, context_builder=ContextBuilder(), provider=_make_sync_provider(),
                      current_message={'role': 'user', 'content': '继续'})
        full, _, diag = assemble_chat_prompt_with_budget(**kwargs)
        assert turn.prompt in full
        small, _, tight = assemble_chat_prompt_with_budget(**kwargs, token_budget_override=diag['estimated_tokens']-20)
        assert 'g7_feedback' in tight['dropped_fragments'] and '仅本次' not in small
        assert 'move_policy' in tight['included_fragments']
        async with db.begin_nested() as sp:
            await record_learning_event(db, 1, 'teaching.evidence.revoked', source='coach_chat',
                                        payload={'subsequent_event_id': trial['evidence_event_ids'][0]})
            assert not await suggested('继续')
            await sp.rollback()
        async with db.begin_nested() as sp:
            db.add(CoachPreference(user_id=1, cross_conversation_enabled=False))
            await db.flush()
            assert not await suggested('继续')
            await sp.rollback()
        async with db.begin_nested() as sp:
            check = await db.get(Question, items[-1][1].id)
            check.difficulty = 5
            await db.flush()
            assert not await suggested('继续')
            await sp.rollback()
        async with db.begin_nested() as sp:
            correction = turn_metadata(ctx, '之前说我适合正反例是误会')
            await record_chat_receipt(db, 1, turn_id=str(uuid4()), conversation_id=cid, turn=correction,
                                      diag={}, model='first', completed=True, entry='coach_chat')
            prompt = await suggested('继续')
            assert '学生纠正' in prompt and '仅本次' not in prompt
            await sp.rollback()
        provider = _make_sync_provider(reply='能读到字符串和能转换为整数是两个不同条件。')
        with patch('app.routers.chat.AIProviderFactory.create_provider', AsyncMock(return_value=provider)):
            for first in (True, False):
                result = await chat_send_sync(ChatRequest(message='继续辨析 Python conversion 的异常类型', chat_mode='coach'),
                                              db, SimpleNamespace(id=1))
                assert '不同条件' in result.reply
                prompt = provider.chat.call_args.kwargs['system_prompt']
                assert ('用正反例辨析' in prompt) is first
                assert "int('z')" not in prompt
        await undo_coach_practice(db, 1, event_id=receipt['learning_event_id'])
        assert not (await report(db, bank))['layer2_observation']['single_trial_suggestion']
        await db.rollback()
        source = await db.get(Question, items[-1][0].id)
        source.explanation = '更新后的题库不再有这组对照。'
        await db.flush()
        assert not (await report(db, bank))['layer2_observation']['single_trial_suggestion']


@pytest.mark.asyncio
async def test_not_shown_and_unknown_or_revealed_help_do_not_count(site, bank, clock, monkeypatch):
    cid, items = await exercises(site, bank)
    clock.advance(-10)
    monkeypatch.setattr(cards, 'utc_now_db', clock.now)
    questions = await site.questions(bank)
    for (drill, check, answer), hint in zip(items, ('none', 'unknown', 'solution_revealed', 'light')):
        receipt, display = await give_feedback(site, bank, cid, drill, hint=hint)
        if hint != 'none':
            async with site.sessions() as db:
                await cards.record_question_display(db, 1, cards.DisplayQuestionRequest(**display))
        clock.advance(1)
        assert (await site.submit(bank, submission(questions[check.id], answer=answer))).status_code == 200
        clock.advance(1)
    async with site.sessions() as db:
        data = await report(db, bank)
        assert not data['layer2_observation']['single_trial_suggestion']
        assert [(a['strategy'], a['hint_exposure']) for a in data['pairing']['attributions']] == [('contrastive_examples', 'light')]


@pytest.mark.asyncio
async def test_self_check_after_independent_result_is_an_observation_not_extra_credit(site, bank, clock):
    clock.advance(-2)
    questions = await site.questions(bank)
    correct = await site.submit(bank, submission(questions[bank.initial_id], answer='B'))
    assert correct.json()['passed']
    async with site.sessions() as db:
        chapter = await db.get(Chapter, bank.chapter_id)
        chapter.content = '类型符合但输入值不合法时引发数值错误。'
        conv = ChatConversation(user_id=1, material_id=bank.material_id, chapter_id=bank.chapter_id)
        db.add(conv)
        await db.flush()
        check = dict(counterexample="我把输入换成字符串'xyz'", verification='执行转换时触发了ValueError',
                     revision='所以我改判，字符串也不一定能转为整数')
        question = '你能检验自己的判断吗？'
        text = '，'.join(check.values()) + '。'
        async def evaluate(prompt):
            tid = str(uuid4())
            db.add_all([ChatMessage(conversation_id=conv.id, role='assistant', content=prompt),
                        ChatMessage(conversation_id=conv.id, role='user', turn_id=tid, content=text),
                        ChatTurn(id=tid, user_id=1, conversation_id=conv.id, request_hash=tid, status='completed',
                                 updated_at=utc_now_db())])
            await db.flush()
            return await record_coach_practice_result(db, 1, conv.id, tid, dict(
                question=question, user_answer=text, concept_id=bank.concept_id, goal_id=bank.goal_id,
                chapter_id=bank.chapter_id, confidence='high', hint_exposure='none', verdict='correct',
                reference_quote=chapter.content, reference_answer='输入值不合法时引发数值错误', self_check=check,
                facets=[dict(facet='counterexample', attributed_to='learner', verdict='covered', evidence_quote=text)]))

        async def guidance(row):
            ctx = dict(goal_summary=dict(id=bank.goal_id), teaching_move=dict(move='fade_support',
                       concept_id=bank.concept_id, basis_event_id=row['event_id']))
            turn = turn_metadata(ctx, '继续验证')
            await prepare_feedback(db, 1, turn, move='fade_support', message='继续验证')
            return turn.prompt

        result = await evaluate(question)
        assert not result['is_independent'] and result['does_not_alter_l2_or_fsrs']
        assert '反例、验证过程与改判' in await guidance(result)
        await undo_coach_practice(db, 1, event_id=result['event_id'])
        assert not await guidance(result)
        parrot = await evaluate('示范：' + text + question)
        assert not parrot['facets'] and not await guidance(parrot)
        assert len((await db.scalars(select(LearningEvent).where(
            LearningEvent.event_type == 'outcome.objective_assessed'))).all()) == 1


@pytest.mark.asyncio
async def test_temporary_veto_expires_at_local_midnight_and_correction_survives_replay(site, bank, monkeypatch):
    ctx = dict(goal_summary=dict(id=bank.goal_id), teaching_move=dict(move='worked_example', concept_id=bank.concept_id))
    now = utc_now_db().replace(hour=15, minute=58)
    monkeypatch.setattr(g7_chat_service, 'utc_now_db', lambda: now)
    monkeypatch.setattr('app.services.learning_event_service.utc_now_db', lambda: now)
    async with site.sessions.begin() as db:
        db.add(CoachPreference(user_id=1, time_zone='Asia/Shanghai'))

    async def record(msg, tid):
        async with site.sessions.begin() as db:
            await record_chat_receipt(db, 1, turn_id=tid, conversation_id=1, turn=turn_metadata(ctx, msg),
                                      diag={}, model='old', completed=True, entry='coach_chat')

    async def next_prompt(msg):
        async with site.sessions() as db:
            turn = turn_metadata(ctx, msg, conversation_id=2)
            await prepare_feedback(db, 1, turn, move='worked_example', message=msg)
            return turn.prompt

    tid = str(uuid4())
    await record('今天不用图', tid)
    assert '今日要求' in await next_prompt('下一步')
    now += timedelta(minutes=3)
    assert not await next_prompt('用图示给我看看')
    await record('之前说我适合图解是误会', str(uuid4()))
    now += timedelta(days=1)
    await record('今天不用图', tid)
    prompt = await next_prompt('接着讲')
    assert '否认' in prompt and '今日要求' not in prompt
    assert turn_metadata(ctx, '翻译“我适合图解是误会”').denied_method is None
