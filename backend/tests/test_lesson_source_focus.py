"""A chapter reference belongs to the learner's actual passage, not a fixed prefix."""
from datetime import timedelta
import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
import test_g2_open_evidence_f8 as f8
from test_phase3_settlement_continuation import db_factory, FakeProvider  # noqa: F401
from test_cross_model_question_delivery import replay  # noqa: F401

from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, ChapterLearningState, Material
from app.services import chapter_lesson as prep
from app.utils.utc import utc_now_db
from app.services.chapter_focus_service import build_chapter_focus_context
from app.services.chapter_source import focused_chapter_excerpt
from app.services.coach_answer_feedback import record_coach_practice_result
from app.services.learning_session_context import build_learning_session_context


RULE = '只有各段耗时相同，才能直接按路段数量比较。'
CHAPTER = ('开篇介绍。\n' * 3400 + '\n### 3.2.4 路段与耗时\n\n' + RULE
           + '\n|路线|分钟|\n|---|---|\n| A | 10 |\n\n' + '下一节的文字。\n' * 2000)

CONDITION = '事件 B 已经发生时，只在 B 内计数，原样本空间缩小，分母也要随之改变。'
PROBABILITY = ('## 3.1 排列组合\n' + '枚举有序结果。\n' * 3200 + '\n## 3.2 条件概率的定义与应用\n\n'
               + CONDITION + '\n\n## 3.3 随机变量\n' + '求期望。\n' * 4200)


@pytest.mark.asyncio
@pytest.mark.parametrize('query', ['讲 3.2', '讲条件概率', '已知 B 发生后为什么样本空间变了'])
async def test_lesson_and_classroom_use_the_same_current_passage_not_an_old_section(db_factory, monkeypatch, query):
    factory, uid, mid, cid = db_factory
    now = utc_now_db() - timedelta(hours=1)
    async with factory.begin() as db:
        book = Material(user_id=uid, title='深度学习原理', file_type='md')
        db.add(book)
        await db.flush()
        db.add(Chapter(material_id=book.id, title='第3章 反向传播与梯度', order_index=1,
                       content='## 3.2 条件概率的定义与应用\n另一本书的解释'))
        chapter = await db.get(Chapter, cid)
        chapter.content = PROBABILITY
        conv = ChatConversation(user_id=uid, material_id=mid, chapter_id=cid, updated_at=now)
        db.add(conv)
        await db.flush()
        db.add(ChapterLearningState(user_id=uid, chapter_id=cid, last_conversation_id=conv.id,
                                    current_stop_point='3.1 排列组合'))
        msg = ChatMessage(conversation_id=conv.id, role='user', content=query, created_at=now)
        db.add(msg)
        await db.flush()
        assert await prep.queue_chapter_lesson(db, uid, mid, cid, conv.id, msg.id)
    model = FakeProvider(lambda *_: {'lessons': []})
    monkeypatch.setattr(prep.AIProviderFactory, 'create_provider', AsyncMock(return_value=model))
    await prep.run_due_chapter_lessons(factory)
    sample = json.loads(model.calls[0])['chapters'][0]['excerpt']
    assert sample in PROBABILITY and CONDITION in sample and len(sample) <= 2000
    async with factory() as db:
        context = await build_chapter_focus_context(db, user_id=uid, chapter_id=cid, focus_query=query,
                                                    session_focus_query='3.1 排列组合')
        assert CONDITION in context['source_block'] and '另一本书' not in context['prompt_block']
        assert f'material:{mid}#chapter:{cid}' in context['source_block']
        assert '3.1 排列组合' not in context['source_block']
        for change in ('讲 3.1', '不是 3.2，我要讲 3.1'):
            corrected = await build_chapter_focus_context(db, user_id=uid, chapter_id=cid, focus_query=change)
            assert '3.1 排列组合' in corrected['source_block']
            assert CONDITION not in corrected['prompt_block']
        (await db.get(Chapter, cid)).content = PROBABILITY.replace(CONDITION, '新版不同原文。')
        await db.commit()
        revised = await build_chapter_focus_context(db, user_id=uid, chapter_id=cid, focus_query='讲 3.2')
        assert '新版不同原文' in revised['source_block'] and CONDITION not in revised['prompt_block']


def test_topic_match_is_scoped_and_requires_disambiguating_evidence():
    text = ('简介。\n' * 1000 + '\n## 2.2 光的折射和传播\n\n折射率改变传播方向。\n' + '附录。\n' * 1400)
    assert '折射率改变传播方向' in focused_chapter_excerpt(text, '想了解光的折射', max_chars=500)
    for query in ('讲天体运动', '讲 2.8 光的折射', '“找不到的原文引文”'):
        assert '折射率改变传播方向' not in focused_chapter_excerpt(text, query, max_chars=500)
    # An earlier heading shares the noun; only the middle passage also
    # describes what happens when the event has occurred.
    more_sections = PROBABILITY.replace('3.1 排列组合', '3.1 样本空间的概念')
    excerpt = focused_chapter_excerpt(more_sections, '已知 B 发生后为什么样本空间变了', max_chars=500)
    assert CONDITION in excerpt and '3.2 条件概率' in excerpt
    assert CONDITION in focused_chapter_excerpt(PROBABILITY, '不是 3.1，换成 3.2', max_chars=500)


@pytest.mark.asyncio
@pytest.mark.parametrize('query', ['讲 3.2', '讲条件概率', '已知 B 发生后为什么样本空间变了'])
async def test_live_chat_provider_receives_the_owned_source(replay, monkeypatch, query):
    from app.routers import chat

    async with replay.sessions.begin() as db:
        conv = await db.get(ChatConversation, replay.conversation_id)
        mat = Material(user_id=conv.user_id, title='概率论', content=PROBABILITY, file_type='md', content_status='extracted')
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title='基本概率', content=PROBABILITY, source_start=0, source_end=len(PROBABILITY))
        db.add(ch)
        await db.flush()
        conv.material_id, conv.chapter_id = mat.id, ch.id
    prompts = []
    provider = replay.model.provider()

    async def answer(*args, **kwargs):
        prompts.append(kwargs['system_prompt'])
        yield '因为已知事件发生后，我们只在该事件内计数。'

    provider.chat_stream = answer
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    _, reply = await replay.send(query)
    assert len(prompts) == 1 and CONDITION in prompts[0]
    assert '只在该事件内计数' in reply['content']


@pytest.mark.asyncio
async def test_confirmed_concept_alias_can_locate_a_passage_but_cannot_replace_its_source(db_factory):
    from app.models.concept import Concept, ConceptAlias, ConceptLink

    factory, uid, mid, cid = db_factory
    async with factory.begin() as db:
        chapter = await db.get(Chapter, cid)
        chapter.content = PROBABILITY
        concept = Concept(user_id=uid, name='条件概率', name_normalized='条件概率', description='用户私有解释')
        db.add(concept)
        await db.flush()
        db.add(ConceptAlias(user_id=uid, concept_id=concept.id, alias='conditional probability',
                            alias_normalized='conditional probability'))
        db.add(ConceptLink(user_id=uid, concept_id=concept.id, target_id=cid, target_type='chapter'))
    async with factory() as db:
        async def focus():
            ctx = await build_chapter_focus_context(db, user_id=uid, chapter_id=cid,
                                                    focus_query='Explain conditional probability')
            return ctx['source_block']
        block = await focus()
        assert CONDITION in block and '用户私有解释' not in block
        (await db.get(Concept, concept.id)).review_status = 'rejected'
        await db.commit()
        assert CONDITION not in await focus()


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
