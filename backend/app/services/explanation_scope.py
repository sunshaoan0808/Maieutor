"""Small, turn-local defaults. The coach decides how much reasoning the answer needs."""
import re

from app.services.learning_intent import TurnIntent, negated_at


_BIE = r'(?<![识区辨鉴判甄分特个级类性告辞道离永久阔派国界组班科门差之])别(?!人|的|处|样)'
_SHORT = re.compile(r'一句话|只查词|只(?:报|给|要|说)(?:数字|结果|答案|定义)|\b(?:one sentence|just the answer)\b', re.I)
_NOT_SHORT = re.compile(rf'{_BIE}.{{0,4}}一句话|不要.{{0,4}}一句话|不止一句话|一句话(?:说不清|不够)|先.{{0,3}}一句话.{{0,25}}再|not (?:just )?one sentence', re.I)
_TERM = re.compile(r'^(?:请问|请|这里的|这个|所谓的)?\s*(?:什么是.{1,30}|.{1,30}?(?:是啥|是什么|什么意思|怎么读|怎么念|的全称|的定义)|(?:what is|define|meaning of) .{1,50})[呢啊呀吗?？\s]*$', re.I)
_STUCK = re.compile(r'没(?:有)?(?:听|看|弄|搞)?懂|不(?:太|能)?理解|看不懂|不明白|没跟上|卡在|卡住|没学过|换个(?:说法|讲法)|跳步|\b(?:still confused|don.t understand|lost me|stuck)\b', re.I)
_REASON = re.compile(r'为什么|为何|怎么会|怎么来|如何|原理|前置|先修|关系|关联|区别|联系|条件|\b(?:why|how|prerequisites?|difference)\b', re.I)
_DEPTH = re.compile(r'详细|深入|展开讲|完整推导|慢慢推(?:导)?|一步步(?:推|讲|算)|顺着推|逐步|别跳步|从头推|证明|\b(?:in detail|derive|prove|step by step)\b', re.I)
_EXAMPLE = re.compile(r'举例|例子|示范|演示|\bexample\b', re.I)
_QUANTITY = re.compile(r'(?:一共|总共|合计|总耗时|总用时|总时间|共需).{0,8}(?:多久|多少|几秒|几分钟)|\bhow long (?:in total|does it take)\b', re.I)
_VISUAL = re.compile(r'(?:画(?:一下|个|出|图|一)|图解|配图|动画|动态演示|交互|拖动|拖拽|滑块|演示一下|可视化|\b(?:draw|drag|animate|animation|interactive|visuali[sz]e)\b)', re.I)
_NO_VISUAL = re.compile(rf'(?:不要|{_BIE}|不用|不需要|无需)(?:再|给我)?(?:画|图|配图|看图|动画|演示|教具)|只用(?:文字|纯文字|文本|语言|口头)|纯文字|纯文本|口头解释|\b(?:text only|no (?:diagram|animation|visual))\b', re.I)
_CHANGE = re.compile(r'改变|变化|调整|增加|减少|加速|缩短|变快|变慢|反超|临界|拐点|翻转|瓶颈|逼近|趋近|平移|斜切|松弛|逐步交换|第一次(?:发现|找到|搜到)终点|\b(?:change|vary|threshold|bottleneck)\b', re.I)


def _explicit_short(text: str) -> bool:
    return not _NOT_SHORT.search(text) and any(not negated_at(text, m.start()) for m in _SHORT.finditer(text))


def explanation_scope(turn: TurnIntent) -> str:
    """Treat an isolated definition differently from a request to explain a dependency."""
    text = turn.cleaned_text.strip()
    if not text or turn.is_translation_or_quote or turn.intent == 'stop' or turn.requests_practice or turn.hint_only:
        return ''
    if _explicit_short(text) and not _VISUAL.search(text):
        return 'brief'
    if turn.wants_deep_dive or _DEPTH.search(text):
        return 'deep'
    if _STUCK.search(text):
        return 'repair'
    if _QUANTITY.search(text) and not (_REASON.search(text) or _VISUAL.search(text) or _EXAMPLE.search(text)):
        return 'brief'
    if _REASON.search(text):
        return 'connect'
    if _TERM.fullmatch(text) and not (_EXAMPLE.search(text) or _VISUAL.search(text)):
        return 'brief'
    return ''


def requested_brief_answer(turn: TurnIntent) -> bool:
    """A definition may be a contextual follow-up, not a ban on connecting it back."""
    return turn.direct_style or _explicit_short(turn.cleaned_text)


def suppresses_visual(text: str) -> bool:
    return bool(text and _NO_VISUAL.search(text))


def requests_visual(turn: TurnIntent) -> bool:
    return (not turn.is_translation_or_quote and not _NO_VISUAL.search(turn.cleaned_text)
            and any(not negated_at(turn.cleaned_text, match.start()) for match in _VISUAL.finditer(turn.cleaned_text)))


def visual_worth_considering(turn: TurnIntent) -> bool:
    """A subject match alone is not a reason to send a demo schema to the model."""
    text = turn.cleaned_text
    if not text or turn.is_translation_or_quote or _NO_VISUAL.search(text) or _explicit_short(text):
        return False
    return bool(requests_visual(turn) or (_CHANGE.search(text) and (
        _REASON.search(text) or _STUCK.search(text) or re.search(r'哪.{0,8}(?:更快|先到)|何时|什么时候|临界|拐点', text))))


SCOPE_PROMPTS = {
    'brief': '可以先用一句大白话答到点上。根据学员的基础和问题补必要条件、例子或推导；明示只要一句或结果时照办。',
    'contextual_term': '结合本窗语境，从刚才的疑问解释这个词。已有基础就接着推，初次接触可用一个小例子，不重开一课。',
    'connect': '讲清这一步为什么成立。只在需要时，点出直接前提，用它解释当前结果；别列先修清单或另开一课。',
    'repair': '换一种讲法，别复述上次的定义。先补卡住的那一步，用同一例子改一个条件或拆开中间过程，再回到原问题。',
    'deep': '按所问深度完整讲清：交代必要前提、关键中间步骤和成立条件。已会的直接用，不为简短跳步，不旁扩其他主题。',
}
