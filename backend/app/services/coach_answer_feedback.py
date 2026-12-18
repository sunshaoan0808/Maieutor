"""F8 / G2 D05-D07: source-bound, reversible coach practice & open L1/L1.5 evidence (never planning or L2 writes)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import re
from typing import Any, Literal
import unicodedata

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.concept import Concept, ConceptAlias, ConceptLink, ConceptSourceEvidence
from app.models.goal import Goal, Task
from app.models.learner_model import LearnerEvidence
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.services.concept_service import normalize_concept_name
from app.services.entity_resolution_service import find_known_concept_identity
from app.services.learning_candidates import goal_material_ids
from app.services.learning_event_service import record_learning_event
from app.services.learner_model_service import recompute_concept_state
from app.services.open_learning_evidence import (
    HintExposure,
    OpenLearningMode,
    RubricPointInput,
    RubricPointStatus,
    UnderstandingFacet,
    classify_open_learning_mode,
    evaluate_l1_rubric_points,
)
from app.utils.utc import to_db_utc, to_utc, to_utc_iso, utc_now_db

COACH_PRACTICE_SOURCES: tuple[str, ...] = ("coach_chat", "coach_practice_feedback")
COACH_L1_SOURCE_TYPE = "coach_l1_feedback"
COACH_L1_EVIDENCE_TIER = "teaching_l1"

COACH_PRACTICE_INSTRUCTIONS = """
当用户实际回答你上一轮明确提出的练习、问题或复述任务时，第一行先给结论：
「✅ 正确」「🟡 部分正确」「❌ 不正确」。再用一两句话指出对错，不正确时给正确答案或关键提示，最后给具体下一步。
English: Start with "✅ Correct", "🟡 Partly correct", or "❌ Not quite"; explain what was right or wrong, give a correction or key hint when needed, and end with one concrete next step.
苏格拉底式追问不能替代结论。普通聊天、用户提问、AI自己的例子都不是用户作答。接上一问的短答、公式、选项也可以是作答；若还带追问，先评判断，再答追问，只摘作答部分。自述懂了不是作答。
仅当本轮可用工具包含record_practice_result且用户实际作答后才调用；question逐字摘自上一轮练习，user_answer逐字摘自本轮用户答案。若上轮有题卡，讲评和引用以题卡实际代码和选项为准，不把教材的示范当成这道题。若原题自相矛盾，先更正题面，不按错误题面评价学员。工具调用前后合计只输出一次判定；学员已自行纠正时，点明改对之处即可，不立即再考同一点。
工具不可用或未返回recorded=true时，只反馈对错，不得声称已经记录；撤销后的记录不得重建。
教材核对提供chapter_id、reference_quote（本章连续原文）、reference_answer（引文中的答案片段）；rubric_points逐项摘录引文作label，source_ref省略或填chapter:章节ID。探索讨论不强套判据；无法核对或信心不足用confidence=low。
仅当学员自己解释时才填facets，明确attributed_to=learner，evidence_quote逐字摘自user_answer中的理由。例如“逐项相乘再相加，所以只得到一个数”可作mechanism依据；只选B、关键词、照抄原文或教练补出的理由均不填。即使信心高也不宣称已独立通过或掌握。
明确讲错机制时用mechanism的contradicted，misconception_key按同一误解沿用稳定短名；讲清关键差别后用covered并引用纠正理由。hint_exposure如实填写，不明用unknown。
学员自己构造反例、给出检验过程并改判时，可在 self_check 依次逐字摘出这三段不同的原话；仅自述、照做示范或缺任一步则省略。
自动记录可撤销，不出记录草案。答错时保留实际作答供课后核对；仅在用户明确要求现在收录时用 add_wrong_question 提出待确认草案。
不得据此创建目标或任务。
""".strip()


COACH_PRACTICE_INSTRUCTIONS_NO_TOOLS = """
当用户实际回答你上一轮明确提出的练习、问题或复述任务时，第一行先给结论：
「✅ 正确」「🟡 部分正确」「❌ 不正确」。再用一两句话指出对错，不正确时给正确答案或关键提示，最后给具体下一步。
English: Start with "✅ Correct", "🟡 Partly correct", or "❌ Not quite"; explain what was right or wrong, give a correction or key hint when needed, and end with one concrete next step.
苏格拉底式追问不能替代结论。普通聊天、用户提问、AI自己的例子都不是用户作答。接上一问的短答、公式、选项也可以是作答；若还带追问，先评判断，再答追问，不补造理由。自述懂了不是作答。
当前对话没有保存工具，只反馈用户真实作答的对错，不得声称已记录练习、掌握度已更新或已加入错题本；撤销后的记录不得重建。
无法核对标准或信心不足时明确说明不确定。即使信心高也不宣称已独立通过或掌握。
不得据此创建目标或任务。
""".strip()


class RubricPointArgument(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    point_id: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=200, description="从 reference_quote 逐字摘录的本项判据")
    status: RubricPointStatus
    has_source_grounding: bool | None = None
    source_ref: str | None = Field(default=None, max_length=200, description="省略，或 chapter:<本章ID>")
    quote_only: bool = False
    keyword_only: bool = False


class FacetObservationArgument(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    facet: UnderstandingFacet
    verdict: Literal["covered", "partial", "contradicted", "unknown"]
    attributed_to: Literal["learner", "model", "unknown"] = "unknown"
    evidence_quote: str | None = Field(default=None, max_length=1000, description="本轮 user_answer 中学员本人解释该维度的连续原话，不能只引用选项或术语")
    hint_exposure: HintExposure | None = None
    quote_only: bool = False


class LearnerCheck(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    counterexample: str = Field(min_length=1, max_length=500)
    verification: str = Field(min_length=1, max_length=500)
    revision: str = Field(min_length=1, max_length=500)


class PracticeResultArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question: str = Field(min_length=1, max_length=500)
    user_answer: str = Field(min_length=1, max_length=1000)
    verdict: Literal["correct", "partial", "wrong"]
    concept: str | None = Field(default=None, max_length=80)
    chapter_id: int | None = Field(default=None, gt=0)
    reference_answer: str | None = Field(default=None, max_length=1000, description="教材核对时摘自 reference_quote 的答案片段")
    reference_quote: str | None = Field(default=None, max_length=1000, description="已绑定章节中包含各项判据的连续原文")
    confidence: Literal["high", "low"] = "low"
    # Optional G2 D05-D07 open-ended L1/L1.5 fields (safe defaults when omitted).
    mode: OpenLearningMode | None = None
    task_intent: str | None = Field(default=None, max_length=80)
    source_kind: str | None = Field(default=None, max_length=60)
    file_extension: str | None = Field(default=None, max_length=20)
    reasonable_disagreement: bool = False
    rubric_points: list[RubricPointArgument] | None = None
    facets: list[FacetObservationArgument] | None = None
    self_check: LearnerCheck | None = None
    hint_exposure: HintExposure = "unknown"
    misconception_key: str | None = Field(default=None, max_length=120, description="同一机制误解沿用同一短名，例如 concat_instead_of_sum；缺少具体解释时省略")
    dimension: str | None = Field(default=None, max_length=80)
    attempt_id: str | None = Field(default=None, max_length=128)
    turn_seq: int | None = Field(default=None, ge=0)
    observed_at: datetime | str | None = None
    evaluated_at: datetime | str | None = None
    criterion_version: str = Field(default="l1-open-v1", min_length=1, max_length=64)
    source_material_id: int | None = Field(default=None, gt=0)
    source_chapter_id: int | None = Field(default=None, gt=0)
    goal_id: int | None = Field(default=None, gt=0)
    task_id: int | None = Field(default=None, gt=0)
    concept_id: int | None = Field(default=None, gt=0)
    prior_turn_concept_id: int | None = Field(default=None, gt=0)
    conversation_id: int | None = Field(default=None, gt=0)
    revoked: bool = False
    quote_only: bool = False
    keyword_only: bool = False


@dataclass(frozen=True)
class ResolvedOpenConcept:
    """D05 concept resolution outcome for an open learning turn."""

    concept_id: int | None
    concept_name: str | None
    resolution_source: Literal[
        "explicit_id",
        "canonical_exact",
        "alias_exact",
        "anaphora_prior_turn",
        "ambiguous_local_only",
        "unresolved",
    ]
    ambiguous: bool = False
    candidate_concept_ids: tuple[int, ...] = ()
    matched_label: str | None = None


def _text(value: str | None) -> str:
    return " ".join((value or "").split())


def feedback_matches_verdict(text, verdict):
    """A completed turn need not have actually returned the tool's judgment."""
    marker = {'correct': r'正确|correct\b', 'partial': r'部分正确|partly correct\b|partially correct\b',
              'wrong': r'不正确|错误|not quite\b|incorrect\b'}.get(verdict)
    return bool(marker and re.match(rf'^[\s#*✅🟡❌]*(?:{marker})', text or '', re.I))


_CHOICE_WORDS = re.compile(
    r"我|认为|觉得|猜|的|正确|最终|答案|应该|就是|是|选项|选择|选|第|个|项|吧|了|为|答|这道题|这题|"
    r"\b(?:i|think|choose|pick|my|the|correct|final|answer|is|option|choice|and|or)\b",
    re.IGNORECASE,
)
_QUOTE_PREFIX = re.compile(r"^(?:原文|教材|书中|题目|你)(?:里|上)?(?:写着|说过|说|写道|指出|是)?[：:\s]*")


def _selection(text: str) -> bool:
    normalized = unicodedata.normalize('NFKC', text)
    remainder = _CHOICE_WORDS.sub('', normalized)
    return bool(re.fullmatch(r'[\W_]*[a-h](?:[\W_]+[a-h])*[\W_]*', remainder, re.I))


def _conclusion(text: str) -> str:
    # Only compare literal notational variants. Don't remove negation, case,
    # exponents, or algebraic conditions and never evaluate arbitrary expressions.
    text = text.strip(' 。.!！`$')
    text = re.sub(r'\s*([≠=<>≤≥()])\s*', r'\1', text)
    return re.sub(r'(?<=[\u4e00-\u9fff])(?:等于|为)\s*(?=[零一二三四五六七八九十\d]+$)', '=', text)


def _bare_result(text: str) -> bool:
    value = _conclusion(text)
    return bool(re.fullmatch(r'\w+=[零一二三四五六七八九十\d]+|[a-zA-Z0-9_+*/()≈≠=<>≤≥.^-]+', value))


def _echo(text: str, source: str) -> bool:
    excerpt = _QUOTE_PREFIX.sub('', text).strip(' "\'“”‘’《》「」.。!！')
    compact = re.sub(r'[\s，,。；;：:“”`]', '', excerpt)
    return bool(compact and compact in re.sub(r'[\s，,。；;：:“”`]', '', source))


def _substantive_answer(text: str, chapter_text: str, prompt: str) -> bool:
    """Reject non-explanations even when the tool calls them learner reasoning."""
    normalized = unicodedata.normalize("NFKC", text)
    if _selection(text) or re.fullmatch(r"[\W_a-h0-9一二三四五六七八九]*", _CHOICE_WORDS.sub("", normalized), re.IGNORECASE):
        return False
    if _echo(text, chapter_text) or _echo(text, prompt):
        return False
    # A bare identifier, scalar equality or formula is a result. For prose,
    # look for a predicate or related clauses rather than a character count.
    if re.fullmatch(r'[\x00-\x7f≠≤≥]+', normalized) and ' ' not in normalized.strip():
        return False
    return bool(re.search(
        r'\w[，,；;。]\s*\w|因为|所以|导致|因此|如果|只有|才能|从而|不变|改变|相加|相乘|(?:是|把|将|先|再|就|要求|等于|返回|输出|得到|意味着|会)\s*\w'
        r'|\b(?:because|thus|when|if|then|so|since|therefore|means|returns)\b|\w+\s+\w+\s+\w+', normalized, re.I))


def learner_facet_quote(
    answer: str | None, facet: dict[str, Any], *, chapter_text: str = "", prompt: str = "",
) -> str | None:
    """Only an explicitly attributed, substantive span of this answer is evidence."""
    if facet.get("attributed_to") != "learner" or facet.get("quote_only") or facet.get("keyword_only"):
        return None
    raw = facet.get("evidence_quote")
    if not all(isinstance(value, str) for value in (raw, answer, chapter_text, prompt)):
        return None
    quote = _text(raw)
    if not quote or quote not in answer or _bare_result(quote) or not _substantive_answer(quote, chapter_text, prompt):
        return None
    return quote


def _check_spans(check, answer, earlier_examples, chapter_text, facets):
    """Offsets into the already saved answer, not a second claim of mastery."""
    if not check or not any(f['facet'] == 'counterexample' and f['verdict'] == 'covered'
                            and _text(check.counterexample) in f['evidence_quote'] for f in facets):
        return None
    spans = []
    start = 0
    for value in check.model_dump().values():
        excerpt = _text(value)
        pos = answer.find(excerpt, start)
        if (pos < 0 or not re.search(r'\w', excerpt) or _selection(excerpt) or _SELF_REPORT.fullmatch(excerpt)
                or _echo(excerpt, earlier_examples) or _echo(excerpt, chapter_text)):
            return None
        start = pos + len(excerpt)
        spans.append([pos, start])
    return spans


def _normalize_grounding_text(text: str) -> str:
    norm = _text(text).casefold()
    norm = norm.replace("零", "0").replace("等于", "=").replace("≠", "!=").replace("＝", "=")
    return re.sub(r"[\s，,。.;；:：、（）()【】\[\]《》\"'“”‘’]", "", norm)


def _is_grounded_in_quote(label: str, verified_quote: str) -> bool:
    """Check whether a rubric/reference point is grounded in verified source text.

    Accepts exact substring matches as well as minor phrasing/notation equivalents
    (e.g. '分母为零' vs '分母不能为 0') without grounding unrelated fabricated claims.
    """
    if not label or not verified_quote:
        return False
    if len(re.sub(r"[\W_]", "", label)) < 2:
        return False
    if label in verified_quote:
        return True
    norm_label = _normalize_grounding_text(label)
    norm_quote = _normalize_grounding_text(verified_quote)
    if len(norm_label) >= 2 and norm_label in norm_quote:
        return True
    # Extract substantive 2-char CJK bigrams & ASCII/number tokens to tolerate minor wording differences.
    raw_parts = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", norm_label)
    tokens: list[str] = []
    for part in raw_parts:
        if re.fullmatch(r"[\u4e00-\u9fff]+", part):
            if len(part) <= 2:
                tokens.append(part)
            else:
                tokens.extend(part[i:i + 2] for i in range(len(part) - 1))
        elif len(part) >= 2 or part.isdigit():
            tokens.append(part)
    unique_tokens = list(dict.fromkeys(tok for tok in tokens if tok))
    if not unique_tokens:
        return False
    hits = sum(1 for tok in unique_tokens if tok in norm_quote)
    return hits >= 2 and (hits / len(unique_tokens)) >= 0.6


def _rubric_inputs(
    body: PracticeResultArguments, verified_quote: str, chapter_id: int | None,
) -> list[RubricPointInput]:
    """Validate every criterion separately; a real sibling never grounds a fabricated one."""
    source = f"chapter:{chapter_id}" if chapter_id is not None else None
    points = body.rubric_points
    if not points:
        status = {"wrong": "contradicted", "partial": "partial", "correct": "covered"}[body.verdict]
        answer = _text(body.reference_answer)
        grounded = _is_grounded_in_quote(answer, verified_quote)
        return [RubricPointInput(
            point_id="core", label=answer, raw_status=status, has_source_grounding=grounded,
            source_ref=source if grounded else None, quote_only=body.quote_only, keyword_only=body.keyword_only,
        )]
    inputs = []
    for point in points:
        label = _text(point.label)
        grounded = (
            point.has_source_grounding is not False and point.source_ref in (None, source)
            and _is_grounded_in_quote(label, verified_quote)
        )
        inputs.append(RubricPointInput(
            point_id=point.point_id, label=label, raw_status=point.status, has_source_grounding=grounded,
            source_ref=source if grounded else None, quote_only=point.quote_only or body.quote_only,
            keyword_only=point.keyword_only or body.keyword_only,
        ))
    return inputs


def _parse_utc_datetime(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_utc(value)
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return to_utc(datetime.fromisoformat(raw.replace("Z", "+00:00")))
    except ValueError:
        return None


def build_open_scope_key(
    *,
    goal_id: int | None = None,
    material_id: int | None = None,
    chapter_id: int | None = None,
    conversation_id: int | None = None,
) -> str:
    """Build a deterministic scope key isolating goals from goal-less textbook work."""
    if goal_id is not None:
        return f"goal:{int(goal_id)}"
    if material_id is not None:
        return f"material:{int(material_id)}"
    if chapter_id is not None:
        return f"chapter:{int(chapter_id)}"
    if conversation_id is not None:
        return f"conversation:{int(conversation_id)}"
    return "unscoped"


_EXERCISE = re.compile(
    r"练习|小测|复述|请(?:你)?(?:回答|解释|计算|证明|求出|说出)|试着|题[：:]|"
    r"\b(?:exercise|practice|quiz)\b|please\s+(?:answer|explain|calculate)|try\s+(?:this|to)",
    re.IGNORECASE,
)
_QUESTION = re.compile(r"^(?:请问|为什么|怎么|如何|什么是|能否|可以.*吗|what\b|why\b|how\b|can you\b|could you\b)", re.IGNORECASE)
_FOLLOW_UP = re.compile(
    r'(?:[，,；;。！!]|\.\s)\s*(?=(?:那|但|不过|还有|另外|接着|可)?(?:对吗|对吧|对不对|是吗|是这样吗|正确吗|没错吧|'
    r'为什么|为啥|怎么|如何|什么|能否|能不能|请问|请再|可以|哪|.{0,24}呢[?？])|'
    r'(?:right|correct|is that|am i|why|what|how|can you|could you)\b)', re.I)
_SELF_REPORT = re.compile(
    r'^(?:这[个道]?题)?(?:我)?(?:现在|已经|真的|还是|完全|终于|好像|都|还|没|不|看|听|学)*'
    r'(?:懂了?|会了|明白了?|理解了?|掌握了?|知道了?|清楚了?|没思路|想不起来)[了啦吧。！!.\s]*$'
    r'|^(?:这[个道]?题)?我(?:现在|还是|根本|还|完全|真的|也)*不会(?:做|解|答|算|写)?[了啦吧。！!.\s]*$'
    r'|^(?:i (?:get it|understand|don.t know)|got it)[.!\s]*$', re.I)


def _answer_span(message: str, quoted: str) -> tuple[str, bool] | None:
    """Verify the claimed substring against its *whole* speech act first."""
    if (not quoted or quoted not in message or _QUESTION.search(message)
            or re.match(r'^(?:请)?(?:翻译|转述|假如|如果我说|你刚才说|你举的例子|你说的答案|同学说|老师说|translate\b|you said\b)',
                        message, re.I)):
        return None
    follow = _FOLLOW_UP.search(message)
    claim = message[:follow.start()].rstrip() if follow else message
    if not follow and quoted != message and message.startswith(quoted) and re.match(
            r'^[，,；;。.!！\s]+[^。！？?]+[?？]', message[len(quoted):]):
        claim = quoted
    if (not claim or re.search(r'[?？]|(?:吗|呢|是否|是不是|对不对)[。！!]*$', claim)
            or _SELF_REPORT.fullmatch(claim) or re.match(r'^(?:是不是|是否|能不能|请你|请帮|能帮|请解释)', claim)):
        return None
    if follow and quoted == message:
        quoted = claim
    if quoted not in claim or not re.search(r'\w', quoted):
        return None
    # The model must not extract an affirmative answer out of a denial, a
    # quotation, or a larger token (e.g. B in Big-O).
    pos = claim.index(quoted)
    if pos and (re.search(r'(?:[不没非未无“「"\']|不是|并非|说过|[a-zA-Z0-9])\s*$', claim[:pos])
                or _QUOTE_PREFIX.match(claim)):
        return None
    if re.match(r'[a-zA-Z0-9]', claim[pos + len(quoted):]):
        return None
    return quoted, claim != message


def _pending_question(raw: str, question: str) -> bool:
    from app.services.classroom_lesson import reply_requests_answer

    prompt = _text(raw)
    if question not in prompt or not re.search(r'\w', question):
        return False
    before, _, after = prompt.rpartition(question)
    if re.match(r'^[？?。.!！\s*]*?(?:因为|答案|所以|结论|示范|参考答案|because\b|the answer\b)', after, re.I):
        return False
    if re.search(r'(?:示例|例句|比如|例如|举例|参考答案|for example)\s*[:：]?\s*[「“"]?$', before, re.I):
        return False
    if re.search(r'^(?:[“「"]|(?:示例|例如|例句|参考答案)\s*[:：])', question):
        return False
    if _EXERCISE.search(before.split('。')[-1] + question) and not (
            question.endswith(('?', '？')) and after and not reply_requests_answer(raw)):
        return True
    if not reply_requests_answer(raw):
        return False
    # A non-exercise check still needs an actual pending content question,
    # rather than a greeting or an invitation to continue.
    if re.search(r'心情|感觉如何|要不要|需要提示|听懂|明白了吗|继续吗|要继续|还好吗|准备好|are you ready|how are you', question, re.I):
        return False
    if not after.strip(' ?？*”」'):
        return bool(question == prompt or reply_requests_answer(question)
                    or after.startswith(('?', '？')) or before.endswith(('。', '：', '，', ':', ', ')))
    return bool(reply_requests_answer(question) and not re.search(r'[?？]', after.strip(' ?？*”」')))

_ASCII_SURFACE_RE = re.compile(r"^[a-z0-9][a-z0-9 _./+-]*$")
_ANAPHORA_ZH_RE = re.compile(
    r"(?:刚才那个|刚才讲的(?:那个)?|上一个|前面(?:那个|说的|讲的)|上面(?:那个|说的|讲的)|"
    r"这(?:一)?个|那(?:一)?个|它)"
)
_ANAPHORA_EN_RE = re.compile(
    r"\b(?:this\s+one|that\s+one|the\s+previous\s+one|the\s+last\s+one|"
    r"this\s+(?:concept|operation|topic|formula|idea|step)|"
    r"that\s+(?:concept|operation|topic|formula|idea|step)|it|this|that)\b",
    re.IGNORECASE,
)
_GENERIC_ANAPHORA_NOUN_PREFIXES: tuple[str, ...] = (
    "概念", "知识点", "运算", "公式", "问题", "例子", "示例", "方法",
    "步骤", "部分", "内容", "地方", "定理", "定义", "过程", "性质", "规则", "东西", "点",
)
_ANAPHORA_COMPARISON_RE = re.compile(
    r"(?:(?:和|与|跟).{1,16}(?:区别|不同|对比|相比|关系|差异)|"
    r"\b(?:vs\.?|versus|compare|difference\s+between)\b)",
    re.IGNORECASE,
)
_ANAPHORA_SPECIFIC_ZH_NOUN_RE = re.compile(
    r"(?:这(?:一)?个|那(?:一)?个|刚才那个)([\u4e00-\u9fff]{2,12})"
)
_ZH_TRAILING_ACTION_PREFIXES: tuple[str, ...] = (
    "怎么", "如何", "为什么", "为啥", "是什么", "再讲", "接着", "继续",
    "还有", "举个", "给我", "能不", "可以", "应该", "需要", "是不是",
    "对不对", "有没有", "还是", "或者", "但是", "不过", "其实", "就是",
)


def _has_unambiguous_anaphora(text: str) -> tuple[bool, bool]:
    """Return ``(has_anaphora, has_conflicting_cue)`` for D05 anaphora checks."""
    cleaned = _text(text)
    if not cleaned:
        return False, False
    has_zh = bool(_ANAPHORA_ZH_RE.search(cleaned))
    has_en = bool(_ANAPHORA_EN_RE.search(cleaned))
    if not (has_zh or has_en):
        return False, False
    if _ANAPHORA_COMPARISON_RE.search(cleaned):
        return True, True
    for m in _ANAPHORA_SPECIFIC_ZH_NOUN_RE.finditer(cleaned):
        follower = m.group(1)
        if any(follower.startswith(prefix) for prefix in _GENERIC_ANAPHORA_NOUN_PREFIXES):
            continue
        if any(follower.startswith(prefix) for prefix in _ZH_TRAILING_ACTION_PREFIXES):
            continue
        # Demonstrative immediately modifying a distinct specific noun phrase (e.g. "这个语义检索").
        return True, True
    return True, False


async def _collect_scoped_concept_ids(
    db: AsyncSession,
    user_id: int,
    *,
    goal_id: int | None = None,
    material_id: int | None = None,
    chapter_id: int | None = None,
) -> tuple[set[int] | None, bool]:
    """Return ``(allowed_concept_ids, scope_valid)``.

    ``None`` for ``allowed_concept_ids`` means no scope restriction (account-level
    confirmed concepts only, still strictly scoped to ``user_id``).
    An empty set means the scope is valid but contains zero linked concepts
    (NEVER fall back to another goal!).
    """
    uid = int(user_id)
    if goal_id is None and material_id is None and chapter_id is None:
        return None, True

    scoped_material_ids: set[int] = set()
    scoped_chapter_ids: set[int] = set()
    scoped_concept_ids: set[int] = set()

    if goal_id is not None:
        goal = await db.scalar(
            select(Goal)
            .options(
                load_only(
                    Goal.id,
                    Goal.title,
                    Goal.material_id,
                    Goal.folder_path,
                    Goal.plan_current_chapter_id,
                    raiseload=True,
                )
            )
            .where(Goal.id == int(goal_id), Goal.user_id == uid)
        )
        if goal is None:
            return set(), False
        goal_mids = set(await goal_material_ids(db, uid, goal))
        scoped_material_ids.update(goal_mids)
        if goal.plan_current_chapter_id is not None:
            owned_plan_ch = await db.scalar(
                select(Chapter.id)
                .join(Material, Material.id == Chapter.material_id)
                .where(Chapter.id == goal.plan_current_chapter_id, Material.user_id == uid)
            )
            if owned_plan_ch is not None:
                scoped_chapter_ids.add(int(owned_plan_ch))
        task_chapters = (
            await db.execute(
                select(Task.chapter_id, Chapter.material_id)
                .join(Chapter, Chapter.id == Task.chapter_id)
                .join(Material, Material.id == Chapter.material_id)
                .where(
                    Task.goal_id == goal.id,
                    Task.chapter_id.is_not(None),
                    Material.user_id == uid,
                )
            )
        ).all()
        for ch_id, mat_id in task_chapters:
            if ch_id is not None:
                scoped_chapter_ids.add(int(ch_id))
            if mat_id is not None:
                scoped_material_ids.add(int(mat_id))

        # Concepts already tied to this goal's verified evidence or coach practice events.
        l2_cids = (
            await db.scalars(
                select(LearnerEvidence.concept_id)
                .join(LearningEvent, LearningEvent.id == LearnerEvidence.source_event_id)
                .where(
                    LearnerEvidence.user_id == uid,
                    LearningEvent.user_id == uid,
                    LearningEvent.goal_id == goal.id,
                )
            )
        ).all()
        scoped_concept_ids.update(int(cid) for cid in l2_cids if cid is not None)

        goal_events = (
            await db.scalars(
                select(LearningEvent).where(
                    LearningEvent.user_id == uid,
                    LearningEvent.goal_id == goal.id,
                    LearningEvent.event_type == "practice.answered",
                    LearningEvent.source.in_(COACH_PRACTICE_SOURCES),
                )
            )
        ).all()
        for ev in goal_events:
            cid = (ev.event_data or {}).get("concept_id")
            if isinstance(cid, int):
                scoped_concept_ids.add(cid)

        # Narrow with optional chapter_id/material_id ONLY if compatible with this goal's materials
        # (or when the goal has no explicit material/folder constraint yet).
        has_goal_material_boundary = bool(goal_mids or goal.material_id is not None or goal.folder_path)
        if chapter_id is not None:
            ch_row = (
                await db.execute(
                    select(Chapter.id, Chapter.material_id)
                    .join(Material, Material.id == Chapter.material_id)
                    .where(Chapter.id == int(chapter_id), Material.user_id == uid)
                )
            ).first()
            if ch_row is not None and (not has_goal_material_boundary or ch_row[1] in goal_mids):
                scoped_chapter_ids.add(int(ch_row[0]))
                scoped_material_ids.add(int(ch_row[1]))
        elif material_id is not None:
            owned_mid = await db.scalar(
                select(Material.id).where(Material.id == int(material_id), Material.user_id == uid)
            )
            if owned_mid is not None and (not has_goal_material_boundary or int(owned_mid) in goal_mids):
                scoped_material_ids.add(int(owned_mid))
    else:
        if chapter_id is not None:
            ch_row = (
                await db.execute(
                    select(Chapter.id, Chapter.material_id)
                    .join(Material, Material.id == Chapter.material_id)
                    .where(Chapter.id == int(chapter_id), Material.user_id == uid)
                )
            ).first()
            if ch_row is None:
                return set(), False
            scoped_chapter_ids.add(int(ch_row[0]))
            if material_id is not None:
                if int(material_id) != int(ch_row[1]):
                    return set(), False
                scoped_material_ids.add(int(material_id))
        elif material_id is not None:
            owned_mid = await db.scalar(
                select(Material.id).where(Material.id == int(material_id), Material.user_id == uid)
            )
            if owned_mid is None:
                return set(), False
            scoped_material_ids.add(int(owned_mid))

    # Expand material IDs to all owned chapters belonging to those materials when
    # scoping by goal or material (when scoping by chapter_id alone, keep only that chapter!).
    if scoped_material_ids and not (goal_id is None and chapter_id is not None and material_id is None):
        mat_chapters = (
            await db.scalars(
                select(Chapter.id)
                .join(Material, Material.id == Chapter.material_id)
                .where(Material.user_id == uid, Chapter.material_id.in_(scoped_material_ids))
            )
        ).all()
        scoped_chapter_ids.update(int(cid) for cid in mat_chapters)

    if scoped_chapter_ids:
        ch_links = (
            await db.scalars(
                select(ConceptLink.concept_id).where(
                    ConceptLink.user_id == uid,
                    ConceptLink.target_type == "chapter",
                    ConceptLink.target_id.in_(scoped_chapter_ids),
                )
            )
        ).all()
        scoped_concept_ids.update(int(cid) for cid in ch_links)

    if scoped_material_ids:
        mat_links = (
            await db.scalars(
                select(ConceptLink.concept_id).where(
                    ConceptLink.user_id == uid,
                    ConceptLink.target_type == "material",
                    ConceptLink.target_id.in_(scoped_material_ids),
                )
            )
        ).all()
        scoped_concept_ids.update(int(cid) for cid in mat_links)

        ev_links = (
            await db.scalars(
                select(ConceptSourceEvidence.concept_id).where(
                    ConceptSourceEvidence.user_id == uid,
                    ConceptSourceEvidence.source_type == "material",
                    ConceptSourceEvidence.source_id.in_(scoped_material_ids),
                    ConceptSourceEvidence.review_status == "confirmed",
                )
            )
        ).all()
        scoped_concept_ids.update(int(cid) for cid in ev_links)

    return scoped_concept_ids, True


async def _concept_linked_outside_scope(db: AsyncSession, user_id: int, concept_id: int) -> bool:
    """Return True if concept is already bound to some chapter/material/goal outside current scope."""
    uid = int(user_id)
    cid = int(concept_id)
    has_link = await db.scalar(
        select(ConceptLink.id)
        .where(
            ConceptLink.user_id == uid,
            ConceptLink.concept_id == cid,
            ConceptLink.target_type.in_(("chapter", "material")),
        )
        .limit(1)
    )
    if has_link is not None:
        return True
    has_src = await db.scalar(
        select(ConceptSourceEvidence.id)
        .where(
            ConceptSourceEvidence.user_id == uid,
            ConceptSourceEvidence.concept_id == cid,
            ConceptSourceEvidence.source_type == "material",
            ConceptSourceEvidence.review_status == "confirmed",
        )
        .limit(1)
    )
    return has_src is not None


def _find_surface_spans(norm_text: str, surface: str) -> list[tuple[int, int]]:
    """Find non-overlapping match spans of a normalized surface form in normalized text."""
    if not surface or len(surface) < 2:
        return []
    if _ASCII_SURFACE_RE.match(surface):
        pattern = r"(?<![a-z0-9])" + re.escape(surface).replace(r"\ ", r"\s+") + r"(?![a-z0-9])"
        return [(m.start(), m.end()) for m in re.finditer(pattern, norm_text)]
    spans: list[tuple[int, int]] = []
    start = 0
    while True:
        idx = norm_text.find(surface, start)
        if idx == -1:
            break
        spans.append((idx, idx + len(surface)))
        start = idx + len(surface)
    return spans


async def resolve_concept_for_open_turn(
    db: AsyncSession,
    user_id: int,
    *,
    text: str | None,
    goal_id: int | None = None,
    material_id: int | None = None,
    chapter_id: int | None = None,
    explicit_concept_id: int | None = None,
    prior_turn_concept_id: int | None = None,
) -> ResolvedOpenConcept:
    """Resolve one canonical confirmed concept for an open turn strictly per D05.

    Exact precedence:
    1. Explicit bound canonical ``explicit_concept_id`` (owned, confirmed, in scope).
    2. Confirmed ``Concept`` / ``ConceptAlias`` via ``find_known_concept_identity``
       and scoped alias lookup (matching CN/EN aliases like "点积" <-> "dot product").
    3. Unique ``prior_turn_concept_id`` ONLY when ``text`` contains an anaphoric
       reference ("这个"/"刚才那个"/"that one"/"it") and no conflicting concept.
    4. Ambiguous or similar distinct concepts (e.g. "语义检索" vs "向量检索") stay
       local to the turn — NEVER auto-merged or borrowed across goals.
    """
    uid = int(user_id)
    scoped_ids, scope_valid = await _collect_scoped_concept_ids(
        db, uid, goal_id=goal_id, material_id=material_id, chapter_id=chapter_id,
    )
    if not scope_valid:
        return ResolvedOpenConcept(None, None, "unresolved")

    # (1) Explicit bound canonical concept ID.
    if explicit_concept_id is not None:
        concept = await db.scalar(
            select(Concept).where(
                Concept.id == int(explicit_concept_id),
                Concept.user_id == uid,
                Concept.review_status == "confirmed",
            )
        )
        if concept is None:
            return ResolvedOpenConcept(None, None, "unresolved")
        if scoped_ids is not None and int(concept.id) not in scoped_ids:
            if await _concept_linked_outside_scope(db, uid, int(concept.id)):
                return ResolvedOpenConcept(None, None, "unresolved")
            if goal_id is not None:
                goal = await db.scalar(
                    select(Goal)
                    .options(load_only(Goal.id, Goal.material_id, Goal.folder_path, raiseload=True))
                    .where(Goal.id == int(goal_id), Goal.user_id == uid)
                )
                if goal is not None and (goal.material_id is not None or goal.folder_path):
                    return ResolvedOpenConcept(None, None, "unresolved")
        return ResolvedOpenConcept(
            concept_id=int(concept.id),
            concept_name=concept.name,
            resolution_source="explicit_id",
            matched_label=concept.name,
        )

    raw_text = _text(text)
    normalized_whole = normalize_concept_name(raw_text)

    # (2a) Exact identity fast path reusing entity_resolution_service.find_known_concept_identity.
    if len(normalized_whole) >= 2:
        known, derivation = await find_known_concept_identity(
            db,
            user_id=uid,
            source_revision_id=0,
            normalized=normalized_whole,
            relation_type="mention",
        )
        if known is not None and derivation in ("canonical_exact", "alias_exact"):
            if scoped_ids is None or int(known.id) in scoped_ids:
                return ResolvedOpenConcept(
                    concept_id=int(known.id),
                    concept_name=known.name,
                    resolution_source=derivation,  # type: ignore[arg-type]
                    matched_label=raw_text,
                )
            # Known concept exists for this user, but belongs to another scope/goal -> DO NOT borrow!
            return ResolvedOpenConcept(None, None, "unresolved")

    # (2b) Scoped confirmed Concept / ConceptAlias phrase lookup inside utterance text.
    if raw_text and (scoped_ids is None or len(scoped_ids) > 0):
        norm_utterance = re.sub(r"\s+", " ", raw_text).strip().lower()
        concept_query = select(Concept).where(
            Concept.user_id == uid,
            Concept.review_status == "confirmed",
        )
        if scoped_ids is not None:
            concept_query = concept_query.where(Concept.id.in_(scoped_ids))
        confirmed_concepts = list((await db.scalars(concept_query.order_by(Concept.id.asc()))).all())

        if confirmed_concepts:
            concept_by_id = {int(c.id): c for c in confirmed_concepts}
            alias_rows = list(
                (
                    await db.scalars(
                        select(ConceptAlias).where(
                            ConceptAlias.user_id == uid,
                            ConceptAlias.concept_id.in_(list(concept_by_id)),
                        )
                    )
                ).all()
            )
            # Collect (span_start, span_end, concept_id, source, label)
            hits: list[tuple[int, int, int, Literal["canonical_exact", "alias_exact"], str]] = []
            for concept in confirmed_concepts:
                c_norm = normalize_concept_name(concept.name_normalized or concept.name)
                for s, e in _find_surface_spans(norm_utterance, c_norm):
                    hits.append((s, e, int(concept.id), "canonical_exact", concept.name))
            for alias in alias_rows:
                a_norm = normalize_concept_name(alias.alias_normalized or alias.alias)
                for s, e in _find_surface_spans(norm_utterance, a_norm):
                    hits.append((s, e, int(alias.concept_id), "alias_exact", alias.alias))

            if hits:
                # Filter out spans strictly subsumed by a longer match (e.g. "点积" inside "点积空间").
                maximal_hits = [
                    h
                    for h in hits
                    if not any(
                        other[0] <= h[0]
                        and other[1] >= h[1]
                        and (other[1] - other[0]) > (h[1] - h[0])
                        for other in hits
                    )
                ]
                distinct_ids = sorted({h[2] for h in maximal_hits})
                if len(distinct_ids) == 1:
                    chosen_id = distinct_ids[0]
                    # Prefer canonical_exact over alias_exact if both matched the same concept.
                    best_hit = next(
                        (h for h in maximal_hits if h[2] == chosen_id and h[3] == "canonical_exact"),
                        maximal_hits[0],
                    )
                    chosen = concept_by_id[chosen_id]
                    return ResolvedOpenConcept(
                        concept_id=chosen_id,
                        concept_name=chosen.name,
                        resolution_source=best_hit[3],
                        matched_label=best_hit[4],
                    )
                if len(distinct_ids) > 1:
                    return ResolvedOpenConcept(
                        concept_id=None,
                        concept_name=None,
                        resolution_source="ambiguous_local_only",
                        ambiguous=True,
                        candidate_concept_ids=tuple(distinct_ids),
                    )

    # (3) Anaphora resolution via unique prior_turn_concept_id (ONLY with anaphora & no conflict).
    if prior_turn_concept_id is not None and raw_text:
        has_anaphora, has_conflict = _has_unambiguous_anaphora(raw_text)
        if has_anaphora and has_conflict:
            return ResolvedOpenConcept(
                concept_id=None,
                concept_name=None,
                resolution_source="ambiguous_local_only",
                ambiguous=True,
            )
        if has_anaphora:
            prior = await db.scalar(
                select(Concept).where(
                    Concept.id == int(prior_turn_concept_id),
                    Concept.user_id == uid,
                    Concept.review_status == "confirmed",
                )
            )
            if prior is not None and (scoped_ids is None or int(prior.id) in scoped_ids):
                return ResolvedOpenConcept(
                    concept_id=int(prior.id),
                    concept_name=prior.name,
                    resolution_source="anaphora_prior_turn",
                    matched_label=prior.name,
                )

    # (4) Unresolved / distinct unmapped concept stays local to turn; never auto-merge.
    return ResolvedOpenConcept(None, None, "unresolved")


async def revisited_exercise(db, uid, conversation_id, chapter_id, message, *, before=None, now=None):
    """Only an explicit continuation of a single recent, grounded attempt can reference an older question."""
    if not conversation_id or not chapter_id or not re.match(
            r'^(?:我(?:还是觉得|仍然认为|改一下|更正一下|重新回答|刚才说错了)|更正一下|重新回答)', message):
        return None
    if re.search(r'换个话题|改学|先讲|换成|另一个问题|另外一题|[?？]', message):
        return None
    moment = to_db_utc(now) if now else utc_now_db()
    recent = select(ChatMessage.id).where(ChatMessage.conversation_id == conversation_id,
        ChatMessage.role == 'user', ChatMessage.status == 'completed')
    if before is not None:
        recent = recent.where(ChatMessage.id < before)
    recent = recent.order_by(ChatMessage.id.desc()).limit(2)
    events = list(await db.scalars(select(LearningEvent).where(
        LearningEvent.user_id == uid, LearningEvent.source == 'coach_chat',
        LearningEvent.event_type == 'practice.answered', LearningEvent.chapter_id == chapter_id,
        LearningEvent.timestamp.between(moment - timedelta(minutes=30), moment),
        LearningEvent.event_data['conversation_id'].as_integer() == conversation_id,
        LearningEvent.event_data['user_message_id'].as_integer().in_(recent),
    ).order_by(LearningEvent.id.desc()).limit(3)))
    if not events:
        return None
    from app.services.adaptive_teaching_service import validated_practice_events

    if events[0] not in await validated_practice_events(db, uid, events):
        return None
    data = events[0].event_data
    if (data.get('revoked') or not data.get('durable_diagnostic_allowed') or not data.get('concept_id')
            or not data.get('question') or any(e.event_data.get('concept_id') != data['concept_id'] for e in events)):
        return None
    question = await db.scalar(select(ChatMessage).where(ChatMessage.conversation_id == conversation_id,
        ChatMessage.id == data.get('question_message_id'), ChatMessage.role == 'assistant', ChatMessage.status == 'completed'))
    if not question:
        return None
    if data['question'] not in _text(question.content):
        from app.services.chat_question_sets import free_practice_prompts
        if not any(data['question'] in _text(p) for p in await free_practice_prompts(db, uid, conversation_id, question.id)):
            return None
    return data, question


async def chapter_practice_scope(db: AsyncSession, uid: int, chapter_id: int, *,
                                 conversation_id=None, message='') -> str:
    """Expose the chapter's confirmed labels for tool attribution, never infer mastery from a link."""
    from app.utils.prompt_safety import wrap_untrusted_context

    rows = (await db.execute(select(Concept.id, Concept.name).join(ConceptLink, ConceptLink.concept_id == Concept.id)
        .join(Chapter, Chapter.id == ConceptLink.target_id).join(Material, Material.id == Chapter.material_id)
        .where(Material.user_id == uid, Concept.user_id == uid, Concept.review_status == 'confirmed',
               ConceptLink.user_id == uid, ConceptLink.target_type == 'chapter', Chapter.id == chapter_id)
        .distinct().order_by(Concept.id).limit(9))).all()
    if not rows or len(rows) > 8:
        return ''
    labels = '\n'.join(f'{cid}: {name[:100]}' for cid, name in rows)
    revisited = await revisited_exercise(db, uid, conversation_id, chapter_id, message)
    if revisited and revisited[0]['concept_id'] in {cid for cid, _ in rows}:
        prior, _ = revisited
        labels += f"\n上轮练习：{prior['question']}\n此前误解标识：{prior.get('misconception_key') or '无'}"
        guidance = ('学员正重新作答或纠正之前的解释。若仍是同一题，必须调用 record_practice_result，'
                    'question 使用下列上轮练习原文，依据当前回答重新判断；同一误解沿用原标识。'
                    '已讲解过的内容不可记作独立无提示。不同话题不得沿用。')
    else:
        guidance = ''
    return (f'\n登记本章练习时，chapter_id={chapter_id}。仅当本题确实考查下列已确认概念且唯一匹配时，'
            '用对应编号填写 concept_id；不要根据编号猜测。编号仅供工具使用，勿在正文复述。\n'
            + guidance
            + wrap_untrusted_context('本章概念编号与名称', labels, source=f'chapter:{chapter_id}:concepts'))


async def _chapter(db: AsyncSession, user_id: int, chapter_id: int | None) -> Chapter | None:
    if chapter_id is None:
        return None
    chapter = await db.scalar(select(Chapter).join(Material).where(
        Chapter.id == chapter_id, Material.user_id == user_id))
    if chapter is None:
        raise HTTPException(404, "章节不存在")
    return chapter


async def _owned_material(db: AsyncSession, user_id: int, material_id: int | None) -> Material | None:
    if material_id is None:
        return None
    material = await db.scalar(
        select(Material).where(Material.id == int(material_id), Material.user_id == int(user_id))
    )
    if material is None:
        raise HTTPException(404, "资料不存在")
    return material


async def _owned_goal(db: AsyncSession, user_id: int, goal_id: int | None) -> Goal | None:
    if goal_id is None:
        return None
    goal = await db.scalar(
        select(Goal).where(Goal.id == int(goal_id), Goal.user_id == int(user_id))
    )
    if goal is None:
        raise HTTPException(404, "目标不存在")
    return goal


async def _mastery(db: AsyncSession, user_id: int, chapter_id: int | None) -> dict:
    if chapter_id is None:
        return {"estimate": None, "reason": "no_chapter"}
    from app.services.chapter_mastery_service import get_chapter_mastery
    return await get_chapter_mastery(db, user_id, chapter_id)


def _compact(projection: dict | None) -> dict | None:
    from app.services.chapter_mastery_service import compact_progress
    return compact_progress(projection)


def _feedback(event: LearningEvent) -> dict[str, Any]:
    data = event.event_data or {}
    return {
        "recorded": not bool(data.get("revoked")), "event_id": event.id,
        "evidence_id": data.get("evidence_id"), "turn_id": data.get("turn_id"),
        "concept_id": data.get("concept_id"),
        "concept_name": data.get("concept_name"), "verdict": data.get("verdict"),
        "revoked": bool(data.get("revoked")), "chapter_id": event.chapter_id,
        "material_id": event.material_id,
        "goal_id": event.goal_id,
        "mastery_before": data.get("mastery_before"), "mastery_after": data.get("mastery_after"),
        "mastery_reason": data.get("mastery_reason", "evidence_insufficient"),
        "mastery_model_version": data.get("mastery_model_version"),
        "progress_before": data.get("progress_before"), "progress_after": data.get("progress_after"),
        "assessment_source": "coach_ai",
        "answer_kind": data.get('answer_kind', 'unknown'),
        "has_follow_up": bool(data.get('has_follow_up')),
        "conclusion_status": data.get('conclusion_status', 'unverified'),
        "is_independent": False,
        "hint_exposure": data.get("hint_exposure", "unknown"),
        "verification": data.get("verification", "unverified"),
        # G2 D05-D07 open L1/L1.5 fields
        "evidence_tier": data.get("evidence_tier", COACH_L1_EVIDENCE_TIER),
        "attempt_id": data.get("attempt_id"),
        "turn_seq": data.get("turn_seq"),
        "observed_at": data.get("observed_at"),
        "evaluated_at": data.get("evaluated_at"),
        "criterion_version": data.get("criterion_version"),
        "mode": data.get("mode"),
        "outcome": data.get("outcome"),
        "durable_diagnostic_allowed": bool(data.get("durable_diagnostic_allowed") and not data.get("revoked")),
        "misconception_key": data.get("misconception_key"),
        "dimension": data.get("dimension"),
        "covered_points": list(data.get("covered_points") or ()),
        "omitted_points": list(data.get("omitted_points") or ()),
        "contradicted_points": list(data.get("contradicted_points") or ()),
        "rubric_points": list(data.get("rubric_points") or ()),
        "facets": list(data.get("facets") or ()),
        "ignored_model_facets": int(data.get("ignored_model_facets") or 0),
        "scope_key": data.get("scope_key"),
        "does_not_alter_l2_or_fsrs": True,
    }


async def _find_existing_by_attempt_id(
    db: AsyncSession,
    user_id: int,
    attempt_id: str,
    dedupe_key: str,
) -> LearningEvent | None:
    existing = await db.scalar(
        select(LearningEvent)
        .where(
            LearningEvent.user_id == int(user_id),
            LearningEvent.event_type == "practice.answered",
            LearningEvent.source.in_(COACH_PRACTICE_SOURCES),
            LearningEvent.dedupe_key == dedupe_key,
        )
        .order_by(LearningEvent.id.asc())
        .limit(1)
    )
    if existing is not None:
        return existing
    return await db.scalar(
        select(LearningEvent)
        .where(
            LearningEvent.user_id == int(user_id),
            LearningEvent.event_type == "practice.answered",
            LearningEvent.source.in_(COACH_PRACTICE_SOURCES),
            LearningEvent.event_data["attempt_id"].as_string() == str(attempt_id),
        )
        .order_by(LearningEvent.id.asc())
        .limit(1)
    )


async def record_coach_practice_result(
    db: AsyncSession, user_id: int, conversation_id: int | None,
    turn_id: str, args: dict[str, Any],
) -> dict[str, Any]:
    """Caller owns transaction. Persist only an actual answer to a prior exercise.

    Persists reversible L1/L1.5 teaching evidence on ``LearningEvent``
    (``practice.answered``) without touching ``LearnerEvidence`` direct rows,
    ``UserConceptState``, ``OutputEvaluation``, ``OutcomeRetest``, or FSRS schedules.
    """
    body = PracticeResultArguments.model_validate(args)
    effective_conv_id = conversation_id if conversation_id is not None else body.conversation_id
    if conversation_id is not None and body.conversation_id is not None and int(conversation_id) != int(body.conversation_id):
        raise HTTPException(404, "对话不存在")
    if db.get_bind().dialect.name == "sqlite":
        # SQLite ignores FOR UPDATE; acquire its write lock before reading the
        # answer spans so concurrent rephrasings cannot create two observations.
        await db.execute(update(ChatTurn).where(
            ChatTurn.id == turn_id, ChatTurn.user_id == user_id,
            ChatTurn.conversation_id == effective_conv_id).values(updated_at=ChatTurn.updated_at))
    turn = await db.scalar(select(ChatTurn).where(
        ChatTurn.id == turn_id, ChatTurn.user_id == user_id,
        ChatTurn.conversation_id == effective_conv_id).with_for_update())
    conv = await db.scalar(select(ChatConversation).where(
        ChatConversation.id == effective_conv_id, ChatConversation.user_id == user_id))
    if turn is None or conv is None:
        raise HTTPException(404, "对话不存在")
    current = await db.scalar(select(ChatMessage).where(
        ChatMessage.conversation_id == effective_conv_id,
        ChatMessage.turn_id == turn_id, ChatMessage.role == "user"))
    if current is None:
        raise HTTPException(409, "本轮回答尚未保存")
    previous = await db.scalar(select(ChatMessage).where(
        ChatMessage.conversation_id == effective_conv_id,
        ChatMessage.id < current.id, ChatMessage.role.in_(['user', 'assistant'])
    ).order_by(ChatMessage.id.desc()).limit(1))
    answer, question = _text(body.user_answer), _text(body.question)
    message = _text(current.content)
    span = _answer_span(message, answer)
    if (not question or not span or previous is None or previous.role != 'assistant'
            or previous.status != 'completed'):
        return {"recorded": False, "reason": "not_a_verified_practice_answer"}
    answer, has_follow_up = span
    prompt = _text(previous.content)
    if not _pending_question(previous.content, question):
        from app.services.chat_question_sets import free_practice_prompts
        prompts = await free_practice_prompts(db, user_id, effective_conv_id, previous.id)
        matching = [p for p in prompts if question in _text(p)]
        if len(matching) == 1 and re.search(r'\w', question):
            prompt = _text(matching[0])
        else:
            revisited = await revisited_exercise(db, user_id, effective_conv_id, conv.chapter_id, message,
                                                   before=current.id)
            if not revisited:
                return {"recorded": False, "reason": "not_a_verified_practice_answer"}
            prior, previous = revisited
            if (question != prior['question'] or body.concept_id != prior['concept_id']
                    or body.goal_id != prior.get('goal_id') or body.task_id != prior.get('task_id')
                    or body.chapter_id not in (None, conv.chapter_id) or body.source_chapter_id not in (None, conv.chapter_id)
                    or body.source_material_id not in (None, prior.get('material_id'))):
                return {"recorded": False, "reason": "not_a_verified_practice_answer"}
            prompt = question
            if body.hint_exposure == 'none':
                body.hint_exposure = 'unknown'

    if re.search(r'(?:提示|线索|hint|clue)\s*[:：]', prompt, re.I) and body.hint_exposure == 'none':
        body.hint_exposure = 'light'
    elif previous.turn_id and body.hint_exposure == 'none':
        from app.services.learning_intent import parse_turn_constraints

        original = await db.scalar(select(ChatMessage.content).where(
            ChatMessage.conversation_id == effective_conv_id, ChatMessage.turn_id == previous.turn_id,
            ChatMessage.role == 'user', ChatMessage.status == 'completed'))
        if original and parse_turn_constraints(original).hint_only:
            # A request is not proof of what the coach supplied. It does
            # invalidate a model's unsupported claim of zero assistance.
            body.hint_exposure = 'unknown'

    # Validate explicit ownership references (strict owner scoping).
    requested_chapter_id = body.chapter_id if body.chapter_id is not None else body.source_chapter_id
    if requested_chapter_id is not None:
        chapter = await _chapter(db, user_id, requested_chapter_id)
    elif conv.chapter_id is not None and "chapter_id" not in args:
        chapter = await db.scalar(
            select(Chapter).join(Material).where(
                Chapter.id == conv.chapter_id, Material.user_id == user_id
            )
        )
    else:
        chapter = None

    explicit_material = await _owned_material(db, user_id, body.source_material_id)
    effective_material_id = (
        int(explicit_material.id)
        if explicit_material is not None
        else (int(chapter.material_id) if chapter is not None else (int(conv.material_id) if conv.material_id is not None else None))
    )
    goal = await _owned_goal(db, user_id, body.goal_id)
    effective_goal_id = int(goal.id) if goal is not None else None
    if body.task_id is not None:
        task_goal = await db.scalar(select(Goal.id).join(Task, Task.goal_id == Goal.id).where(
            Task.id == body.task_id, Goal.user_id == user_id))
        if not task_goal or task_goal != effective_goal_id:
            raise HTTPException(404, '学习任务不存在')

    digest = hashlib.sha256(question.encode()).hexdigest()[:32]
    explicit_attempt_id = (body.attempt_id or "").strip() or None
    attempt_id = explicit_attempt_id or f"coach_practice:{turn_id}:{digest}"
    dedupe_key = (
        f"coach_practice:attempt:{hashlib.sha256(explicit_attempt_id.encode()).hexdigest()[:32]}"
        if explicit_attempt_id is not None
        else f"coach_practice:{turn_id}:{digest}"
    )

    # Strict idempotent deduplication on attempt_id first (across retries/replays).
    existing_by_attempt = await _find_existing_by_attempt_id(db, user_id, attempt_id, dedupe_key)
    if existing_by_attempt is not None:
        if body.revoked and not bool((existing_by_attempt.event_data or {}).get("revoked")):
            return await revoke_coach_practice_evidence(db, user_id, event_id=existing_by_attempt.id)
        return _feedback(existing_by_attempt)

    # A source answer may not become independent observations by changing tool
    # call IDs, shortening the question, retrying, or regenerating the turn.
    existing = (await db.scalars(select(LearningEvent).where(
        LearningEvent.user_id == user_id, LearningEvent.source.in_(COACH_PRACTICE_SOURCES),
        LearningEvent.event_type == "practice.answered",
        LearningEvent.session_id == turn_id))).all()
    start = message.index(answer)
    end = start + len(answer)
    for event in existing:
        data = event.event_data or {}
        a, b = data.get("answer_start", 0), data.get("answer_end", len(message))
        if (start < b and end > a) or data.get("question") == question:
            if body.revoked and not bool(data.get("revoked")):
                return await revoke_coach_practice_evidence(db, user_id, event_id=event.id)
            return _feedback(event)

    # D05 concept resolution: explicit ID -> confirmed Concept / ConceptAlias -> anaphora -> local.
    if body.concept_id is not None:
        concept_text = body.concept
    elif body.concept is not None and _text(body.concept):
        concept_text = _text(body.concept)
    else:
        concept_text = question

    resolved_concept = await resolve_concept_for_open_turn(
        db,
        user_id,
        text=concept_text,
        goal_id=effective_goal_id,
        material_id=effective_material_id if chapter is None else None,
        chapter_id=int(chapter.id) if chapter is not None else None,
        explicit_concept_id=body.concept_id,
        prior_turn_concept_id=body.prior_turn_concept_id,
    )
    concept: Concept | None = None
    if resolved_concept.concept_id is not None:
        concept = await db.get(Concept, resolved_concept.concept_id)
    mapped = concept is not None
    if concept is not None and chapter is not None:
        mapped = await db.scalar(select(ConceptLink.id).where(
            ConceptLink.user_id == user_id, ConceptLink.concept_id == concept.id,
            ConceptLink.target_type == "chapter", ConceptLink.target_id == chapter.id)) is not None
        if not mapped and effective_material_id is not None:
            mapped = await db.scalar(select(ConceptLink.id).where(
                ConceptLink.user_id == user_id, ConceptLink.concept_id == concept.id,
                ConceptLink.target_type == "material", ConceptLink.target_id == effective_material_id)) is not None

    quote = _text(body.reference_quote)
    chapter_text = _text(chapter.content) if chapter is not None else ""
    ref_answer = _text(body.reference_answer)
    source_matches = (
        chapter is not None and bool(quote) and quote in chapter_text
        and body.source_chapter_id in (None, chapter.id)
        and conv.chapter_id in (None, chapter.id)
        and conv.material_id in (None, chapter.material_id)
        and effective_material_id == chapter.material_id
    )
    quote_verified = source_matches and len(re.sub(r"[\W_]", "", quote)) >= 4
    point_inputs = _rubric_inputs(body, quote if quote_verified else "", chapter.id if chapter else None)
    has_verifiable_reference = any(pt.has_source_grounding for pt in point_inputs)

    # D06 mode routing strictly by task intent (never by file extension).
    mode_decision = classify_open_learning_mode(
        question,
        task_intent=body.mode or body.task_intent,
        has_verifiable_reference=has_verifiable_reference,
        source_kind=body.source_kind,
        file_extension=body.file_extension,
    )

    selection = _selection(answer)
    criterion = ref_answer if ref_answer and ref_answer in quote else ''
    if not criterion and len(point_inputs) == 1 and point_inputs[0].has_source_grounding:
        criterion = point_inputs[0].label
    matches = bool(criterion and source_matches and (quote_verified or (quote == criterion and _bare_result(quote)))
                   and _conclusion(answer) == _conclusion(criterion))
    echo = bool(body.quote_only or (not selection and _echo(answer, prompt)))
    if echo and not selection and body.hint_exposure == 'none':
        # Repeating language in the question is not proof of answer display.
        body.hint_exposure = 'unknown'
    # A wrong numeric assertion can contradict a criterion, but a bare correct
    # result never confirms the reasoning, even under a different paraphrase.
    substantive = (not matches and not selection and not echo and not body.keyword_only
                   and (body.verdict == 'wrong' or not _bare_result(answer))
                   and _substantive_answer(answer, chapter_text, prompt))
    l1_eval = evaluate_l1_rubric_points(
        point_inputs,
        mode=mode_decision.mode,
        has_verifiable_reference=has_verifiable_reference,
        reasonable_disagreement=bool(body.reasonable_disagreement),
        substantive_answer=substantive,
    )

    # When no explicit rubric_points were passed, require high confidence + grounding
    # to emit a durable L1 outcome (preserves conservative F8 low-confidence guard).
    durable_diagnostic_allowed = bool(l1_eval.durable_diagnostic_allowed and mapped and not body.revoked)
    effective_outcome = l1_eval.overall_outcome
    if not body.rubric_points and body.confidence != "high":
        durable_diagnostic_allowed = False
        effective_outcome = "unknown"
    if not mapped:
        effective_outcome = "unknown"

    now_utc = to_utc(utc_now_db())
    obs_dt = _parse_utc_datetime(body.observed_at) or now_utc
    eval_dt = _parse_utc_datetime(body.evaluated_at) or now_utc
    turn_seq = int(body.turn_seq) if body.turn_seq is not None else int(current.id)

    # The answer was already matched to this turn. Never borrow another answer
    # from the same message, or count the assistant's example as an explanation.
    learner_facets_payload = []
    for facet in body.facets or ():
        evidence = learner_facet_quote(answer, facet.model_dump(), chapter_text=chapter_text, prompt=prompt)
        if not durable_diagnostic_allowed or evidence is None:
            continue
        learner_facets_payload.append({
            "facet": facet.facet,
            "verdict": facet.verdict,
            "attributed_to": "learner",
            "evidence_quote": evidence,
            "event_id": attempt_id,
            "attempt_id": attempt_id,
            "turn_seq": turn_seq,
            "observed_at": to_utc_iso(obs_dt),
            "hint_exposure": (body.hint_exposure if body.hint_exposure != 'none' else facet.hint_exposure or 'none'),
            "criterion_version": body.criterion_version,
            "quote_only": False,
        })

    check_spans = None
    if (body.self_check and learner_facets_payload and all(f['hint_exposure'] == 'none' for f in learner_facets_payload)
            and body.hint_exposure == 'none' and body.verdict == 'correct'):
        examples = await db.scalars(select(ChatMessage.content).where(
            ChatMessage.conversation_id == effective_conv_id, ChatMessage.role == 'assistant',
            ChatMessage.id < current.id).order_by(ChatMessage.id.desc()).limit(8))
        check_spans = _check_spans(body.self_check, answer, '\n'.join(examples), chapter_text, learner_facets_payload)

    scope_key = build_open_scope_key(
        goal_id=effective_goal_id,
        material_id=effective_material_id,
        chapter_id=int(chapter.id) if chapter is not None else None,
        conversation_id=effective_conv_id,
    )
    dimension_norm = (body.dimension or "").strip()[:80] or "default"

    if mode_decision.mode == "exploratory_open":
        reason = "exploratory_open_only"
    elif not mapped:
        reason = "unmatched_concept"
    elif not has_verifiable_reference:
        reason = "unverified_reference"
    elif not substantive:
        reason = "insufficient_learner_evidence"
    elif not body.rubric_points and body.confidence != "high":
        reason = "low_confidence"
    else:
        reason = "ai_feedback_only"

    payload = {
        "conversation_id": effective_conv_id,
        "turn_id": turn_id,
        "user_message_id": current.id,
        "question_message_id": previous.id,
        "question": question,
        "user_answer": answer,
        "answer_kind": ('selection' if selection else 'echo' if echo else 'explanation' if substantive else 'conclusion'),
        "conclusion_status": 'matches_reference' if matches and not echo else 'unverified',
        "has_follow_up": has_follow_up,
        "is_independent": False,
        "quote_only": echo,
        "answer_revealed_before_attempt": body.hint_exposure == 'solution_revealed',
        "verdict": body.verdict,
        "answer_start": start,
        "answer_end": end,
        "concept_id": int(concept.id) if durable_diagnostic_allowed else None,
        "concept_name": concept.name if concept is not None else None,
        "concept_resolution_source": resolved_concept.resolution_source,
        "assessment_source": "coach_ai",
        "assessment_version": "coach-practice-v3",
        "evidence_tier": COACH_L1_EVIDENCE_TIER,
        "hint_exposure": body.hint_exposure,
        "verification": "unverified",
        "reference_answer": ref_answer,
        "reference_quote": quote,
        "confidence": body.confidence,
        "revoked": bool(body.revoked),
        "mastery_reason": ("revoked" if body.revoked else reason),
        # G2 D06-D07 open learning L1/L1.5 structured payload (reversible, never L2/FSRS).
        "attempt_id": attempt_id,
        "turn_seq": turn_seq,
        "observed_at": to_utc_iso(obs_dt),
        "evaluated_at": to_utc_iso(eval_dt),
        "criterion_version": body.criterion_version,
        "mode": mode_decision.mode,
        "mode_reason": mode_decision.reason,
        "outcome": effective_outcome,
        "durable_diagnostic_allowed": durable_diagnostic_allowed,
        "misconception_key": (_text(body.misconception_key) or None) if durable_diagnostic_allowed else None,
        "dimension": dimension_norm,
        "covered_points": list(l1_eval.covered_point_ids),
        "omitted_points": list(l1_eval.omitted_point_ids),
        "contradicted_points": list(l1_eval.contradicted_point_ids),
        "rubric_points": [
            {
                "point_id": pt.point_id,
                "label": pt.label,
                "status": pt.status,
                "source_ref": pt.source_ref,
                "downgraded_reason": pt.downgraded_reason,
                "counts_as_error": pt.counts_as_error,
                "counts_as_understood": pt.counts_as_understood,
            }
            for pt in l1_eval.points
        ],
        "facets": learner_facets_payload,
        **({'self_check_spans': check_spans} if check_spans else {}),
        "ignored_model_facets": sum(f.attributed_to == "model" for f in body.facets or ()),
        "scope_key": scope_key,
        "goal_id": effective_goal_id,
        "material_id": effective_material_id,
        "chapter_id": int(chapter.id) if chapter is not None else None,
        "does_not_alter_l2_or_fsrs": True,
    }
    # Question/attempt digest remains stable across model call retries; turn row locking
    # serializes distinct calls, while the database unique key covers insert races.
    created = await record_learning_event(
        db,
        user_id,
        "practice.answered",
        source="coach_chat",
        payload=payload,
        goal_id=effective_goal_id,
        task_id=body.task_id,
        material_id=effective_material_id,
        chapter_id=int(chapter.id) if chapter is not None else None,
        session_id=turn_id,
        dedupe_key=dedupe_key,
        occurred_at=obs_dt,
    )
    event = await db.get(LearningEvent, created["id"])
    return _feedback(event)


async def execute_coach_practice_tool(
    user_id: int, conversation_id: int | None, turn_id: str, args: dict,
    *, sessionmaker=None,
) -> dict[str, Any]:
    """Tool executor uses its own transaction, like the existing remember tool."""
    from app.database import async_session_maker
    factory = sessionmaker or async_session_maker
    async with factory() as db:
        # Model calls cannot backdate an answer, change replay identity, or
        # revoke another practice through an ID. Undo has its own owner API.
        args = {k: v for k, v in args.items() if k not in (
            'observed_at', 'evaluated_at', 'turn_seq', 'revoked', 'attempt_id')}
        result = await record_coach_practice_result(db, user_id, conversation_id, turn_id, args)
        await db.commit()
        return result


async def list_coach_practice_feedback(
    db: AsyncSession, user_id: int, conversation_id: int, turn_id: str | None = None,
) -> list[dict[str, Any]]:
    if await db.scalar(select(ChatConversation.id).where(
        ChatConversation.id == conversation_id, ChatConversation.user_id == user_id)) is None:
        raise HTTPException(404, "对话不存在")
    # JSON ownership query avoids exposing unrelated conversations or loading all
    # of an account's practice history for every rendered turn.
    query = select(LearningEvent).where(
        LearningEvent.user_id == user_id, LearningEvent.source.in_(COACH_PRACTICE_SOURCES),
        LearningEvent.event_type == "practice.answered",
        LearningEvent.event_data["conversation_id"].as_integer() == conversation_id)
    if turn_id is not None:
        query = query.where(LearningEvent.session_id == turn_id)
    return [_feedback(event) for event in (await db.scalars(query.order_by(LearningEvent.id))).all()]


async def revoke_coach_practice_evidence(
    db: AsyncSession,
    user_id: int,
    *,
    attempt_id: str | None = None,
    event_id: int | None = None,
) -> dict[str, Any]:
    """Mark L1/L1.5 coach practice evidence as ``revoked=True`` without erasing answer history."""
    query = select(LearningEvent).where(
        LearningEvent.user_id == int(user_id),
        LearningEvent.source.in_(COACH_PRACTICE_SOURCES),
        LearningEvent.event_type == "practice.answered",
    )
    if event_id is not None:
        query = query.where(LearningEvent.id == int(event_id))
    elif attempt_id is not None and str(attempt_id).strip():
        query = query.where(
            LearningEvent.event_data["attempt_id"].as_string() == str(attempt_id).strip()
        )
    else:
        raise HTTPException(404, "练习记录不存在")

    event = await db.scalar(query.with_for_update())
    if event is None:
        raise HTTPException(404, "练习记录不存在")

    data = dict(event.event_data or {})
    if data.get("revoked"):
        return _feedback(event)

    # Mark any indirect L1 LearnerEvidence rows revoked in place (preserving original payload).
    l1_rows = (
        await db.scalars(
            select(LearnerEvidence).where(
                LearnerEvidence.user_id == int(user_id),
                LearnerEvidence.source_type == COACH_L1_SOURCE_TYPE,
                LearnerEvidence.source_event_id == event.id,
            )
        )
    ).all()
    for row in l1_rows:
        row.payload = {**(row.payload or {}), "revoked": True}

    # Preserve original answer, question, rubric, and facet history; only set revoked markers.
    data.update(
        revoked=True,
        revoked_at=to_utc_iso(utc_now_db()),
        mastery_reason="revoked",
    )
    event.event_data = data
    await db.flush()

    await record_learning_event(
        db,
        user_id,
        "practice.revoked",
        source="coach_chat",
        payload={
            "event_id": event.id,
            "evidence_id": data.get("evidence_id"),
            "attempt_id": data.get("attempt_id"),
        },
        dedupe_key=f"coach_practice_undo:{event.id}",
    )
    return _feedback(event)


async def undo_coach_practice(
    db: AsyncSession, user_id: int, *, event_id: int | None = None,
    evidence_id: int | None = None,
) -> dict[str, Any]:
    query = select(LearningEvent).where(
        LearningEvent.user_id == user_id, LearningEvent.source.in_(COACH_PRACTICE_SOURCES),
        LearningEvent.event_type == "practice.answered")
    if event_id is not None:
        query = query.where(LearningEvent.id == event_id)
    elif evidence_id is not None:
        query = query.where(LearningEvent.event_data["evidence_id"].as_integer() == evidence_id)
    else:
        raise HTTPException(404, "练习记录不存在")
    event = await db.scalar(query.with_for_update())
    if event is None:
        raise HTTPException(404, "练习记录不存在")
    data = dict(event.event_data or {})
    if data.get("revoked"):
        return _feedback(event)
    rows = (await db.scalars(select(LearnerEvidence).where(
        LearnerEvidence.user_id == user_id, LearnerEvidence.source_type == "coach_chat",
        LearnerEvidence.source_event_id == event.id))).all()
    concept_ids = {row.concept_id for row in rows}
    for row in rows:
        await db.delete(row)
    l1_rows = (await db.scalars(select(LearnerEvidence).where(
        LearnerEvidence.user_id == user_id, LearnerEvidence.source_type == COACH_L1_SOURCE_TYPE,
        LearnerEvidence.source_event_id == event.id))).all()
    for row in l1_rows:
        row.payload = {**(row.payload or {}), "revoked": True}
    data.update(revoked=True, mastery_before=None, mastery_after=None,
                mastery_reason="revoked")
    event.event_data = data
    await db.flush()
    for concept_id in concept_ids:
        await recompute_concept_state(db, user_id, concept_id)
    if data.get("progress_after") is not None:
        # Undo plays the recorded change backwards: recorded state -> current.
        after = await _mastery(db, user_id, event.chapter_id)
        event.event_data = {**data, "progress_before": data["progress_after"],
                            "progress_after": _compact(after)}
        await db.flush()
    # Audit includes identifiers only, never the answer, question or quotation.
    await record_learning_event(db, user_id, "practice.revoked", source="coach_chat",
        payload={"event_id": event.id, "evidence_id": data.get("evidence_id")},
        dedupe_key=f"coach_practice_undo:{event.id}")
    return _feedback(event)
