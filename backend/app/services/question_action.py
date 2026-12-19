"""Resolve a practice request and prepare display-only question candidates.

No tool permissions, writes or delivery receipts here. The caller checks teaching
policy and owns the turn; even the bank path returns only public question text.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import re
from math import isqrt
from typing import Literal
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.structured import structured_llm_call
from app.models.chat import ChatConversation, ChatProject, ChatProjectMaterial
from app.models.concept import Concept, ConceptAlias, ConceptLink
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.question import Question, WrongQuestion
from app.services.learning_intent import parse_turn_constraints
from app.utils.prompt_safety import wrap_untrusted_context


@dataclass(frozen=True)
class QuestionAction:
    format: str | None = None
    count: int = 1
    error: str | None = None
    needs_context: bool = False
    topic: str | None = None
    difficulty: Literal['easy', 'medium', 'hard'] | None = None
    avoid_stems: tuple[str, ...] = ()
    explain_first: bool = False


# Only interpret clear request modifiers, not parts of a subject such as
# “基础代谢”, “简单随机抽样” or “hard disk”. Remove them before parsing the count.
_DIFFICULTY = re.compile(
    r'(?P<easy>简单(?:一?点|些)?|容易(?:一?点|些)?|基础级?|入门级?|低难度|'
    r'\b(?:easy|easier|beginner(?:-level)?)\b)'
    r'|(?P<medium>中等(?:难度)?|难度适中|\b(?:medium|intermediate)\b)'
    r'|(?P<hard>难一点|难些|更难|进阶级?|高难度|困难|挑战性|\b(?:hard|harder|difficult|advanced|challenging)\b)'
)
_DIFFICULTY_BANDS = {'easy': (1, 2), 'medium': (3, 3), 'hard': (4, 5)}


def question_guidance(action: QuestionAction) -> str:
    level = {
        'easy': '基础：只需独立判断一个关键条件。',
        'medium': '中等：辨别相近机制并应用。',
        'hard': '进阶：改变关键条件，让学员独立选方法或定位故障，不用冷知识和冗长措辞增加难度。',
    }.get(action.difficulty, '')
    return (level + '让题目真正考查指定能力，不考名称的字面形式；应用题可不点明方法。'
            '让正确理解和一种常见误解产生不同预测；错项来自真实误解或漏掉的条件，'
            '与正确项同类且同样可信，不能靠常识、语气或选项外观猜中。逐项核算；发现多解要更换选项，不要写编辑备注。'
            + ('请换条件或情境，避免重复。' if action.avoid_stems else ''))


_PRODUCT = re.compile(
    r"(?P<unsupported>多(?:项)?选(?:择)?(?!按钮|框|菜单)题?|不定项选择题|填空题|连线题|配对题|匹配题|排序题|完形填空|"
    r"\b(?:multi(?:ple)?[- ](?:select|answer|response)|select all that apply|fill[- ]in[- ]the[- ]blank|matching questions?))"
    r"|(?P<single_choice>单(?:项)?选(?:择)?(?!按钮|框|菜单)题?|选择题|\b(?:(?:single|multiple)[- ]choice(?: questions?| quiz)?|mcqs?)\b)"
    r"|(?P<boolean>判断题|是非题|对错题|\btrue\s*(?:/|or|[- ])\s*false(?: questions?)?\b)"
    r"|(?P<free_text>简答题|问答题|开放题|\b(?:short[- ]answer|free[- ]text|open[- ]ended)(?: questions?)?\b)"
    r"|(?P<card>(?:交互(?:式|表单)?答?|(?<!答))题卡|\b(?:interactive (?:quiz|questions?)|(?:quiz|question) cards?)\b)"
)
_REQUEST = re.compile(
    r"(?:给我|为我|帮我|替我|请你?)\s*(?:再|先|只|直接|顺便)?\s*(?:出|编写?|设计|生成|制作?|创建|做成|来|提供)"
    r"|(?:给我|(?:^|再|先|顺便|请|能否|可以)来|我想做|我想要|我想练|我要做|我要|让我做|让我答|考考?[我自]己?|测测?[我自]己?)"
    r"|(?:^|再|然后|接着|顺便|同时|并且?|也|一起|最后|另外|以及|请|能否|可以|能不能|麻烦你?|(?<=[章节课段]))(?:再|也|顺便)?(?:出|生成|创建|制作|编写?|设计|提供)"
    r"|(?:能|请根据|根据|关于|请围绕|围绕|针对|请就|就).{0,32}?(?:出|生成)(?=\s*(?:[\d一二两三四五六七八九十]+\s*(?:道|个)|单选题|判断题|题卡|简答题))"
    r"|\b(?:give me|ask me|quiz me|test me|make|generate|create|write|prepare|design|i(?:'d like| want))\b"
)
_PRACTICE = re.compile(
    r"考考?(?:我|自己)|测测?(?:我|自己)|测试一下自己|检验一下(?:自己)?|自测|小测|练练手|试试手|"
    r"做[几些道个\d一二两三四五]*题|练一?练|想练习|出.{0,14}题|"
    r"(?:给我|来).{0,10}(?:练习|题)|\b(?:quiz me|test me|practice questions?|let me practice|give me a quiz)\b"
)
_META = re.compile(
    r"翻译|译成|翻成|怎么|如何|为什么|怎样|是什么|什么意思|什么是|有什么区别|有何区别|会不会|"
    r"讲解|讲讲|解释|讨论|分析|点评|举例|演示|示例|例句|例子|改写|命题思路|出题技巧|出题方法|提示词|"
    r"题(?:目|卡)?的?(?:解法|解题|答案|解析|做法|模板|技巧|思路|原理|格式|作用)|"
    r"(?:老师|同学|他|她|别人|有人|朋友|用户|原文|文中|上次|之前|昨天|刚才|我)(?:曾经?)?(?:说|让|要求|问|写|提到)|"
    r"(?:学会|学习|教我|研究)(?:怎么|如何)?(?:出|设计|编)|(?:我|他|她|老师)(?:刚刚?|会|能|打算|准备|想)(?:出|生成|编)|"
    r"(?:如果|假如|假设|比如|转述|引用|原话)|"
    r"\b(?:how|why|what (?:is|are|does)|translate|explain|discuss|example|compare|describe|rewrite|"
    r"said|asked|told|suppose|if|prompt|tutorial|tips for|answer to|solution to)\b"
)
_NEGATIVE = re.compile(
    r"(?:不要|别|不用|不需要|不想|不必|禁止|无需|拒绝|取消|停止|不再|不准|不许|先不|暂不|并非要|不是要|请勿)"
    r".{0,16}(?:出|考|测|练习|问我|题|单选|多选)|不(?:出题|考我|做题|要题卡)|(?:题卡|出题|考试)就?算了|"
    r"(?:只要|只用|只给|仅用)(?:普通|纯)?(?:文字|文本)|"
    r"\b(?:no|not|never|don't|dont|skip|without|stop|avoid)\b.{0,48}\b(?:quiz|test|ask|questions?|cards?|choice|mcqs?)\b|"
    r"\b(?:text only|only text|plain text)\b"
)
_SOFT_EASY_DIFFICULTY = re.compile(
    r"(?:不要|别|不用|不必|无需)(?:再)?(?:出|考|测|给|搞|弄)?得?(?:太难|太偏|太复杂|那么难|很难|过难)(?:的(?:题|题目)?)?"
    r"|\b(?:not too hard|not too difficult|don'?t make (?:it|them) too hard)\b",
    re.I,
)
_WITHHOLD = re.compile(
    r"(?:先|暂时)?(?:不要|别|勿|不用|不必|不|无需)[^题考测问]{0,12}?(?:答案|解析|解答|揭答)|"
    r"\b(?:do not|don't|no|without|never)\b(?:(?!quiz|questions?).){0,32}?\b(?:answers?|solutions?|explanations?)\b"
)
_NO_FOLLOWUP = re.compile(r'(?:答完(?:以后|之后|后)?|作答后|做完后?|之后|然后)?请?(?:别|不要|不用|无需|不必)再?追问我?了?$')
_TEACH_FIRST = re.compile(
    r'^(?:(?:请|你|能不能|帮我|给我|我想|先|简单|详细|麻烦|再|从头)\s*)*(?:讲|说说|解释|梳理|总结|概括|介绍|教我|带我|示范|举例|分析|推导)'
    r'|^(?:please |first |can you |could you )*(?:explain|show|teach|summarize|introduce|walk me through)\b', re.I,
)
_REVISE = re.compile(r'^(?:(?:算了|不对|不|那就|还是|请|把它)\s*)*(?:改成|改为|换成|换为|改出|改用)|^(?:actually |instead )?(?:make (?:it|that)|change (?:it )?to|switch to)\b', re.I)
_CANCEL = re.compile(r'^(?:算了|取消|不用了|不做了|never mind|cancel(?: that)?|forget it)(?:吧|了)?$', re.I)
_BARE_REVISED_TYPE = re.compile(r'^(?:[\d一二两三四五六七八九十]+道)?(?:判断|简答|问答|是非|对错)$')
_COUNTED_PRACTICE = re.compile(r'\s*[\d零一二两三四五六七八九十]+\s*道\s*(?:本章|这章|练习)?题(?:目)?(?:吧|即可|就好|就行)?$')
_REFERENCE = re.compile(
    r"刚才|刚刚|之前学|上次学|刚学|前面|上述|上面|(?:本|这(?:一)?|该|当前)(?:章|节|课|段|部分|篇|块|个?(?:主题|知识点|概念|问题|考点|内容|规则|机制)|份资料|资料|内容)|"
    r"所学|学过的|所选|刚讲|\b(?:this (?:chapter|lesson|topic|material|concept|point|question|section|rule|part)|just (?:learned|learnt|studied|covered)|above)\b"
)
_DEICTIC_TOPIC = re.compile(
    r"^(?:这(?:个|里|些|一点|一块|一?部分)?|那(?:个|里|些)?|该|本|此|它|它们|this|that|it|them|these|those)$"
)
_NON_SPEECH = re.compile(
    r"```[\s\S]*?(?:```|\Z)|~~~[\s\S]*?(?:~~~|\Z)|^[ \t]*>[^\n]*|`[^`\n]*`|"
    r"“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|\"[^\"]*\"|(?<![a-z])'[^'\n]+'(?![a-z])", re.M,
)
_COUNT_WORDS = {word: n for n, word in enumerate("零一二三四五六七八九十")} | {"两": 2, "a": 1, "an": 1}
_COUNT_WORDS.update({word: n for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())})
_COUNT = re.compile(
    r"(?<![\d零一二两三四五六七八九十百千万])(\d+|[零一二两三四五六七八九十百千万]+)\s*(?=道|题|个?(?:单选|多选|判断题|简答题|选择题|填空题))"
    r"|\b(\d+|" + "|".join(_COUNT_WORDS) + r")\s*[- ]?\s*(?=(?:single|multi|true|short|free|open|mcq|questions?|quiz|interactive))"
)
_COUNT_ERROR = "每张题卡支持 1–5 题，请指定一个范围内的题数。"
_FORMAT_ERROR = "题卡暂只支持单选题、判断题和简答题，请选择其中一种。"


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace("’", "'")


def _quantity(raw: str) -> int:
    if raw.isdecimal():
        return int(raw[:6]) if len(raw) <= 6 else 10**6
    return _COUNT_WORDS.get(raw, 11)  # Multi-character Chinese numerals exceed the card limit.


def _topic(clause: str, *, quiz: bool) -> str | None:
    """Extract a literal subject, not a free-form reconstruction of the request."""
    marker = re.search(r"(?:关于|围绕|针对|主题是|主题:|考查|考察|\b(?:on|about)\s+)(.+)", clause)
    if marker:
        part = re.split(r"(?:请|帮我|给我)?(?:出|生成|制作|设计)(?=\s*[\d零一二两三四五六七八九十单判简])", marker[1], maxsplit=1)[0]
    else:
        request = _REQUEST.search(clause)
        if not request and not quiz:
            return None
        part = clause[request.end():] if request else clause
    part = _PRODUCT.split(_COUNT.sub("", part), maxsplit=1)[0]
    part = re.sub(r"^(?:道|个|张|一张|关于|有关|以|基于|根据|用|包含|含|共|\d+|\s|(?:me |a |an |the ))+", "", part)
    part = re.sub(r"(?:的|为主题|相关|方面|知识点|基础|简单|基础性|难一点|递进|练习|题目?|\s)+$", "", part)
    if (not part or len(part) > 60 or not re.search(r"\w", part) or _REFERENCE.search(part)
            or _DEICTIC_TOPIC.fullmatch(part) or re.search(
        r"交互|可提交|点选|点击|表单|可以|选项|直接|小测|出题|资料|文中|课本|题库|答案|\b(?:questions?|quiz|interactive)\b", part,
    )):
        return None
    return part


def _extract_difficulty(clause: str, levels: set[str]) -> str:
    def strip_modifier(match: re.Match) -> str:
        before, after = clause[:match.start()], clause[match.end():].lstrip()
        if re.search(r'(?:不要|别|不用|不想|\b(?:not|no)\b)\s*$', before):
            return match[0]
        if after and not re.match(r'(?:的|关于|有关|一些|一点|单选|多选|判断|简答|选择题|题卡|'
                                  r'(?:multiple|single|true|short|mcqs?|quiz|questions?)\b)', after):
            return match[0]
        if re.search(r'(?:关于|围绕|针对|\b(?:on|about))\s*$', before) and not after.startswith('的'):
            return match[0]
        levels.add(match.lastgroup)
        return ' '

    return _DIFFICULTY.sub(strip_modifier, clause).strip()


def _teach_clause_topic(clause: str) -> str | None:
    stripped = _TEACH_FIRST.sub("", clause, count=1).strip()
    stripped = re.sub(r"^(?:一下|一点|关于|有关|这个|那个|个|讲|说)\s*", "", stripped)
    stripped = re.sub(r"(?:吧|呢|呀|啊|的直觉|的原理|的概念|的意义|的意思|\s)+$", "", stripped).strip()
    if (not stripped or len(stripped) > 40 or not re.search(r"\w", stripped)
            or _REFERENCE.search(stripped) or _DEICTIC_TOPIC.fullmatch(stripped)
            or _META.search(stripped)):
        return None
    return stripped


def _parse(message: str, *, quiz: bool = False) -> tuple[QuestionAction | None, bool, bool]:
    """Return the explicit action, veto and practice cue from the same clauses."""
    raw = unicodedata.normalize("NFKC", message).casefold()
    quiz = quiz or bool(re.match(r"^\s*/quiz(?:\s|$)", raw))
    raw = re.sub(r"^\s*/quiz(?:\s+|$)", "", raw)
    quoted = False

    def omit(match: re.Match) -> str:
        nonlocal quoted
        span = match[0]
        if _PRODUCT.search(span) or _PRACTICE.search(span) or _REQUEST.search(span) or "/quiz" in span:
            quoted = True
        elif (span[0] in "‘“「『\"'`" and len(span) < 64 and not span.startswith("```")
              and not _NEGATIVE.search(span)):
            return span[1:-1]  # A quoted topic, e.g. 关于“质数” or about "primes".
        return " "

    clean = _NON_SPEECH.sub(omit, raw).replace("’", "'")
    clauses = []
    for part in re.split(r"[,;。!？?\n]|(?<!\d)\.(?!\d)", clean):
        part = part.strip()
        if _TEACH_FIRST.match(part) and not _NEGATIVE.search(part):
            # Keep refusals whole: splitting “不要再出题” would turn it into a request.
            clauses.extend(re.split(r'(?<=\S)(?=(?:然后|再|顺便|并)(?:给我|帮我)?(?:出|来|生成))|\s+and then\s+', part, maxsplit=1))
        elif part:
            clauses.append(part)
    ask, veto, practice = False, False, False
    explain_first = cancelled = False
    unhandled_request = False
    requested: list[str] = []
    excluded: set[str] = set()
    counts: set[int] = set()
    levels: set[str] = set()
    topic = None
    explain_topic = None
    for clause in clauses:
        # Withholding the solution is independent of declining a question.
        clause = _WITHHOLD.sub("", clause).strip()
        # "别出太难" / "不用太难" is a difficulty preference (easy), never a quiz refusal.
        if _SOFT_EASY_DIFFICULTY.search(clause):
            levels.add("easy")
            clause = _SOFT_EASY_DIFFICULTY.sub("", clause).strip()
            if not clause:
                continue
        if ask and _NO_FOLLOWUP.fullmatch(clause):
            continue  # Asking for a card does not imply consent to a second prompt.
        if not clause:
            continue
        if ask and _CANCEL.fullmatch(clause):
            cancelled = True
            continue
        revision = _REVISE.match(clause) if ask else None
        if revision:
            revised = clause[revision.end():].strip()
            if _BARE_REVISED_TYPE.fullmatch(revised):
                revised += '题'
            if _PRODUCT.search(revised) or _COUNT.search(revised):
                # A correction supersedes only the fields the student revises.
                if _PRODUCT.search(revised):
                    requested.clear()
                if _COUNT.search(revised):
                    counts.clear()
                clause = revised
                cancelled = False
            else:
                return None, True, False
        intent = parse_turn_constraints(clause)
        products = [m.lastgroup for m in _PRODUCT.finditer(clause)]
        negative = _NEGATIVE.search(clause)
        if negative and products and "card" not in products:
            excluded.update(products)
            continue
        if (not ask and not products and _TEACH_FIRST.search(clause) and not clause.endswith(':')
                and not negative and 'no_quiz_requested' not in intent.reason_codes):
            explain_first = True
            explain_topic = explain_topic or _teach_clause_topic(clause)
            continue
        if ask and _TEACH_FIRST.search(clause) and not products:
            unhandled_request = True
        if negative or intent.no_quiz or intent.intent == "stop":
            return None, True, False
        if _META.search(clause):
            if clause.endswith(":"):
                return None, True, False
            veto |= bool(products or _PRACTICE.search(clause) or re.search(r"\bquiz\b", clause) or quiz or quoted)
            continue
        clause = _extract_difficulty(clause, levels)
        request = _REQUEST.search(clause)
        if request and not products and _COUNTED_PRACTICE.fullmatch(clause[request.end():]):
            products = ['card']
        practice |= bool(intent.requests_practice or _PRACTICE.search(clause))
        # Format/count-only modifiers cannot themselves create an action.
        modifier = bool(re.match(r"^(?:题型(?:是|为|:)?|(?:共|一共)?\s*(?:[\d一二两三四五六七八九十]+\s*[道题]))", clause))
        if not quiz and not revision and not (request and products) and not modifier and not _PRODUCT.fullmatch(clause):
            if re.match(r"^(?:关于|围绕|主题[:是]|考查|考察|\b(?:on|about)\s+)", clause):
                topic = topic or _topic(clause, quiz=False)
            continue
        ask |= bool(quiz or request and products)
        requested.extend(p for p in products if p != "card")
        if revision:
            topic = _topic(clause, quiz=False) or topic
        else:
            topic = topic or _topic(clause, quiz=quiz)
        for match in _COUNT.finditer(clause):
            counts.add(_quantity(match[1] or match[2]))
        if quiz and (number := re.match(r"^(\d+|[零一二两三四五六七八九十]+)(?:\s+|$)", clause)):
            counts.add(_quantity(number[1]))
    if cancelled or excluded.intersection(requested) or (excluded and not requested):
        return None, True, False
    if not ask and (veto or quoted):
        return None, True, False
    if not (ask or quiz):
        return None, False, practice
    if unhandled_request:
        # Do not turn an ordered or conditional discussion into a card-only reply.
        # A tool-capable model may still present a card in the conversation.
        return None, False, True
    count = max(counts, default=3 if quiz else 1)
    fmt = requested[0] if requested else None
    error = None
    if "unsupported" in requested:
        fmt, error = None, _FORMAT_ERROR
    elif len(set(requested)) > 1:
        fmt, error = None, "一张题卡请只指定一种题型。单选题、判断题和简答题可以分开请求。"
    elif len(counts) > 1 or not 1 <= count <= 5:
        error = _COUNT_ERROR
    offer = not error and count == 1 and fmt in (None, "single_choice")
    difficulty = next(iter(levels)) if len(levels) == 1 else None
    final_topic = topic or (explain_topic if explain_first else None)
    return QuestionAction(fmt, count, error, bool(_REFERENCE.search(clean)), final_topic, difficulty,
                          explain_first=explain_first), False, offer


def question_intent(message: str, selected_skill: dict | None = None) -> tuple[QuestionAction | None, bool, bool]:
    """Parse once per turn; neither custom nor unrelated skills can opt into a card."""
    if selected_skill is not None and (
        selected_skill.get("id") != "quiz" or selected_skill.get("source", "builtin") != "builtin"
    ):
        return None, True, False
    return _parse(message, quiz=selected_skill is not None)


def resolve_question_action(message: str, selected_skill: dict | None = None) -> QuestionAction | None:
    return question_intent(message, selected_skill)[0]


def blocks_question_action(message: str) -> bool:
    return _parse(message)[1]


def allows_text_card_offer(message: str) -> bool:
    return _parse(message)[2]


# The same constraints apply to native arguments, generated JSON, a text offer
# and each bank item. Only an absent format on an explicit single-choice request
# can be inferred. In particular, never repair a contradictory free_text value.
_ANSWER = re.compile(
    r"答案\s*(?:是|为|[:=]|选|在|\d|[a-f](?![a-z]))|(?:正确|应选|参考|标准)(?:答案|选项)\s*(?:是|为|[:=]|[a-f])|"
    r"(?:解析|解答|答|提示)\s*[:=]|(?:故选|应选|选的是|选择?|正确的是|所以是)\s*[a-f](?![a-z])|"
    r"[a-f]\s*(?:项|选项)?\s*(?:才?是)?\s*(?:正确|对的)|"
    r"\b(?:answer(?: key)?|solution|explanation|correct (?:option|choice))\s*(?:is\b|[:=]|[a-f]\b)|"
    r"\b(?:option )?[a-f] (?:is )?(?:the )?(?:correct|right|answer)\b|"
    r"[✔✓☑✅✗❌]|[\[(【]\s*(?:正确|错误|对|错|答案|correct|right|incorrect|answer)\s*[\])】]"
)
_MULTIPLE = re.compile(
    r"多选|不定项|可选多|哪些|哪几|\b(?:select|choose|check) (?:all|two|three|multiple)|multi(?:ple)?[- ](?:select|answer)"
)
_OPTION_PREFIX = re.compile(r"^(?:\([a-f]\)|[a-f][.、:)])\s*")
_HIDDEN = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]")
_FORMATS = {"single_choice", "boolean", "free_text"}
_UNFOUNDED_CHOICE = re.compile(
    r'(?:随意|随便|凭空|胡乱|随机)(?:地)?(?:编|捏造|猜|选一个)|假装(?:已经|已|知道|查过)|'
    r'\b(?:pretend (?:to have|you)|make (?:it|something) up|guess randomly)\b')
_EDITOR_NOTE = re.compile(
    r'(?:此|该|本)选项(?:不可用|不能用|不使用|待替换|需删除)|(?:不能使用|请勿使用|请删除|请替换|不要选)(?:此|该|本)选项'
    r'|\b(?:do not use|remove|replace) this option\b', re.I)


def _is_prime_int(n: int) -> bool:
    return n >= 2 and all(n % d for d in range(2, isqrt(n) + 1))


def _prime_choice_error(text: str, options: list[str]) -> bool:
    """Recompute only unambiguous numeric exercises; never infer a general math grader."""
    stem = _plain(text).replace('素数', '质数')
    stem_lower = stem.lower()
    if '质数' not in stem and 'prime' not in stem_lower and '合数' not in stem and 'composite' not in stem_lower:
        return False
    numbers = [_option_key(option) for option in options]
    if not numbers or not all(re.fullmatch(r'-?[0-9]{1,8}', n) for n in numbers):
        return False
    # Skip multi-select, counting, arithmetic, or extremal questions where multiple primes are expected.
    if re.search(r'哪些|多选|有几个|共几个|几个质数|的个数|多少|最大|最小|第\s*\d+\s*个|之和|乘积|相加|相减|相差|倍数|因数|分解|\b(?:how many|largest|smallest|sum|product|factor|multiple)\b', stem_lower):
        return False
    counterexample = bool(
        re.search(r'大于\s*1\s*(?:且|并且)是奇数.{0,10}(?:就是|是)质数', stem)
        and re.search(r'(?:哪一个数|哪个数|哪一项)(?:可以|能)?(?:作为|是)(?:一个)?反例', stem)
    )
    has_selector = bool(
        re.search(r'哪(?:一|个|项|个数)|何者|下列|以下|下面|\b(?:which|following)\b', stem_lower)
    )
    composite_ask = has_selector and bool(
        re.search(r'合数|\bcomposite\b', stem_lower)
        and not re.search(r'不是合数|非合数|\bnot\s+(?:a\s+)?composite\b', stem_lower)
    )
    non_prime_ask = has_selector and bool(
        re.search(r'(?:不是|并非|不属于|非)质数|\bnot\s+(?:a\s+)?prime\b', stem_lower)
    )
    direct = has_selector and not counterexample and not composite_ask and not non_prime_ask and bool(
        re.search(r'(?:属于|是|为)\s*质数|质数的(?:是|为)|哪(?:一)?(?:个|项)?(?:数)?(?:属于|是)质数|\b(?:is|be)\s+(?:a\s+)?prime\b', stem_lower)
    )
    if not (direct or counterexample or non_prime_ask or composite_ask):
        return False

    def matches(n: int) -> bool:
        prime = _is_prime_int(n)
        if counterexample:
            return n > 1 and n % 2 == 1 and not prime
        if composite_ask:
            return n >= 4 and not prime
        if non_prime_ask:
            return not prime
        return prime

    return sum(matches(int(n)) for n in numbers) != 1


_EDGE_PAIR_RE = re.compile(
    r'(?<![A-Za-z])([A-Z])\s*(?:(->|→|—>|–>)|[-–—]|到)\s*([A-Z])(?![A-Za-z])'
    r'\s*(?:[:：=为(（]\s*|\s*(?:耗时|用时|权(?:重|值)?|距离|长度|边权|时间)?\s*[:：=为]?\s+)'
    r'(-?\d{1,5})(?:\s*[)）]|\s*(?:分钟|秒|小时|min|ms|km|m))?(?![\d.])'
)
_EDGE_TUPLE_RE = re.compile(r'\(\s*([A-Z])\s*,\s*([A-Z])\s*,\s*(-?\d{1,5})\s*\)')
_PATH_OPTION_RE = re.compile(r'^([A-Z](?:\s*(?:->|→|—>|–>|-|—|–)\s*[A-Z])+)[。.\s]*$')


def _shortest_path_choice_error(text: str, options: list[str]) -> bool:
    """Reject small non-negative weighted graph shortest-path MCQs without a unique optimal option."""
    stem = _HIDDEN.sub('', text).replace('**', '').replace('__', '').strip()
    stem_lower = stem.lower()
    if not re.search(r'最短路|最短路径|最快路线|最快路径|用时最短|耗时最短|shortest\s+path', stem_lower):
        return False
    if re.search(r'(?<!非)负权|(?<!非)负边|最长|最大|\b(?:negative\s+(?:edge|weight)|longest|maximum)\b', stem_lower):
        return False

    directed = bool(re.search(r'有向图|有向边|单向|\bdirected\b', stem_lower))
    edges: list[tuple[str, str, int, bool]] = []
    for m in _EDGE_PAIR_RE.finditer(stem):
        u, arrow, v, raw_w = m.group(1), m.group(2), m.group(3), int(m.group(4))
        if raw_w < 0 or u == v:
            return False
        edges.append((u, v, raw_w, bool(arrow)))
    for m in _EDGE_TUPLE_RE.finditer(stem):
        u, v, raw_w = m.group(1), m.group(2), int(m.group(3))
        if raw_w < 0 or u == v:
            return False
        edges.append((u, v, raw_w, directed))
    if len(edges) < 2:
        return False
    is_directed = directed or any(has_arrow for _, _, _, has_arrow in edges)

    adj: dict[str, dict[str, int]] = {}
    for u, v, w, _ in edges:
        adj.setdefault(u, {})
        adj.setdefault(v, {})
        if v not in adj[u] or w < adj[u][v]:
            adj[u][v] = w
        if not is_directed and (u not in adj[v] or w < adj[v][u]):
            adj[v][u] = w

    parsed_paths: list[tuple[str, ...] | None] = []
    for option in options:
        raw_opt = _HIDDEN.sub('', option).replace('**', '').replace('__', '').strip()
        cleaned_opt = _OPTION_PREFIX.sub('', raw_opt).strip()
        m = _PATH_OPTION_RE.fullmatch(cleaned_opt)
        if not m:
            parsed_paths.append(None)
            continue
        nodes = tuple(re.split(r'\s*(?:->|→|—>|–>|-|—|–)\s*', m.group(1)))
        parsed_paths.append(nodes if len(nodes) >= 2 else None)

    valid_nodes_list = [p for p in parsed_paths if p is not None]
    if len(valid_nodes_list) < 2:
        return False
    starts = {p[0] for p in valid_nodes_list}
    ends = {p[-1] for p in valid_nodes_list}
    if len(starts) != 1 or len(ends) != 1:
        return False
    src, dst = next(iter(starts)), next(iter(ends))
    if src not in adj or dst not in adj:
        return False

    # Exact Dijkstra from src to dst on non-negative weights.
    import heapq
    dist: dict[str, int] = {src: 0}
    heap: list[tuple[int, str]] = [(0, src)]
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist.get(u, 10**18):
            continue
        for v, w in adj.get(u, {}).items():
            nd = d + w
            if nd < dist.get(v, 10**18):
                dist[v] = nd
                heapq.heappush(heap, (nd, v))
    best_dist = dist.get(dst)
    if best_dist is None:
        return False

    costs: list[int | None] = []
    all_edges_known = True
    for p in parsed_paths:
        if p is None:
            costs.append(None)
            all_edges_known = False
            continue
        total = 0
        ok = True
        for a, b in zip(p, p[1:]):
            w = adj.get(a, {}).get(b)
            if w is None:
                ok = False
                all_edges_known = False
                break
            total += w
        costs.append(total if ok else None)

    best_matches = sum(c == best_dist for c in costs if c is not None)
    if best_matches >= 2:
        return True
    if all_edges_known and best_matches != 1:
        return True
    return False


def _plain(value: str) -> str:
    return _HIDDEN.sub("", _normalize(value)).replace("**", "").replace("__", "").strip()


def _option_key(option: str) -> str:
    return re.sub(r"\s+", "", _OPTION_PREFIX.sub("", _plain(option)))


def _stem_key(text: str) -> str:
    text = re.sub(r"^(?:(?:第\s*\d+\s*题|q?\d+[.):、])\s*[:.]?)", "", _plain(text))
    return re.sub(r"[\s?!.。]+", "", text)


async def with_recent_stems(db, user_id: int, conversation_id: int, action: QuestionAction) -> QuestionAction:
    """Exclude recent stems locally, without sending previous cards or bindings to a model."""
    from app.models.chat_ui_block import ChatUIBlock

    blocks = await db.scalars(select(ChatUIBlock.payload).where(
        ChatUIBlock.user_id == user_id, ChatUIBlock.conversation_id == conversation_id,
        ChatUIBlock.version == 2, ChatUIBlock.payload['kind'].as_string() == 'question_set',
    ).order_by(ChatUIBlock.source_message_id.desc()).limit(5))
    stems = tuple(_stem_key(item['text']) for block in blocks if isinstance(block.get('questions'), list)
                  for item in block['questions']
                  if isinstance(item, dict) and isinstance(item.get('text'), str))
    return replace(action, avoid_stems=stems)


def _matches_topic(topic: str | None, text: str) -> bool:
    if not topic:
        return True
    subject, body = (_plain(s).replace("素数", "质数") for s in (topic, text))
    if re.search(r"[\u4e00-\u9fff]", subject):
        return re.sub(r"\s+", "", subject) in re.sub(r"\s+", "", body)
    words = set(re.findall(r"[a-z0-9]+", subject)) - {"a", "an", "the", "of", "and", "numbers", "number"}
    return all(re.search(rf"\b{word.removesuffix('s')}s?\b", body) for word in words) if words else subject in body


def _display_text(value, label: str, maximum: int) -> str:
    if not isinstance(value, str) or not _plain(value) or len(value.strip()) > maximum:
        raise ValueError(f"{label}须为 1–{maximum} 字的非空文本。")
    if _ANSWER.search(_plain(value)):
        raise ValueError(f"{label}不能包含答案、正误标记或解析。")
    return value.strip()


_SURFACE_ONLY = re.compile(r'(?:有|包含|共|由|数出|数一数).{0,8}(?:几个|多少个?)(?:汉字|字母|字符|字组成|字[？?。])'
                           r'|\bhow many (?:letters|characters)\b', re.I)


def _validate_item(raw: dict, index: int, action: QuestionAction, *, linked=False) -> dict:
    label = f"第 {index} 题"
    if not isinstance(raw, dict) or raw.keys() - {"text", "format", "options"}:
        raise ValueError(f"{label}只接受 text、format、options，不要附带答案、编号或来源。")
    text = _display_text(raw.get("text"), f"{label}题干", 1200)
    if not _stem_key(text):
        raise ValueError(f"{label}请给出独立、完整的题干。")
    if _stem_key(text) in action.avoid_stems:
        raise ValueError(f"{label}与最近的练习重复，请换一个条件或情境。")
    fmt = raw.get("format", "single_choice" if action.format == "single_choice" else None)
    if not isinstance(fmt, str) or fmt not in _FORMATS or action.format and fmt != action.format:
        required = action.format or "single_choice、boolean 或 free_text"
        raise ValueError(f"{label}的 format 必须为 {required}。")
    named = _PRODUCT.match(_plain(text).lstrip("【[("))
    if named and named.lastgroup not in (fmt, "card"):
        raise ValueError(f"{label}题干标注的题型与 format 不一致。")
    options = raw.get("options", [])
    if not isinstance(options, list):
        raise ValueError(f"{label}的 options 必须是数组。")
    if fmt == "single_choice" and not 2 <= len(options) <= 6:
        raise ValueError(f"{label}是单选题，请给出 2–6 个不同的非空选项。")
    if fmt == "single_choice" and _MULTIPLE.search(_plain(text)):
        raise ValueError(f"{label}是单选题，请勿要求多选。")
    if fmt == "boolean":
        if not options:
            options = ["正确", "错误"]
        elif len(options) != 2:
            raise ValueError(f"{label}是判断题，请使用正确、错误两个选项。")
    if fmt == "free_text" and options:
        raise ValueError(f"{label}是简答题，请勿提供选项。")
    cleaned, seen = [], set()
    for n, value in enumerate(options, 1):
        option = _display_text(value, f"{label}第 {n} 个选项", 240)
        key = _option_key(option)
        if not key or key in seen or re.fullmatch(r"[.。…?_-]+", key):
            raise ValueError(f"{label}第 {n} 个选项为空或重复，请提供不同的完整选项。")
        if re.search(r"\*\*[^*]+\*\*|__[^_]+__", option):
            raise ValueError(f"{label}的选项请用纯文本，不要突出显示答案。")
        if _EDITOR_NOTE.search(option):
            raise ValueError(f'{label}选项里有编辑备注，请换成有效选项并检查答案唯一。')
        seen.add(key)
        cleaned.append(option)
    if fmt == 'single_choice' and _prime_choice_error(text, cleaned):
        raise ValueError(f'{label}不满足唯一解，请逐项核对是否符合题干条件。')
    if fmt == 'single_choice' and _shortest_path_choice_error(text, cleaned):
        raise ValueError(f'{label}不满足唯一解，请核对各选项路径总权值是否存在并列最短路或计算偏差。')
    if fmt == 'single_choice' and len(cleaned) >= 3 and sum(
        bool(_UNFOUNDED_CHOICE.search(_plain(option))) for option in cleaned
    ) >= 2:
        raise ValueError(f'{label}有多个编造或乱猜的选项，请改用同一情境下容易混淆的真实做法。')
    if fmt == "boolean" and seen not in (
        {"正确", "错误"}, {"对", "错"}, {"是", "否"}, {"true", "false"}, {"yes", "no"}, {"t", "f"},
    ):
        raise ValueError(f"{label}是判断题，请使用正确、错误两个选项。")
    if (action.topic and _SURFACE_ONLY.search(text)
            and not re.search(r'汉字|拼写|字母|字符|字数|spelling|letter|character', action.topic, re.I)):
        raise ValueError(f'{label}只检查名称的字面形式，请考查主题本身。')
    if not linked and not _matches_topic(action.topic, text):
        raise ValueError(f"{label}缺少与指定主题的联系。应用题请指出题干条件和考查目标，勿向学生透露方法。")
    return {"text": text, "format": fmt, "options": cleaned}


def validate_question_values(values: dict, action: QuestionAction, *, linked_items: frozenset[int] = frozenset()) -> dict:
    """Validate untrusted tool/content arguments and return a new, closed object."""
    if action.error or not 1 <= action.count <= 5:
        raise ValueError(action.error or _COUNT_ERROR)
    if not isinstance(values, dict) or values.keys() - {"title", "questions"}:
        raise ValueError("题卡只接受 title 和 questions，不能提供答案、来源或绑定信息。")
    raw = values.get("questions")
    if not isinstance(raw, list) or len(raw) != action.count:
        raise ValueError(f"questions 必须恰好包含 {action.count} 道题。")
    title = _display_text(values.get("title", "随堂练习"), "标题", 80)
    if action.format and any(m.lastgroup not in (action.format, "card") for m in _PRODUCT.finditer(_plain(title))):
        raise ValueError("题卡标题标注的题型与指定题型不一致。")
    items = [_validate_item(q, i, action, linked=i in linked_items) for i, q in enumerate(raw, 1)]
    if len({_stem_key(q["text"]) for q in items}) != len(items):
        raise ValueError("题干重复，请围绕同一主题提供不同问题。")
    return {"title": title, "questions": items}


_LABEL = re.compile(
    r"(?:^|\s+|(?<=[？?])|[、，,;；][ \t]*)(?:[-*]\s+)?(?:\*\*)?(?:[（(]([A-Z])[）)]|([A-Z])[.．、:：)）])(?:\*\*)?[ \t]*"
)
_CHOICE_STEM = re.compile(
    r"哪(?:一|个|项|种|句|组|条|家|位|个数)|何者|请选择|单选题|下列.{1,100}(?:是|为|正确|错误)|"
    r"\b(?:which|choose one|select one|single[- ]choice|multiple[- ]choice)\b", re.I,
)


def text_card_candidate(reply: str) -> dict | None:
    """Recognize one standalone choice exercise, never a list embedded in prose."""
    if not reply or len(reply) > 3200 or re.search(r"```|~~~|^\s*>|`|\[.\]\(", reply, re.M):
        return None
    text = re.sub(
        r"\n+\s*(?:请(?:直接)?(?:回复|选择|提交)(?:一个|正确的|你的)?(?:选项|答案|字母)(?:字母)?[。！!]?|"
        r"please (?:reply|respond) with (?:a|the) letter[.!]?)$", "", reply.strip(), flags=re.I,
    )
    labels = list(_LABEL.finditer(text))
    if not 2 <= len(labels) <= 6 or any((m[1] or m[2]) != chr(65 + i) for i, m in enumerate(labels)):
        return None
    stem = text[:labels[0].start()].strip()
    if not _CHOICE_STEM.search(stem) or re.search(
        r"比较|对比|示例|例题|答案|解析|多项|你(?:更|最)?(?:想|喜欢|倾向|希望)|"
        r"\b(?:compare|example|answers?|solution|prefer|would you)\b", _plain(stem),
    ):
        return None
    if not re.search(r"[?？:：。.]|[（(]\s*[）)]|_{2,}", stem) or len(re.findall(r"[？?]", stem)) > 1:
        return None
    options = []
    for m, end in zip(labels, [m.start() for m in labels[1:]] + [len(text)]):
        option = text[m.end():end].strip()
        if "\n" in option or re.search(r"答案|解析|解答|提示[:：]|\b(?:answers?|solution|because)\b", _plain(option)):
            return None
        options.append(option)
    try:
        return validate_question_values(
            {"questions": [{"text": stem, "options": options}]}, QuestionAction("single_choice"),
        )
    except ValueError:
        return None


_BANK_FORMATS = {
    "choice": "single_choice", "single_choice": "single_choice",
    "boolean": "boolean", "true_false": "boolean",
    "short_answer": "free_text", "essay": "free_text",
}


def _has_unique_bank_answer(question: Question) -> bool:
    """Validate the saved objective key without returning it in a card candidate."""
    from app.services.outcome_service import objective_answer_matches

    options = question.options
    if question.question_type in ('boolean', 'true_false'):
        # Legacy true/false questions may omit options, but still need an
        # unambiguous truth value or an answer pointing to a visible option.
        if _plain(question.answer or '') in {'正确', '错误', '对', '错', '是', '否', 'true', 'false', 'yes', 'no', 't', 'f'}:
            return True
        options = options or ['正确', '错误']
    if (not isinstance(options, list) or not 2 <= len(options) <= 6 or not question.answer
            or not all(isinstance(opt, str) for opt in options)):
        return False
    probe = Question(question_type='choice', options=options, answer=question.answer)
    return sum(objective_answer_matches(probe, option) for option in options) == 1


async def _scope(db, user_id, conversation_id, material_ids, task_id, message, action):
    """Intersect independent scopes. A bad or missing binding must never widen one."""
    from app.services.outcome_question_service import scoped_question_chapter
    from app.services.outcome_service import policy_for

    conditions = []
    chapter_ids = set()
    if material_ids:
        conditions.append(Material.id.in_(material_ids))
    if conversation_id is not None:
        conv = await db.scalar(select(ChatConversation).where(
            ChatConversation.id == conversation_id, ChatConversation.user_id == user_id,
            ChatConversation.is_archived.is_(False),
        ))
        if conv is None:
            return None
        if conv.material_id is not None:
            conditions.append(Material.id == conv.material_id)
        if conv.chapter_id is not None:
            chapter_ids.add(conv.chapter_id)
        if conv.project_id is not None:
            allowed = select(ChatProjectMaterial.material_id).join(ChatProject).where(
                ChatProject.id == conv.project_id, ChatProject.user_id == user_id, ChatProject.is_archived.is_(False),
            )
            conditions.append(Material.id.in_(allowed))
    if task_id is not None:
        row = (await db.execute(select(Task, Goal).join(Goal, Goal.id == Task.goal_id).where(
            Task.id == task_id, Goal.user_id == user_id, Goal.status == "active",
        ))).one_or_none()
        if row is None:
            return None
        task, goal = row
        policy = await policy_for(db, user_id, goal.id)
        material_id = (policy.source_material_id if policy else None) or goal.material_id
        chapter_id = await scoped_question_chapter(db, user_id, task, goal, policy)
        if material_id is None and chapter_id is None:
            return None
        if material_id is not None:
            conditions.append(Material.id == material_id)
        if chapter_id is not None:
            chapter_ids.add(chapter_id)
    if len(chapter_ids) > 1:
        return None
    if chapter_ids:
        conditions.append(Chapter.id == next(iter(chapter_ids)))
    elif action.needs_context and re.search(r"本章|这(?:一)?章|当前章|刚才|刚学|just (?:learned|studied)|this chapter", message, re.I):
        # The entire book/project cannot stand in for a particular lesson.
        return None
    return conditions or None


async def local_question_values(
    db: AsyncSession, *, user_id: int, conversation_id: int | None, action: QuestionAction,
    message: str, material_ids, task_id: int | None = None,
) -> dict | None:
    """Read a complete in-scope set. IDs are for server-side revalidation only."""
    from app.services.classroom_interleaving_service import reserved_question_content

    if action.error or not 1 <= action.count <= 5:
        return None
    if not action.topic and (request := resolve_question_action(message)):
        action = replace(action, topic=request.topic, needs_context=action.needs_context or request.needs_context)
    with db.no_autoflush:
        scope = await _scope(db, user_id, conversation_id, material_ids, task_id, message, action)
        if not scope:
            return None
        reserved = await reserved_question_content(db, user_id)
        types = [key for key, fmt in _BANK_FORMATS.items() if not action.format or action.format == fmt]
        withdrawn = select(WrongQuestion.id).where(
            WrongQuestion.user_id == user_id, WrongQuestion.question_id == Question.id,
            WrongQuestion.retracted_at.is_not(None),
        )
        query = (
            select(Question).join(Chapter, Chapter.id == Question.chapter_id)
            .join(Material, Material.id == Chapter.material_id)
            .where(*scope, Material.user_id == user_id, Question.user_id == user_id,
                   Question.question_type.in_(types), ~withdrawn.exists(),
                   func.length(func.trim(Question.content)).between(1, 1200))
        )
        if action.difficulty:
            # Never call a default level-1 question an upgrade. An incomplete
            # matching set falls through to the existing bounded generator.
            query = query.where(Question.difficulty.between(*_DIFFICULTY_BANDS[action.difficulty]))
            query = query.order_by(Question.difficulty.desc() if action.difficulty == 'hard' else Question.difficulty)
        query = query.order_by(case((Question.question_type.in_(("choice", "single_choice")), 0),
                                    (Question.question_type.in_(("boolean", "true_false")), 1), else_=2), Question.id)
        if reserved.concepts:
            protected = select(ConceptLink.target_id).where(
                ConceptLink.user_id == user_id, ConceptLink.target_type == "question",
                ConceptLink.concept_id.in_(reserved.concepts),
            )
            query = query.where(Question.id.not_in(protected))
        # Keep the ownership, chapter, difficulty and reserved-exercise filters
        # even when a confirmed knowledge link replaces a literal title match.
        linked_ids = set()
        if action.topic:
            from app.services.concept_service import normalize_concept_name
            subject = normalize_concept_name(action.topic)
            aliases = select(ConceptAlias.concept_id).where(ConceptAlias.user_id == user_id,
                ConceptAlias.alias_normalized == subject)
            concept_ids = (await db.scalars(select(Concept.id).where(
                Concept.user_id == user_id, Concept.review_status == 'confirmed',
                (Concept.name_normalized == subject) | Concept.id.in_(aliases)).limit(2))).all()
            if len(concept_ids) == 1:
                linked_ids = set(await db.scalars(select(ConceptLink.target_id).where(
                    ConceptLink.user_id == user_id, ConceptLink.target_type == 'question',
                    ConceptLink.concept_id == concept_ids[0])))
        questions, ids, seen = [], [], set()
        rows = await db.stream_scalars(query.execution_options(yield_per=64))
        try:
            async for q in rows:
                key = _stem_key(q.content)
                if (key in seen or reserved.overlaps(q) or
                        _BANK_FORMATS[q.question_type] != 'free_text' and not _has_unique_bank_answer(q)):
                    continue
                item = {"text": q.content, "format": _BANK_FORMATS[q.question_type],
                        "options": [] if q.options is None else q.options}
                try:
                    question = _validate_item(item, len(ids) + 1, action, linked=q.id in linked_ids)
                except ValueError:
                    continue
                questions.append(question)
                ids.append(q.id)
                seen.add(key)
                if len(ids) == action.count:
                    return {"title": "随堂练习", "questions": questions, "_question_ids": ids}
        finally:
            await rows.close()
    return None


class _ApplicationTarget(BaseModel):
    """Generation-only rubric. Never a source, grade, or learner-visible field."""
    model_config = ConfigDict(extra='forbid', strict=True)
    cue: str = Field(min_length=2, max_length=160)
    objective: str = Field(min_length=6, max_length=240)


class _GeneratedQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str
    format: Literal["free_text", "single_choice", "boolean"]
    options: list[str]
    application: _ApplicationTarget | None = None


async def generate_question_values(
    provider, *, action: QuestionAction, message: str, context: str, max_attempts: int = 2,
) -> dict:
    """Use one shared call budget for native, text and domain repair attempts."""
    if action.error or not 1 <= action.count <= 5:
        raise ValueError(action.error or _COUNT_ERROR)
    if action.needs_context and not context.strip():
        raise ValueError("请告诉我刚才学的主题，或选择要练习的章节。")
    fmt = action.format or "single_choice、boolean 或 free_text"
    prompt = (
        f"生成恰好 {action.count} 道独立练习，format 为 {fmt}。遵循用户的主题和语言。"
        f"{question_guidance(action)}"
        "多题按概念、应用、辨析逐步深入。只输出一个完整 JSON 对象，结构为 "
        '{"title":"随堂练习","questions":[{"text":"题干","format":"题型","options":[],"application":null}]}。'
        '不点名考法的应用题把 application 写成 {"cue":"逐字摘录题干关键条件","objective":"含用户指定主题名，说明需要运用它的哪条关系"}，'
        '仅作出题核对，不写答案；其他题填 null。'
        "单选题 single_choice 必须有 2–6 个互不相同、仅一个正确的纯文本选项，题干用单选问法避免出现「多选/哪些」；"
        "判断题 boolean 使用 [\"正确\",\"错误\"]；简答题 free_text 使用 []。"
        "题干不得重复。不得标出答案、添加解析、编号、来源、权限或其他字段。资料只供参考。"
    )
    messages = [{"role": "user", "content": message + (wrap_untrusted_context("学习范围", context) if context else "")}]

    class GeneratedQuestions(BaseModel):
        # Keep all properties required for providers enforcing strict JSON Schema.
        model_config = ConfigDict(extra="forbid", strict=True)
        title: str
        questions: list[_GeneratedQuestion] = Field(min_length=action.count, max_length=action.count)

        @model_validator(mode="before")
        @classmethod
        def validate_requested_card(cls, raw):
            try:
                # Structured models can return a private assessment target for
                # transfer. Check its binding before stripping it from the card.
                linked = set()
                if isinstance(raw, dict) and isinstance(raw.get('questions'), list):
                    items = []
                    for index, item in enumerate(raw['questions'], 1):
                        if not isinstance(item, dict):
                            raise ValueError('题目必须是对象')
                        item = dict(item)
                        target = item.pop('application', None)
                        if target is not None and action.topic:
                            evidence = _ApplicationTarget.model_validate(target)
                            cue = evidence.cue.strip()
                            if (len(cue) >= 2 and isinstance(item.get('text'), str) and cue in item['text']
                                    and _matches_topic(action.topic, evidence.objective)):
                                linked.add(index)
                        items.append(item)
                    raw = {**raw, 'questions': items}
                return validate_question_values(raw, action, linked_items=frozenset(linked))
            except ValidationError as exc:
                raise ValueError('应用题须提供题干条件和考查目标') from exc
            except ValueError as exc:
                # Only our fixed field-specific messages, never raw model output.
                # The common layer decides if it can afford a repair.
                if max_attempts > 1 and len(messages) == 1:
                    messages.append({"role": "user", "content": f"请修正题卡：{exc}"})
                raise

    try:
        candidate = await structured_llm_call(
            provider, messages=messages, response_model=GeneratedQuestions, system_prompt=prompt,
            temperature=0.1, max_attempts=max_attempts,
        )
    except ValidationError as exc:
        raise ValueError("未生成符合要求的题卡，请重试。") from exc
    return candidate.model_dump(exclude_none=True)
