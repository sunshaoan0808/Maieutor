"""A chapter reference belongs to the learner's actual passage, not a fixed prefix."""
from datetime import timedelta

import pytest
from sqlalchemy import select
import test_g2_open_evidence_f8 as f8
from test_phase3_settlement_continuation import db_factory  # noqa: F401

from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, ChapterLearningState
from app.services.chapter_focus_service import build_chapter_focus_context
from app.services.chapter_source import focused_chapter_excerpt
from app.services.coach_answer_feedback import record_coach_practice_result
from app.services.learning_session_context import build_learning_session_context


RULE = '只有各段耗时相同，才能直接按路段数量比较。'
CHAPTER = ('开篇介绍。\n' * 3400 + '\n### 3.2.4 路段与耗时\n\n' + RULE
           + '\n|路线|分钟|\n|---|---|\n| A | 10 |\n\n' + '下一节的文字。\n' * 2000)


@pytest.mark.parametrize('query', ['3.2.4 为什么？', '解释路段与耗时', '“各段耗时相同”是什么意思'])
def test_source_window_keeps_condition_and_table(query):
    result = focused_chapter_excerpt(CHAPTER, query, max_chars=2000)
    assert result in CHAPTER and len(result) <= 2000
    assert RULE in result and '|路线|分钟|' in result and '| A | 10 |' in result


def test_ambiguous_heading_does_not_pick_an_arbitrary_rule():
    text = CHAPTER + '\n### 3.2.4 不同教材\n' + '另一本书' * 500
    result = focused_chapter_excerpt(text, '3.2.4', max_chars=500)
    assert RULE not in result and '\n…\n' in result and len(result) <= 500


def test_selected_row_and_code_keep_their_context():
    table = '|路段|通行时间（分钟）|\n|---|---|\n' + '|路段 A| 7 |\n' * 8 + '|最后一条连接线| 8 |\n'
    code = '```python\nif flag:\n    print(1)\n\nelse:\n    print(2)\n```'
    source = '前言\n' * 75 + table + '\n' + code + '\n' + '尾注\n' * 100
    assert table.strip() in focused_chapter_excerpt(source, '请解释“最后一条连接线”', max_chars=220)
    assert code in focused_chapter_excerpt(source, '为什么有 `print(2)`？', max_chars=80)


@pytest.mark.asyncio
async def test_resume_locates_source_before_optional_diagram_and_respects_opt_out(db_factory):
    factory, uid, mid, cid = db_factory
    async with factory.begin() as db:
        chapter = await db.get(Chapter, cid)
        chapter.content = CHAPTER
        chapter.mindmap_source = '旧图' * 1400
        db.add(ChapterLearningState(user_id=uid, chapter_id=cid, current_stop_point='3.2.4 路段与耗时'))
    async with factory() as db:
        async def focus(query):
            value = await build_chapter_focus_context(db, user_id=uid, chapter_id=cid, focus_query=query)
            return value['prompt_block']
        block = await focus('继续学习')
        assert block.index(RULE) < block.index('旧图')
        await db.merge(CoachPreference(user_id=uid, silent_reflection_enabled=False))
        await db.commit()
        assert RULE not in await focus('继续学习')
        assert RULE in await focus('解释 3.2.4')


@pytest.mark.asyncio
async def test_covered_cue_requires_live_owned_answer_and_current_source(db_factory):
    factory, uid, mid, cid = db_factory
    async with factory.begin() as db:
        conv = ChatConversation(user_id=uid, material_id=mid, chapter_id=cid)
        db.add(conv)
        await db.flush()
        answer = ChatMessage(conversation_id=conv.id, role='user', content='我能把各层的导数乘起来。', status='completed')
        db.add(answer)
        await db.flush()
        event = LearningEvent(user_id=uid, event_type='practice.answered', source='coach_chat', chapter_id=cid,
                              material_id=mid, event_data=dict(conversation_id=conv.id, user_message_id=answer.id,
                              user_answer=answer.content, durable_diagnostic_allowed=True, concept_id=8,
                              reference_quote='梯度传播与链式法则', rubric_points=[
                                  dict(label='链式法则', status='covered'),
                                  dict(label='梯度传播', status='omitted')]))
        db.add(event)
        await db.flush()
        move = dict(move='fade_support', evidence_tier='L1', concept_id=8,
                    target_uncovered_points=['grad'], basis_event_id=event.id)
    async with factory() as db:
        async def prompt(action):
            value = await build_chapter_focus_context(db, user_id=uid, chapter_id=cid, teaching_move=action)
            return value['prompt_block']
        body = await prompt(move)
        assert '先前回答已涉及' in body and answer.content not in body
        assert '先前回答已涉及' not in await prompt(dict(move, move='independent_check'))
        (await db.scalar(select(ChatMessage).where(ChatMessage.id == answer.id))).content = '修改后的回答'
        await db.commit()
        assert '先前回答已涉及' not in await prompt(move)


@pytest.mark.asyncio
async def test_same_chapter_different_partial_answers_reach_the_classroom():
    cues = []
    labels = ['分量相乘再求和，结果是一个标量', '正交向量的点积为零']
    for covered, answer in enumerate(['要把每一对对应的分量相乘，把乘积加起来得到一个数。',
                                      '如果两个非零向量方向互相垂直，它们的点积就等于零。']):
        case = f8.G2OpenEvidenceF8Tests()
        await case.asyncSetUp()
        try:
            async with case.sessions() as db:
                turn = await case._add_practice_turn(db, conv_id=case.conv_id, answer=answer)
                await record_coach_practice_result(db, case.uid, case.conv_id, turn, {
                    'question': '请解释点积的计算方法和几何边界。', 'user_answer': answer,
                    'verdict': 'partial', 'concept': '点积', 'chapter_id': case.chapter_id,
                    'reference_answer': '分量相乘再求和，结果是一个标量。',
                    'reference_quote': '点积是对应分量相乘再求和，结果是一个标量；两个正交向量的点积为零。',
                    'confidence': 'high', 'hint_exposure': 'none', 'attempt_id': 'lesson-focus', 'turn_seq': 1,
                    'observed_at': case.base_now, 'evaluated_at': case.base_now,
                    'rubric_points': [dict(point_id=f'point_{i}', label=label,
                                           status='covered' if i == covered else 'omitted')
                                      for i, label in enumerate(labels)],
                })
                await db.commit()
                snapshot = await build_learning_session_context(
                    db, case.uid, goal_id=case.goal_id, topic='解释点积', now=case.base_now + timedelta(days=1))
                ctx = await build_chapter_focus_context(db, user_id=case.uid, chapter_id=case.chapter_id,
                                                        teaching_move=snapshot['teaching_move'])
                cues.append(ctx['source_block'])
                assert snapshot['evidence_summary']['verified_attempts'] == 0
        finally:
            await case.asyncTearDown()
    for i, text in enumerate(cues):
        assert '已涉及的教材要点：' + labels[i] in text
        assert '已涉及的教材要点：' + labels[1 - i] not in text
