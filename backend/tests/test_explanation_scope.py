"""What reaches the coach for the same subject at different levels of need?"""
import pytest
from test_cross_model_question_delivery import replay, bind_chapter  # noqa: F401

from app.models.chat import ChatConversation
from app.models.concept import Concept, ConceptEdge, ConceptLink
from app.models.material import Chapter
from app.routers import chat
from app.services.chapter_focus_service import build_chapter_focus_context
from app.services.explanation_scope import explanation_scope, visual_worth_considering
from app.services.learning_intent import parse_turn_intent


@pytest.mark.parametrize('message,scope,visual', [
    ('并行是什么意思？', 'brief', False),
    ('并行的定义是什么？', 'brief', False),
    ('什么是并行？一句话。', 'brief', False),
    ('并行任务分别用 3 秒和 5 秒，一共耗时多久？', 'brief', False),
    ('为什么并行耗时要取最大值？', 'connect', False),
    ('为什么并行时缩短其中一步，耗时却不变？', 'connect', True),
    ('还没听懂，为什么缩短并行任务耗时却没变？', 'repair', True),
    ('我没学过向量，点积是什么？', 'repair', False),
    ('请完整推导，别用一句话带过。', 'deep', False),
    ('先用一句话说明，再详细推导。', 'deep', False),
    ('别考我，演示一下并行的耗时变化。', '', True),
    ('只用文字讲讲并行的瓶颈为什么会变。', 'connect', False),
    ('翻译：“我没听懂，画一下并行的耗时变化。”', '', False),
    ('What is a cache?', 'brief', False),
    ('How does a cache work? Explain in detail.', 'deep', False),
])
def test_scope_and_media_are_distinct(message, scope, visual):
    intent = parse_turn_intent(message)
    assert explanation_scope(intent) == scope
    assert visual_worth_considering(intent) is visual


@pytest.mark.asyncio
@pytest.mark.parametrize('message,expected', [
    ('并行是什么意思？', '一句大白话'),
    ('我还是没听懂为什么并行取最大值。', '换一种讲法'),
    ('并行和串行有什么区别？', '点出直接前提'),
    ('请详细推导并行与串行的总耗时。', '关键中间步骤'),
])
async def test_request_retains_grounding_without_automatic_classroom_baggage(replay, message, expected):
    await bind_chapter(replay)
    async with replay.sessions.begin() as db:
        (await db.get(ChatConversation, replay.conversation_id)).study_mode = 'guided'
        (await db.get(Chapter, 18)).content = '并行的两个任务需要全部完成，所以总时间取两者中的最大值。'
    replay.client.headers['X-Mnemox-Teaching-Demo'] = '1'
    requests = []
    provider = chat.AIProviderFactory.create_provider.return_value
    replay.model.native = ()

    async def capture(**request):
        requests.append(request)
        return await replay.model.create(**request)

    provider.client.chat.completions.create = capture
    replay.model.text = '并行就是让几个任务同时进行。'
    _, reply = await replay.send(message)
    assert len(requests) == 1 and not reply.get('ui_blocks')
    prompt = requests[0]['messages'][0]['content']
    assert '两个任务需要全部完成' in prompt and expected in prompt
    assert '```teach-demo' not in prompt
    tools = {item['function']['name'] for item in requests[0]['tools']}
    assert not tools.intersection({'propose_study_plan', 'create_goal_tasks'})
    assert 'present_mindmap' in tools
    if expected == '一句大白话':
        assert 'trace_concept_graph' not in tools and '从头带我学' not in prompt
    else:
        assert 'trace_concept_graph' in tools


@pytest.mark.asyncio
async def test_one_verified_prerequisite_not_a_diagnosis_or_a_list(replay):
    await bind_chapter(replay)
    async with replay.sessions.begin() as db:
        uid = (await db.get(ChatConversation, replay.conversation_id)).user_id
        target, prerequisite, pending, unrelated = [Concept(user_id=uid, name=name, name_normalized=name)
            for name in ('质数', '正因数', '整除', '集合')]
        db.add_all([target, prerequisite, pending, unrelated])
        await db.flush()
        db.add(ConceptLink(user_id=uid, concept_id=target.id, target_type='chapter', target_id=18))
        for item in (prerequisite, pending, unrelated):
            db.add(ConceptEdge(user_id=uid, from_concept_id=item.id, to_concept_id=target.id,
                               edge_type='prerequisite_of', review_status='pending' if item is pending else 'confirmed'))
        (await db.get(Chapter, 18)).content += '可以用整除关系检查。'
    async with replay.sessions() as db:
        async def ask(scope):
            result = await build_chapter_focus_context(db, user_id=uid, chapter_id=18,
                teaching_move={'move':'worked_example', 'concept_id':target.id}, explanation_scope=scope,
                focus_query='我没学过正因数，为什么一不是质数？', include_teaching=False)
            return result['source_block']
        prompt = await ask('repair')
        assert '正因数 是以下概念的前提：质数' in prompt and '掌握度' not in prompt
        assert '整除 是以下概念的前提' not in prompt and '集合' not in prompt
        assert '知识关联（非原文）' not in await ask('brief')
