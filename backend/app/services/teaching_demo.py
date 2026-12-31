"""Optional teaching diagrams: model-authored data, no generated code or grading."""
import json
import re
from uuid import NAMESPACE_URL, uuid5

from app.utils.async_cleanup import close_stream

DEMO_PROMPT = '''【可选交互教具：两种流程用时】先用一两句讲清原因，正文脱离卡片也成立。仅当改变一个耗时能回答当前疑问时，在最后另起一行追加且仅追加一个 ```teach-demo 围栏，下一行写单个 JSON 对象，再另起一行用 ``` 结束。不适用时只给正文。不写脚本、网址、控件说明或额外问题。
对象字段严格为 v=1，unit 取 ms、s、min、h，label 是变量的简短名称（最多16字），x 为 [最小,最大,初值] 三个整数（1至100，最小<最大），names 为两个不同的方案短名数组（每个最多8字），plans 为两棵任务树的数组。树的叶子是 [步骤名,耗时]，步骤名最多8字，耗时为1至100的整数或字符串 "x"。串行写 ["seq",子树,子树,...]（2至5项）；并行写 ["all",子树,子树]（同时开始、等两支都完成）。最多三层组合，共至多12个叶子、一个并行组。至少一处用 x，各处 x 同步。图和数值由系统计算。题中已知的量、单位、先后关系按原题，不偷换；自拟示例在正文说明是假设。条件不足、有争用无法建模或用户不想看图就不附卡。有卡时，除非用户要求推导，省去逐档表格和重复计算。'''

_TOPIC = re.compile(r'并行|串行|并发|耗时|用时|时延|延迟|哪.{0,6}(?:更快|先到)|同时开始|等车|parallel|latency|sequential', re.I)
_SCENES = {
    'section': re.compile(r'立方体|正方体|长方体|\bcub(?:e|oid)\b', re.I),
    'path': re.compile(r'dijkstra|迪杰?克斯特拉|最短路|shortest path', re.I),
    'sort': re.compile(r'插入排序|冒泡排序|(?:insertion|bubble) sort', re.I),
    'curve': re.compile(r'导数|切线|割线|斜率|二次函数|三次函数|抛物线|derivative|tangent|secant|parabola|[a-z]\s*(?:[²³]|(?:\^|\*\*)\s*\{?[23]\b)', re.I),
}
_SCENE_PROMPT = '''【可选交互教具】先用简洁正文讲清关键原因，单独阅读也能懂。若学生需要看变化且以下能力恰能演示，在正文末尾另起一行写 ```teach-demo，下一行写单个 JSON 对象，另起一行写 ``` 结束。不得加字段或写脚本。用题中数据，若需自拟例子请在正文明确是假设。条件不符就只讲解，不提协议。不要重复罗列各步或追问。
对象必须包含 v=2、scene="{scene}" 和下列字段：'''
_FIELDS = {
    'curve': 'coeff 为 [a,b,c,d] 对应 y=ax³+bx²+cx+d，系数是 -9 至 9 的整数，a,b 不全为零。x 是 [下限,上限,初值]，范围 -5 至 5 的整数，下限小于上限。anchor 必填，移动切点时用 null；演示割线逼近切线时为区间内的固定整数横坐标，初值与它不同。',
    'section': 'half 是中心在原点、边平行坐标轴的长方体三个半边长，数组各项为 1 至 4 的整数。normal 为截平面 ax+by+cz=t 的 [a,b,c]，各项为 -3 至 3 的整数且不全为零。t 为切过内部的初始常数，最多两位小数。可拖动平面和旋转观察。未指定时可选半边长为1的正方体。讲解须核对共面顶点是否同时经过，分别判断内角和边长，不要由边长不同推断内角不同。',
    'path': 'nodes 为 3 至 6 个不同的单个大写英文字母组成的数组，第一个为起点，最后一个为终点。edges 为若干 [端点字母,端点字母,权重] 的数组，权重为 0 至 99 的整数，最多8条边。仅限连通、无重边、无自环的无向图。按 Dijkstra 演示，平局按 nodes 顺序。若学生想看第一次发现终点不能停止，请设计能体现后续更短路径的反例。',
    'sort': 'method 为 "bubble"（从左到右冒泡）或 "insertion"（相邻交换插入）；values 是3至8个 1 到 99 的整数数组。升序，相等时不交换。',
}
PROMPTS = {'flow': DEMO_PROMPT, **{k: _SCENE_PROMPT.format(scene=k) + v for k, v in _FIELDS.items()}}
_BIE = r'(?<![识区辨鉴判甄分特个级类性告辞道离永久阔派国界组班科门差之])别(?!人|的|处|样)'
_SKIP = re.compile(rf'翻译|译成|润色|只(?:报|给|要|说)(?:数字|结果|答案)|(?:不要|不想|不用|{_BIE}|无需|不需要|先不)(?:再|给我|直接|动态|交互){{0,3}}(?:画|看图|图|演示|展示|动画|卡片|教具)|只用文字|纯文字|纯文本|复测|交卷|translate|text only|no (?:diagram|animation|visual)', re.I)
_DECLINED_SUBJECT = re.compile(rf'(?:不想|不要|{_BIE}|不用|不看|无需|换掉|\b(?:not|instead of)\b)[^，,。；;!?！？\n]{{0,32}}$', re.I)
_REFERENCE = re.compile(r'刚才|上(?:面|一|次)|这(?:个|里|条|两|几)|那(?:个|条|两|几)|再(?:拖|动|放|看)|\b(?:those|that|previous|again)\b', re.I)
_UNSUPPORTED_PATH = re.compile(r'(?<!非)负(?:权|边)|有向图|\bnegative (?:edge|weight)|\bdirected graph', re.I)
_INTERACTION = re.compile(r'拖(?:动|拽)|滑块|交互|动画|动态演示|\b(?:drag|interactive|animate|animation)\b', re.I)

# The model can choose a representation even when a learner does not name the
# subject. Send this larger contract only for an explicit interactive request.
PROMPTS['choose'] = (
    '【可选交互教具】结合本轮问题和上文选择最能说明变化的一种表示；不适合就只讲正文，不能改题来套教具。'
    '先正常讲解，正文末尾可另起一行追加一个 ```teach-demo 围栏，下一行单个 JSON，另起一行用 ``` 结束。'
    '对象仅含 v=2、scene 和该场景列出的字段，不写代码或网址。\n'
    + '\n'.join(f'{name}: {fields}' for name, fields in _FIELDS.items())
)


def candidate(message, move, capability, *, prior_scene=None):
    """Offer a supported representation; the model may always choose prose."""
    if (capability not in ('1', '2') or move['review_reserved'] or move['self_directed']
            or move.get('hint_only') or _SKIP.search(message)):
        return None
    if move['teaching_move'] not in ('worked_example', 'short_example', 'contrastive_examples', 'exploratory_discussion'):
        if move['teaching_move'] != 'answer_directly' or not move.get('direct_demo'):
            return None
    matches, declined = set(), set()
    for name, pattern in (*_SCENES.items(), ('flow', _TOPIC)):
        for match in pattern.finditer(message):
            prefix = message[max(0, match.start() - 50):match.start()]
            if _DECLINED_SUBJECT.search(prefix):
                declined.add(name)
            else:
                matches.add(name)
    if len(matches) > 1:
        # Timing vocabulary occurs inside other exercises too (e.g. shortest paths).
        matches.discard('flow')
    scene = next(iter(matches)) if len(matches) == 1 else None
    if not matches and prior_scene in PROMPTS and prior_scene not in declined and _REFERENCE.search(message):
        scene = prior_scene
    if (not scene and not declined and capability == '2' and _INTERACTION.search(message)
            and not _UNSUPPORTED_PATH.search(message)):
        return 'choose'
    if scene == 'path' and _UNSUPPORTED_PATH.search(message):
        return None
    return scene if capability == '2' or scene == 'flow' else None


async def previous_demo(db, uid, conversation_id, history, message):
    """Use only a validated card actually delivered on the last visible reply."""
    if not history or history[-1].role != 'assistant' or not _REFERENCE.search(message):
        return None
    from sqlalchemy import select
    from app.models.chat_ui_block import ChatUIBlock

    payload = await db.scalar(select(ChatUIBlock.payload).where(
        ChatUIBlock.user_id == uid, ChatUIBlock.conversation_id == conversation_id,
        ChatUIBlock.source_message_id == history[-1].id,
        ChatUIBlock.payload['kind'].as_string() == 'teaching_demo',
    ).limit(1))
    spec = payload.get('spec') if isinstance(payload, dict) else None
    return spec if valid_demo(spec) else None


def _ints(values, size, low, high):
    return isinstance(values, list) and len(values) == size and all(type(n) is int and low <= n <= high for n in values)


def _valid_scene(spec):
    fields = spec.keys() - {'v', 'scene'}
    scene = spec.get('scene')
    if scene == 'curve' and fields == {'coeff', 'x', 'anchor'}:
        x, coeff, anchor = spec['x'], spec['coeff'], spec['anchor']
        return (_ints(coeff, 4, -9, 9) and any(coeff[:2]) and _ints(x, 3, -5, 5)
                and x[0] < x[1] and x[0] <= x[2] <= x[1]
                and (anchor is None or (type(anchor) is int and x[0] <= anchor <= x[1] and anchor != x[2])))
    if scene == 'section' and fields == {'half', 'normal', 't'}:
        half, normal, t = spec['half'], spec['normal'], spec['t']
        return (_ints(half, 3, 1, 4) and _ints(normal, 3, -3, 3) and type(t) in (int, float)
                and abs(t) < sum(h*abs(n) for h, n in zip(half, normal)) and round(t, 2) == t)
    if scene == 'sort' and fields == {'method', 'values'}:
        values = spec['values']
        return (spec['method'] in ('bubble', 'insertion') and isinstance(values, list)
                and 3 <= len(values) <= 8 and _ints(values, len(values), 1, 99))
    if scene != 'path' or fields != {'nodes', 'edges'}:
        return False
    nodes, edges = spec['nodes'], spec['edges']
    if not (isinstance(nodes, list) and 3 <= len(nodes) <= 6
            and all(isinstance(n, str) and re.fullmatch('[A-Z]', n) for n in nodes) and len(set(nodes)) == len(nodes)
            and isinstance(edges, list) and len(nodes)-1 <= len(edges) <= 8):
        return False
    adj = {n: set() for n in nodes}
    for edge in edges:
        if not isinstance(edge, list) or len(edge) != 3:
            return False
        u, v, w = edge
        if u not in nodes or v not in nodes or u == v or v in adj[u] or type(w) is not int or not 0 <= w <= 99:
            return False
        adj[u].add(v)
        adj[v].add(u)
    seen, todo = set(), [nodes[0]]
    while todo:
        u = todo.pop()
        if u not in seen:
            seen.add(u)
            todo.extend(adj[u] - seen)
    return len(seen) == len(nodes)


_EARLY_STOP_Q = re.compile(
    r'(?:第一次|首次|刚)(?:看到|发现|遇到|标(?:记|上)?|到达).{0,12}(?:终点|目标)?.{0,8}(?:不能|为什么|为何).{0,6}停'
    r'|\b(?:early[- ]stop|stop(?:ping)? on first (?:discover|visit|see))\b',
    re.I,
)
_USER_EDGE_WEIGHT = re.compile(
    r'(?<![A-Za-z])[A-Z]\s*(?:[-–—]|->|→)\s*[A-Z](?![A-Za-z])\s*(?:[:：=为(（]|\s*(?:耗时|用时|权(?:重|值)?)\s*[:：=为]?\s*)\d+'
)


def needs_early_stop_counterexample(message: str) -> bool:
    """True when the learner asks why Dijkstra cannot stop on first target discovery without supplying a custom graph."""
    if not message or not _EARLY_STOP_Q.search(message):
        return False
    # Preserve learner-supplied graphs untouched rather than discarding them.
    return len(_USER_EDGE_WEIGHT.findall(message)) < 2


def path_refutes_early_stop(spec: dict) -> bool:
    """Verify via exact frontend-identical Dijkstra trace that target's first finite distance > final shortest distance."""
    if not isinstance(spec, dict) or spec.get('scene') != 'path' or not _valid_scene(spec):
        return False
    nodes: list[str] = spec['nodes']
    edges: list[list] = spec['edges']
    target = nodes[-1]
    dist: dict[str, float] = {n: (0.0 if i == 0 else float('inf')) for i, n in enumerate(nodes)}
    done: set[str] = set()
    first_seen_target: float | None = None
    while True:
        remaining = [n for n in nodes if n not in done and dist[n] < float('inf')]
        if not remaining:
            break
        u = min(remaining, key=lambda n: (dist[n], nodes.index(n)))
        done.add(u)
        if u == target:
            break
        for a, b, w in edges:
            v = b if a == u else (a if b == u else None)
            if v is None or v in done or dist[u] + w >= dist[v]:
                continue
            dist[v] = dist[u] + w
            if v == target and first_seen_target is None:
                first_seen_target = dist[v]
    final_dist = dist[target]
    return first_seen_target is not None and final_dist < float('inf') and first_seen_target > final_dist


def _number(value):
    return type(value) is int and 1 <= value <= 100


def _label(value, limit=8):
    return isinstance(value, str) and 0 < len(value) <= limit and value.strip() == value and value.isprintable() and not re.search(r'[<>`]|://', value)


def valid_demo(spec):
    if isinstance(spec, dict) and type(spec.get('v')) is int and spec['v'] == 2:
        return _valid_scene(spec)
    if not isinstance(spec, dict) or spec.keys() != {'v', 'unit', 'label', 'x', 'names', 'plans'}:
        return False
    xs, names, plans = spec['x'], spec['names'], spec['plans']
    if not (_number(spec['v']) and spec['v'] == 1 and spec['unit'] in ('ms', 's', 'min', 'h') and _label(spec['label'], 16)
            and isinstance(xs, list) and len(xs) == 3 and all(map(_number, xs)) and xs[0] < xs[1] and xs[0] <= xs[2] <= xs[1]
            and isinstance(names, list) and len(names) == 2 and all(map(_label, names)) and names[0] != names[1]
            and isinstance(plans, list) and len(plans) == 2):
        return False
    parallel = leaves = variables = 0

    def visit(node, depth=0):
        nonlocal parallel, leaves, variables
        if not isinstance(node, list) or len(node) < 2 or depth > 3:
            return False
        if node[0] in ('seq', 'all'):
            parallel += node[0] == 'all'
            return (parallel <= 1 and 3 <= len(node) <= (3 if node[0] == 'all' else 6)
                    and all(visit(child, depth + 1) for child in node[1:]))
        leaves += 1
        variables += node[1] == 'x'
        return leaves <= 12 and len(node) == 2 and _label(node[0]) and (node[1] == 'x' or _number(node[1]))

    return all(visit(plan) for plan in plans) and variables > 0


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate field')
    return obj


class DemoTail:
    """Split a final fenced payload even when its marker is delivered one character at a time."""
    marker = '```teach-demo'

    def __init__(self, scene='flow', *, require_early_stop_counterexample: bool = False):
        self.scene = scene
        self.require_early_stop_counterexample = require_early_stop_counterexample
        self.spec = None

    async def extract(self, stream):
        pending, tail = '', None
        line_start = True
        invalid = False
        try:
            async for chunk in stream:
                if not chunk:
                    continue
                if not isinstance(chunk, str):
                    if chunk.get('type') != 'heartbeat':
                        if tail is not None or pending.strip():
                            invalid = True
                    yield chunk
                    continue
                if tail is not None:
                    tail += chunk[:2049 - len(tail)]
                    continue
                text = pending + chunk
                pending = ''
                start = 0 if line_start else (text.find('\n') + 1 or len(text))
                while start < len(text):
                    # Markdown permits up to three spaces before a fenced block.
                    pos = start
                    while pos < min(start + 3, len(text)) and text[pos] == ' ':
                        pos += 1
                    if text.startswith(self.marker, pos):
                        tail = text[pos + len(self.marker):][:2049]
                        text = text[:start]
                        break
                    if len(text)-pos < len(self.marker) and self.marker.startswith(text[pos:]):
                        pending = text[start:]
                        text = text[:start]
                        break
                    start = text.find('\n', start) + 1
                    if not start:
                        break
                if text:
                    yield text
                    line_start = text.endswith('\n')
            if pending and not pending.lstrip().startswith('```t'):
                yield pending
            if invalid or not tail or len(tail) > 2048:
                return
            match = re.fullmatch(r'[ \t]*\r?\n([^`]+)\r?\n {0,3}```\s*', tail)
            if match:
                try:
                    spec = json.loads(match[1], object_pairs_hook=_unique)
                    if valid_demo(spec) and (spec.get('scene', 'flow') == self.scene
                                             or (self.scene == 'choose' and spec.get('scene') in _FIELDS)):
                        if spec.get('scene') == 'path' and self.require_early_stop_counterexample and not path_refutes_early_stop(spec):
                            return
                        self.spec = spec
                except (ValueError, RecursionError):
                    pass
        finally:
            await close_stream(stream)


def demo_block(uid, cid, tid, mid, spec):
    from app.models.chat_ui_block import ChatUIBlock
    block_id = str(uuid5(NAMESPACE_URL, f'teach-demo:{uid}:{cid}:{tid}'))
    return ChatUIBlock(user_id=uid, conversation_id=cid, source_message_id=mid, version=1, block_id=block_id,
                       payload={'version': 1, 'kind': 'teaching_demo', 'block_id': block_id, 'spec': spec})
