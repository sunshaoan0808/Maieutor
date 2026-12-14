import json

import pytest

from app.services.teaching_demo import DEMO_PROMPT, DemoTail, candidate, valid_demo
from test_cross_model_question_delivery import replay  # noqa: F401


SPEC = {'v': 1, 'unit': 'ms', 'label': '单次采样', 'x': [1, 9, 3], 'names': ['甲', '乙'],
        'plans': [['seq', ['解析', 1], ['all', ['读取', 9], ['seq', ['采样一', 'x'], ['采样二', 'x']]], ['合成', 2]],
                  ['seq', ['解析', 1], ['采样', 'x'], ['后处理', 8]]]}
TEXT = '并行部分要等最慢的一支。\n\n'
TAIL = '```teach-demo\n' + json.dumps(SPEC, ensure_ascii=False) + '\n```'
QUESTION = '并行的渲染与完全串行的渲染，哪种更快？请做个动态演示。'


def test_domain_boundaries():
    assert valid_demo(SPEC)
    for invalid in [dict(SPEC, script='x'), dict(SPEC, v=True), dict(SPEC, x=[1, 5, 6]),
                    dict(SPEC, plans=[['x', 2], ['y', 1]]), dict(SPEC, plans=SPEC['plans'][:1]*2),
                    dict(SPEC, plans=[['a', 'x'], ['b', -1]]), dict(SPEC, plans=[['a', 'x'], ['b', False]])]:
        assert not valid_demo(invalid)
    move = dict(teaching_move='worked_example', self_directed=False, review_reserved=False)
    assert candidate('别考我，演示一下并行的耗时变化。', move, '2') == 'flow'
    for msg in ('只给答案，哪一种更快？', '不要图，讲一下并行。', '把“并行”翻译成英语。'):
        assert not candidate(msg, move, '2')
    for delta in [dict(review_reserved=True), dict(self_directed=True), dict(teaching_move='independent_check')]:
        assert not candidate(QUESTION, {**move, **delta}, '2')


def test_direct_demonstration_keeps_zero_questions():
    from app.routers.chat import _lesson_turn_policy
    text = '直接演示并行耗时的变化，别考我'
    move = _lesson_turn_policy(text, None)
    assert move['teaching_move'] == 'answer_directly' and move['allow_questions'] == 0
    assert candidate(text, move, '2') == 'flow'
    for prompt in ('不要直接演示并行耗时的变化', '直接展示并行耗时，只给答案', '直接讲并行的耗时变化', '直接告诉我并行耗时'):
        assert not candidate(prompt, _lesson_turn_policy(prompt, None), '2')


@pytest.mark.asyncio
async def test_split_before_persistence():
    async def chunks(source):
        for c in source:
            yield c

    for suffix in [TAIL, TAIL[:-1], TAIL + '\n' + TAIL, TAIL + 'x'*2049, TAIL.replace('"v": 1', '"v":2,"v":1')]:
        demo = DemoTail()
        output = ''.join([c async for c in demo.extract(chunks(TEXT + suffix))])
        assert output == TEXT
        assert demo.spec == (SPEC if suffix == TAIL else None)
    demo = DemoTail()
    content = '这是 `teach-demo` 的含义。\n```ts\nconst x = 3\n```'
    assert ''.join([c async for c in demo.extract(chunks(content))]) == content
    event = {'type': 'tool_call_started'}
    assert [c async for c in demo.extract(chunks([TEXT, TAIL[:30], event, TAIL[30:]]))] == [TEXT, event]
    assert demo.spec is None
    assert [c async for c in demo.extract(chunks([TEXT, TAIL[:7], event, TAIL[7:]]))] == [TEXT, event]
    assert demo.spec is None
    for i in range(len(TEXT + TAIL)):
        raw = TEXT + '   ' + TAIL
        demo = DemoTail()
        assert ''.join([c async for c in demo.extract(chunks([raw[:i], raw[i:]]))]) == TEXT
        assert demo.spec == SPEC


@pytest.mark.asyncio
@pytest.mark.parametrize('tools,question', [(False, QUESTION), (True, QUESTION), (True, '直接演示并行耗时的变化，别考我')])
async def test_demo_attaches_once_to_completed_reply(replay, tools, question, monkeypatch):
    from app.routers import chat
    original = chat.assemble_chat_prompt_with_budget
    prompts = []

    def capture(**kwargs):
        result = original(**kwargs)
        prompts.append(result[0])
        return result

    monkeypatch.setattr(chat, 'assemble_chat_prompt_with_budget', capture)
    replay.client.headers['X-Mnemox-Teaching-Demo'] = '1'
    replay.model.native = () if tools else None
    replay.model.text = TEXT + TAIL
    events, reply = await replay.send(question)
    assert DEMO_PROMPT in prompts[-1]
    assert reply['content'].strip() == TEXT.strip()
    block, = reply['ui_blocks']
    assert block['kind'] == 'teaching_demo' and block['spec'] == SPEC
    assert [e['block_id'] for e in events if e.get('type') == 'ui_block_created'] == [block['block_id']]
    assert 'teach-demo' not in json.dumps(reply.get('timeline'))
    _, saved = await replay.send(question)
    assert saved['ui_blocks'] == [block] and replay.model.calls == 1


SCENES = [
    ('拖动切线看看斜率变化', dict(v=2, scene='curve', coeff=[0, 1, 0, -2], x=[-3, 3, 0], anchor=None)),
    ('为什么正方体斜切能得到六边形？', dict(v=2, scene='section', half=[1, 1, 1], normal=[1, 1, 1], t=-1.5)),
    ('Dijkstra 为什么第一次发现终点不能停？', dict(v=2, scene='path', nodes=['A','B','T'],
                                             edges=[['A','B',0],['B','T',4],['A','T',8]])),
    ('用动画讲一下冒泡排序', dict(v=2, scene='sort', method='bubble', values=[8, 5, 5, 3])),
]


@pytest.mark.asyncio
@pytest.mark.parametrize('message,spec', SCENES)
async def test_scoped_scene_delivery(replay, message, spec, monkeypatch):
    from app.services.teaching_demo import PROMPTS
    from app.routers import chat
    original = chat.assemble_chat_prompt_with_budget
    prompts = []

    def capture(**kwargs):
        result = original(**kwargs)
        prompts.append(result[0])
        return result

    monkeypatch.setattr(chat, 'assemble_chat_prompt_with_budget', capture)
    replay.client.headers['X-Mnemox-Teaching-Demo'] = '2'
    replay.model.text = '观察变化。\n```teach-demo\n' + json.dumps(spec) + '\n```'
    events, reply = await replay.send(message)
    assert [k for k, v in PROMPTS.items() if v in prompts[-1]] == [spec['scene']]
    assert reply['content'].strip() == '观察变化。'
    assert [b['spec'] for b in reply['ui_blocks']] == [spec]
    assert sum(e.get('kind') == 'teaching_demo' for e in events) == 1
    assert not candidate(message, chat._lesson_turn_policy(message, None), '1')
    assert not valid_demo(dict(spec, extra=0))


def test_invalid_scene_inputs():
    curve, box, graph, sort = [spec for _, spec in SCENES]
    for bad in [dict(box, normal=[0,0,0]), dict(box, t=3), dict(box, t=float('nan')), dict(box, t=True),
                dict(curve, anchor=0), dict(curve, coeff=[0,0,1,1]), dict(curve, x=[1,2,3]),
                dict(sort, values=[1,2,False]), dict(sort, method='quick'), dict(graph, nodes=['A','B','C','T']),
                dict(graph, edges=[['A','B',-1],['A','T',3]]), dict(graph, edges=[['A','B',0],['B','A',4]])]:
        assert not valid_demo(bad)


@pytest.mark.asyncio
async def test_mismatched_scene_stays_prose(replay):
    replay.client.headers['X-Mnemox-Teaching-Demo'] = '2'
    replay.model.text = TEXT + TAIL
    _, reply = await replay.send(SCENES[0][0])
    assert reply['content'].strip() == TEXT.strip() and not reply.get('ui_blocks')
