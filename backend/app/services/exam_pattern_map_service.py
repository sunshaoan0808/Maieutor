"""P1-01 Cross-exam pattern map, anti-false-merge clustering, and interleaving discrimination drill.

Design & B01 guarantees:
- Strict owner isolation: every DB query is filtered by ``user_id == int(user_id)``.
- Strict ``reserved`` isolation: sources or analyses with ``usability_level == "reserved"``
  NEVER enter counts, year coverage, excluded_years, representative_sources, wrong_count,
  or interleaving prompts (zero information leak).
- Disputed & inactive isolation: ``is_active == False`` or ``dispute_state == "disputed"``
  sources never inflate verified frequencies (tracked separately in non-reserved metadata).
- Honest multi-year coverage: separates ``comparable_years`` (exam materials with active
  non-reserved Tier 0 sources fully covered by ready Tier 1 analyses) from ``excluded_years``
  (``unscanned``, ``incomplete_scan``, ``needs_check``). Never fakes 100% coverage and never
  claims to predict future exams.
- Exact deduplication & anti-false-merge clustering:
  * Deduplicates reprinted/re-imported scans and renumbered identical stems via
    ``normalize_stem_fingerprint`` within the same material/year (or duplicate exam re-import).
  * Classifies pairwise relations via ``classify_question_relation`` into
    ``reprint_duplicate | numeric_sibling | same_capability_diff_method |
    distinct_condition_flip | different_capability``.
  * Two items with ``distinct_condition_flip`` NEVER merge into the same pattern count.
- Separate frequency columns: ``exam_count``, ``textbook_count``, and ``wrong_count``
  (active non-retracted ``WrongQuestion`` owned by ``user_id``) are NEVER summed together.
- Interleaving discrimination drill: reuses ``cross_domain_transfer_service.select_interleaving_discrimination``
  to mix non-reserved representative sources across adjacent patterns with method/pattern
  names stripped (``hide_method_names=True``).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
import hashlib
import re
from typing import Any, Literal
import unicodedata

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material import Chapter, Material
from app.models.question import Question, QuizRecord, WrongQuestion
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.services.cross_domain_transfer_service import (
    _redact_method_names,
    select_interleaving_discrimination,
)
from app.services.doc_role_service import effective_role
from app.services.folder_mindmap_service import (
    normalize_folder_display_path,
    parse_material_folder_parts,
)
from app.services.project_folder_service import (
    extract_material_folder,
    material_matches_folder,
    normalize_folder_path,
)
from app.services.targeted_practice_service import structural_skeleton

QuestionRelation = Literal[
    "reprint_duplicate",
    "numeric_sibling",
    "same_capability_diff_method",
    "distinct_condition_flip",
    "different_capability",
]

PersonalStatus = Literal["unpracticed", "needs_attention", "steady"]

_EXAM_YEAR_MIN = 1990
_EXAM_YEAR_MAX = 2035
_EXAM_YEAR_RE = re.compile(r"(?<!\d)(199\d|20\d{2})(?!\d)")
_YEAR_RANGE_RE = re.compile(r"(?<!\d)(199\d|20\d{2})\s*[-–—~～至]\s*(199\d|20\d{2})(?!\d)")
_YEAR_EXPLICIT_SUFFIX_RE = re.compile(r"^[\s_-]*(?:学年|年度|年|届)")
_NON_YEAR_UNIT_SUFFIX_RE = re.compile(
    r"^[\s_-]*(?:"
    r"分册|题|道|词|字|页|个|条|例|讲|章|节|课|篇|套|份|分"
    r"|(?:km|mb|gb|px|m|questions?|words?|pages?|items?|problems?)(?![A-Za-z])"
    r")",
    re.IGNORECASE,
)
_NON_YEAR_ITEM_PREFIX_RE = re.compile(
    r"(?:"
    r"(?:第|共|约|超|精选|必背|高频|冲刺)[\s_-]*"
    r"|(?<![A-Za-z])(?:No\.|No|Q\.|Q)[\s_-]*"
    r"|#[\s_-]*"
    r")$",
    re.IGNORECASE,
)

_LEADING_NO_RE = re.compile(
    r"^\s*(?:"
    r"第\s*[0-9一二三四五六七八九十百千]{1,4}\s*[题问小题]\s*[:：.、．)）]?\s*|"
    r"(?:例题?|习题|练习题?|思考题|演练|变式)\s*\d{1,4}(?:\.\d{1,3})?\s*[:：.、．)）\s]+\s*|"
    r"Q\s*\d{1,4}\s*[:：.、．)）\s]+\s*|"
    r"[\(（\[【]\s*(?:\d{1,4}|[一二三四五六七八九十]{1,3})\s*[\)）\]】]\s*[:：.、．]?\s*|"
    r"\d{1,4}\s*[、.．\)）:：]\s*(?!\d)|"
    r"[一二三四五六七八九十]{1,3}\s*[、.．]\s*"
    r")",
    re.IGNORECASE,
)
_OPTION_PREFIX_RE = re.compile(r"^\s*[\(（]?\s*[A-Ha-h]\s*[\)）\.、．:：]\s*")
_SCORE_TAG_RE = re.compile(r"[\(（\[【]\s*(?:本题|共|每小题)?\s*\d+(?:\.\d+)?\s*分\s*[\)）\]】]")
_PAGE_MARKER_INLINE_RE = re.compile(r"\[P\.\d+\]|---\s*Page\s*\d+\s*---|第\s*\d+\s*页", re.IGNORECASE)
_CHAINED_INTERVAL_RE = re.compile(
    r"(?:[\-+]?\d+(?:\.\d+)?|[a-zA-Z])\s*(?:<=|≤|<)\s*[a-zA-Z][\w'′()]*\s*(?:<=|≤|<)\s*(?:[\-+]?\d+(?:\.\d+)?|[a-zA-Z])"
)

_MATH_OP_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"!==|!=|≠|<>|不等于"), " NEQ "),
    (re.compile(r">=|≥|大于等于|不小于"), " GTE "),
    (re.compile(r"<=|≤|小于等于|不大于"), " LTE "),
    (re.compile(r"==|="), " EQ "),
    (re.compile(r">"), " GT "),
    (re.compile(r"<"), " LT "),
    (re.compile(r"[′'’]"), " PRIME "),
)
_STRIP_FINGERPRINT_NOISE_RE = re.compile(r"[^0-9a-zA-Z\u4e00-\u9fff_]+")

_SIG_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?(?:%)?")
_SIG_WHITESPACE_PUNCT_RE = re.compile(r"[\s,，。.;；:：!！?？、()（）\[\]【】\"'“”‘’·—–\-]+")

_METHOD_TERM_SPLIT_RE = re.compile(r"[/／·、,，;；|｜\s与及和]+")
_EXPLICIT_METHOD_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"[\u4e00-\u9fff]{2,10}(?:定理|公式|法则|准则|方法|算法|判别法|检验法|调度|策略|分解|变换|积分法|求导法)"
    ),
    re.compile(
        r"\b(?:Bayes|Lagrange|Cauchy|Rolle|L['’]Hopital|Taylor|Fourier|Laplace|"
        r"Dijkstra|Bellman[- ]Ford|Floyd|Kruskal|Prim|SJF|SRTF|RR|FIFO|LRU|OPT)\b",
        re.IGNORECASE,
    ),
)

_NEGATION_ZH_RE = re.compile(
    r"(?P<neg>不要求|不允许|不可|不能|不再|没有|未|非|无|不)(?P<core>[\u4e00-\u9fff]{2,6})"
)
_NEGATION_EN_RE = re.compile(
    r"\b(?P<neg>not|no|non-|without)\s*(?P<core>[a-z]{3,16})\b",
    re.IGNORECASE,
)
_GENERIC_NEGATION_STOPWORDS: frozenset[str] = frozenset({
    "知道", "清楚", "确定", "相同", "一样", "一样大", "一致", "小于", "大于", "等于",
    "超过", "低于", "少于", "多于", "足以", "一定", "必然", "需要", "考虑", "包括",
    "包含", "影响", "成立", "存在", "满足", "改变", "相同", "重复", "放回", "独立",
    "连续", "抢占", "收敛", "相关", "奇异", "可逆", "有界", "有序", "齐次", "阻塞",
})


@dataclass(frozen=True)
class ConditionPolarityAxis:
    """Declarative condition polarity axis for anti-false-merge detection.

    Poles are evaluated in order; matched spans from earlier (typically negated or more
    specific) poles are masked before testing later poles so e.g. ``不放回`` never also
    triggers ``放回``.
    """

    axis: str
    display_flip: str
    poles: tuple[tuple[str, re.Pattern[str], str], ...]
    opposite_pairs: frozenset[tuple[str, str]] | None = None

    def is_opposite(self, pole_a: str, pole_b: str) -> bool:
        if pole_a == pole_b:
            return False
        if self.opposite_pairs is None:
            return True
        return (pole_a, pole_b) in self.opposite_pairs or (pole_b, pole_a) in self.opposite_pairs


CONDITION_POLARITY_AXES: tuple[ConditionPolarityAxis, ...] = (
    ConditionPolarityAxis(
        axis="sampling_replacement",
        display_flip="有放回 vs 不放回",
        poles=(
            (
                "without_replacement",
                re.compile(
                    r"不放回|无放回|不重置|不再放回|"
                    r"一次(?:同时)?(?:任)?取\s*[两二三四五六七八九十\d]+\s*[个只张球件]|"
                    r"\bwithout\s+replacement\b",
                    re.IGNORECASE,
                ),
                "不放回",
            ),
            (
                "with_replacement",
                re.compile(
                    r"有放回|放回抽样|每次放回|放回(?:后)?再取|放回(?:的|地)?|\bwith\s+replacement\b",
                    re.IGNORECASE,
                ),
                "有放回",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="interval_endpoint_continuity",
        display_flip="闭区间连续 vs 开区间/不要求端点连续",
        poles=(
            (
                "open_or_no_endpoint",
                re.compile(
                    r"不要求端点连续|端点不(?:要求|一定|必)?连续|端点处不连续|"
                    r"仅在开区间\s*(?:\([^()\[\]]+\))?\s*(?:内|上)?连续|"
                    r"开区间\s*(?:\([^()\[\]]+\))?\s*(?:内|上)?连续|"
                    r"在\s*(?:开区间\s*)?\([^()\[\]]+\)\s*(?:内|上)?连续|"
                    r"\bopen\s+interval\s+continuous\b|\bnot\s+continuous\s+at\s+endpoints?\b",
                    re.IGNORECASE,
                ),
                "开区间连续/不要求端点连续",
            ),
            (
                "closed_endpoint",
                re.compile(
                    r"闭区间\s*(?:\[[^\[\]]+\])?\s*(?:上|内)?连续|端点(?:也|均)?连续|"
                    r"在\s*(?:闭区间\s*)?\[[^\[\]]+\]\s*(?:上|内)?连续|"
                    r"\bclosed\s+interval\s+continuous\b",
                    re.IGNORECASE,
                ),
                "闭区间连续",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="observation_conditioning",
        display_flip="已知首次结果 vs 不看/未知首次结果",
        poles=(
            (
                "unobserved",
                re.compile(
                    r"不看(?:第一次|首次|颜色|结果)|不知道(?:第一次|首次)|"
                    r"未观察(?:到)?|未知(?:第一次|首次)|不观察|"
                    r"\bunobserved\b|\bwithout\s+observing\b",
                    re.IGNORECASE,
                ),
                "不看/未知首次结果",
            ),
            (
                "observed",
                re.compile(
                    r"已知(?:第一次|首次|前一次|抽到|取出)|"
                    r"观察到(?:第一次|首次)|在已知.{0,12}条件下|"
                    r"\bgiven\s+(?:the\s+)?first\b|\bconditioned\s+on\b",
                    re.IGNORECASE,
                ),
                "已知首次结果",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="preemption_regime",
        display_flip="抢占 vs 非抢占",
        poles=(
            (
                "non_preemptive",
                re.compile(r"非抢占(?:式)?|不可抢占|不抢占|非剥夺(?:式)?|\bnon[\s-]*preemptive\b", re.IGNORECASE),
                "非抢占",
            ),
            (
                "preemptive",
                re.compile(r"抢占(?:式)?|可抢占|剥夺(?:式)?|\bpreemptive\b", re.IGNORECASE),
                "抢占",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="repetition_allowance",
        display_flip="允许重复 vs 不允许重复",
        poles=(
            (
                "no_repetition",
                re.compile(
                    r"不允许重复|不可重复|不能重复|不重复|互不相同|两两不同|无重复|"
                    r"\bwithout\s+repetition\b|\bno\s+repeats?\b|\bdistinct\s+elements?\b",
                    re.IGNORECASE,
                ),
                "不允许重复",
            ),
            (
                "allow_repetition",
                re.compile(
                    r"允许重复|可以重复|可重复|能重复|\bwith\s+repetition\b|\brepeats?\s+allowed\b",
                    re.IGNORECASE,
                ),
                "允许重复",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="monotonicity_direction",
        display_flip="单调递增 vs 单调递减",
        poles=(
            (
                "decreasing",
                re.compile(
                    r"(?:严格)?单调递?减|严格递减|递减函数|\b(?:strictly\s+|monoton(?:ic|ically)\s+)decreasing\b",
                    re.IGNORECASE,
                ),
                "单调递减",
            ),
            (
                "increasing",
                re.compile(
                    r"(?:严格)?单调递?增|严格递增|递增函数|\b(?:strictly\s+|monoton(?:ic|ically)\s+)increasing\b",
                    re.IGNORECASE,
                ),
                "单调递增",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="convergence_regime",
        display_flip="收敛 vs 发散",
        poles=(
            (
                "divergent",
                re.compile(r"发散|不收敛|\bdiverg(?:e|es|ent|ence)\b", re.IGNORECASE),
                "发散",
            ),
            (
                "convergent",
                re.compile(r"(?:绝对|条件)?收敛|\bconverg(?:e|es|ent|ence)\b", re.IGNORECASE),
                "收敛",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="derivative_zero_guard",
        display_flip="g'(x) ≠ 0 vs g'(x) = 0",
        poles=(
            (
                "deriv_nonzero",
                re.compile(
                    r"(?:[a-zA-Z]\s*['′’]\s*\([^)]*\)|导数)\s*(?:!=|≠|<>|不等于|不为)\s*0|"
                    r"导数恒不为\s*0|分母导数不为\s*0",
                    re.IGNORECASE,
                ),
                "g'(x) ≠ 0",
            ),
            (
                "deriv_zero",
                re.compile(
                    r"(?:[a-zA-Z]\s*['′’]\s*\([^)]*\)|导数)\s*(?:==|=|等于|为)\s*0|"
                    r"允许(?:导数|[a-zA-Z]\s*['′’]\s*\([^)]*\))\s*(?:等于|为)\s*0|"
                    r"导数可(?:能)?为\s*0",
                    re.IGNORECASE,
                ),
                "g'(x) = 0",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="inequality_sign",
        display_flip="> 0 vs < 0",
        poles=(
            (
                "negative",
                re.compile(r"(?<![=<>!])<\s*0(?![.\d])|小于\s*0|恒为负|严格为负|负定|\bnegative\s+definite\b", re.IGNORECASE),
                "< 0",
            ),
            (
                "positive",
                re.compile(r"(?<![=<>!])>\s*0(?![.\d])|大于\s*0|恒为正|严格为正|正定|\bpositive\s+definite\b", re.IGNORECASE),
                "> 0",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="inequality_bound",
        display_flip=">= vs < / <= vs >",
        poles=(
            (
                "gte",
                re.compile(r"(?:>=|≥|大于等于|不小于)\s*(?:[\-+]?\d+(?:\.\d+)?|[a-zA-Z])"),
                ">=",
            ),
            (
                "lte",
                re.compile(r"(?:<=|≤|小于等于|不大于)\s*(?:[\-+]?\d+(?:\.\d+)?|[a-zA-Z])"),
                "<=",
            ),
            (
                "gt",
                re.compile(r"(?<![=<>!])>\s*(?:[\-+]?\d+(?:\.\d+)?|[a-zA-Z](?![a-zA-Z0-9_]))|大于\s*(?:[\-+]?\d+(?:\.\d+)?|[a-zA-Z])"),
                ">",
            ),
            (
                "lt",
                re.compile(r"(?<![=<>!])<\s*(?:[\-+]?\d+(?:\.\d+)?|[a-zA-Z](?![a-zA-Z0-9_>]))|小于\s*(?:[\-+]?\d+(?:\.\d+)?|[a-zA-Z])"),
                "<",
            ),
        ),
        opposite_pairs=frozenset({
            ("gte", "lt"),
            ("lte", "gt"),
            ("gt", "lt"),
            ("gte", "lte"),
        }),
    ),
    ConditionPolarityAxis(
        axis="independence_regime",
        display_flip="独立 vs 不独立",
        poles=(
            (
                "dependent",
                re.compile(
                    r"不(?:相互|两两)?独立|非独立|不独立|\bnot\s+(?:mutually\s+)?independent\b|\bdependent\s+(?:events?|variables?)\b",
                    re.IGNORECASE,
                ),
                "不独立",
            ),
            (
                "independent",
                re.compile(r"(?:相互|两两)?独立|\b(?:mutually\s+)?independent\b", re.IGNORECASE),
                "独立",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="linear_independence",
        display_flip="线性无关 vs 线性相关",
        poles=(
            (
                "linearly_dependent",
                re.compile(r"线性相关|\blinearly\s+dependent\b", re.IGNORECASE),
                "线性相关",
            ),
            (
                "linearly_independent",
                re.compile(r"线性无关|\blinearly\s+independent\b", re.IGNORECASE),
                "线性无关",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="order_sensitivity",
        display_flip="有序 vs 无序",
        poles=(
            (
                "unordered",
                re.compile(r"无序|不计顺序|不考虑顺序|与顺序无关|\bunordered\b|\border\s+does\s+not\s+matter\b", re.IGNORECASE),
                "无序",
            ),
            (
                "ordered",
                re.compile(r"有序|计顺序|考虑顺序|与顺序有关|\bordered\b|\border\s+matters\b", re.IGNORECASE),
                "有序",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="graph_direction",
        display_flip="有向 vs 无向",
        poles=(
            (
                "undirected",
                re.compile(r"无向图|无向边|无向|\bundirected\b", re.IGNORECASE),
                "无向",
            ),
            (
                "directed",
                re.compile(r"有向图|有向边|有向|\bdirected\b", re.IGNORECASE),
                "有向",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="edge_weight_sign",
        display_flip="非负权边 vs 含负权边",
        poles=(
            (
                "negative_weight",
                re.compile(r"(?:含|存在|允许|有)负权(?:边)?|负边权|\bnegative\s+(?:edge\s+)?weights?\b", re.IGNORECASE),
                "含负权边",
            ),
            (
                "non_negative_weight",
                re.compile(
                    r"非负权(?:边)?|权值(?:均为|非负|大于等于\s*0|恒正)|正权(?:边)?|\bnon[\s-]*negative\s+(?:edge\s+)?weights?\b",
                    re.IGNORECASE,
                ),
                "非负权边",
            ),
        ),
    ),
    ConditionPolarityAxis(
        axis="boundedness",
        display_flip="有界 vs 无界",
        poles=(
            ("unbounded", re.compile(r"无界|\bunbounded\b", re.IGNORECASE), "无界"),
            ("bounded", re.compile(r"有界|\bbounded\b", re.IGNORECASE), "有界"),
        ),
    ),
    ConditionPolarityAxis(
        axis="synchronization_mode",
        display_flip="同步 vs 异步",
        poles=(
            ("async", re.compile(r"异步|非阻塞|\basynchronous\b|\bnon[\s-]*blocking\b", re.IGNORECASE), "异步/非阻塞"),
            ("sync", re.compile(r"同步|阻塞|\bsynchronous\b|\bblocking\b", re.IGNORECASE), "同步/阻塞"),
        ),
    ),
    ConditionPolarityAxis(
        axis="tail_test_sidedness",
        display_flip="单侧检验 vs 双侧检验",
        poles=(
            ("two_sided", re.compile(r"双侧|双尾|\btwo[\s-]*(?:sided|tailed)\b", re.IGNORECASE), "双侧"),
            ("one_sided", re.compile(r"单侧|单尾|\bone[\s-]*(?:sided|tailed)\b", re.IGNORECASE), "单侧"),
        ),
    ),
    ConditionPolarityAxis(
        axis="homogeneous_regime",
        display_flip="齐次 vs 非齐次",
        poles=(
            ("non_homogeneous", re.compile(r"非齐次|\binhomogeneous\b|\bnon[\s-]*homogeneous\b", re.IGNORECASE), "非齐次"),
            ("homogeneous", re.compile(r"齐次|\bhomogeneous\b", re.IGNORECASE), "齐次"),
        ),
    ),
    ConditionPolarityAxis(
        axis="invertibility_singularity",
        display_flip="可逆/非奇异 vs 不可逆/奇异",
        poles=(
            (
                "singular",
                re.compile(r"不可逆|奇异矩阵|奇异|行列式(?:等于|为)\s*0|det\s*=\s*0|\bsingular\b|\bnon[\s-]*invertible\b", re.IGNORECASE),
                "不可逆/奇异",
            ),
            (
                "invertible",
                re.compile(r"可逆|非奇异|行列式(?:不等于|不为|!=|≠)\s*0|det\s*(?:!=|≠)\s*0|\binvertible\b|\bnon[\s-]*singular\b", re.IGNORECASE),
                "可逆/非奇异",
            ),
        ),
    ),
)

_AXIS_BY_NAME: dict[str, ConditionPolarityAxis] = {axis.axis: axis for axis in CONDITION_POLARITY_AXES}


def _is_rejected_year_context(text: str, start: int, end: int) -> bool:
    """Return True when a 4-digit token is clearly a quantity, unit, or item number rather than a year."""
    before = text[:start]
    after = text[end:]
    if _NON_YEAR_UNIT_SUFFIX_RE.match(after):
        return True
    if _NON_YEAR_ITEM_PREFIX_RE.search(before) and not _YEAR_EXPLICIT_SUFFIX_RE.match(after):
        return True
    return False


def _extract_year_from_segment(segment: str) -> int | None:
    """Extract a single exam year (1990-2035) from one title or folder segment."""
    clean = unicodedata.normalize("NFKC", str(segment or "")).strip()
    if not clean:
        return None
    # Distinguish multi-year anthologies (e.g. "2015-2024真题合集") from academic years ("2023-2024学年"),
    # and strip non-year numeric ranges (e.g. "第2000-2001题").
    cleaned_parts: list[str] = []
    last_idx = 0
    for range_match in _YEAR_RANGE_RE.finditer(clean):
        y1, y2 = int(range_match.group(1)), int(range_match.group(2))
        if (
            abs(y2 - y1) <= 1
            and _EXAM_YEAR_MIN <= y1 <= _EXAM_YEAR_MAX
            and _EXAM_YEAR_MIN <= y2 <= _EXAM_YEAR_MAX
            and not _is_rejected_year_context(clean, range_match.start(), range_match.end())
        ):
            return y2
        cleaned_parts.append(clean[last_idx:range_match.start()])
        cleaned_parts.append(" ")
        last_idx = range_match.end()
    if cleaned_parts:
        cleaned_parts.append(clean[last_idx:])
        clean = "".join(cleaned_parts)

    for match in _EXAM_YEAR_RE.finditer(clean):
        year = int(match.group(1))
        if not (_EXAM_YEAR_MIN <= year <= _EXAM_YEAR_MAX):
            continue
        if _is_rejected_year_context(clean, match.start(), match.end()):
            continue
        return year
    return None


def extract_exam_year(title: str | None, folder_path: str | None = None) -> int | None:
    """Extract exam year (1990-2035) from material title (leaf first) or folder path."""
    folder_from_title, leaf, display = parse_material_folder_parts(title or "")
    for candidate in (display, leaf):
        year = _extract_year_from_segment(candidate)
        if year is not None:
            return year

    effective_folder = normalize_folder_path(folder_from_title or folder_path or "")
    if effective_folder:
        for seg in reversed(effective_folder.split("/")):
            year = _extract_year_from_segment(seg)
            if year is not None:
                return year
    return None


def _strip_leading_question_numbers(text: str) -> str:
    cur = text
    for _ in range(4):
        nxt = _LEADING_NO_RE.sub("", cur, count=1)
        if nxt == cur:
            break
        cur = nxt
    return cur


def _normalize_single_text_for_fingerprint(text: str) -> str:
    norm = unicodedata.normalize("NFKC", str(text or "")).strip()
    if not norm:
        return ""
    norm = _PAGE_MARKER_INLINE_RE.sub(" ", norm)
    norm = _SCORE_TAG_RE.sub(" ", norm)
    norm = _strip_leading_question_numbers(norm)
    for pattern, token in _MATH_OP_REPLACEMENTS:
        norm = pattern.sub(token, norm)
    norm = _STRIP_FINGERPRINT_NOISE_RE.sub("", norm).casefold()
    return norm


def normalize_stem_fingerprint(
    stem: str,
    shared_context: str = "",
    options: Sequence[str] | None = None,
) -> str:
    """Return canonical stem fingerprint stripping leading question numbers, whitespace, and prose punctuation.

    Preserves mathematical comparison operators (``!=``, ``=``, ``>=``, ``<``, ``'``) so
    condition-flipped formulas never collide while renumbered or re-scanned identical stems match.
    """
    parts: list[str] = []
    ctx_norm = _normalize_single_text_for_fingerprint(shared_context)
    if ctx_norm:
        parts.append(f"ctx:{ctx_norm}")
    stem_norm = _normalize_single_text_for_fingerprint(stem)
    if stem_norm:
        parts.append(stem_norm)
    if options:
        opt_parts: list[str] = []
        for opt in options:
            cleaned_opt = _OPTION_PREFIX_RE.sub("", str(opt or "").strip())
            opt_norm = _normalize_single_text_for_fingerprint(cleaned_opt)
            if opt_norm:
                opt_parts.append(opt_norm)
        if opt_parts:
            parts.append("opts:" + "|".join(opt_parts))
    return "||".join(parts)


def _normalize_capability_tag(tag: str | None) -> str:
    clean = unicodedata.normalize("NFKC", str(tag or "")).strip()
    clean = re.sub(r"\s+", " ", clean)
    return clean


def _capability_key(tag: str | None) -> str:
    clean = _normalize_capability_tag(tag)
    return _SIG_WHITESPACE_PUNCT_RE.sub("", clean).casefold()


def _normalize_signature_key(sig: str | None) -> str:
    clean = unicodedata.normalize("NFKC", str(sig or "")).strip()
    if not clean:
        return ""
    clean = _SIG_NUMBER_RE.sub("<N>", clean)
    for pattern, token in _MATH_OP_REPLACEMENTS:
        clean = pattern.sub(token, clean)
    clean = _SIG_WHITESPACE_PUNCT_RE.sub("", clean).casefold()
    return clean


def _char_bigrams(text: str) -> set[str]:
    compact = _SIG_WHITESPACE_PUNCT_RE.sub("", unicodedata.normalize("NFKC", str(text or "")).casefold())
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _read_item_fields(item: Any) -> dict[str, Any]:
    """Normalize dict, dataclass, ``_IndexedItem``, or ORM-like input for relation & polarity helpers."""
    if isinstance(item, Mapping):
        payload = item.get("payload_json") if isinstance(item.get("payload_json"), Mapping) else {}
        options = item.get("options") if "options" in item else item.get("options_json")
        return {
            "stem": str(item.get("stem") or item.get("content") or ""),
            "shared_context": str(item.get("shared_context") or ""),
            "options": list(options) if isinstance(options, (list, tuple)) else [],
            "capability_tag": str(item.get("capability_tag") or ""),
            "structural_signature": str(item.get("structural_signature") or ""),
            "key_condition": str(item.get("key_condition") or payload.get("key_condition") or ""),
        }
    src = getattr(item, "source", None)
    payload = getattr(item, "payload_json", None)
    payload_map = payload if isinstance(payload, Mapping) else {}
    stem = getattr(item, "stem", None) or getattr(item, "content", None)
    shared_context = getattr(item, "shared_context", None)
    options = getattr(item, "options", None)
    if options is None:
        options = getattr(item, "options_json", None)
    if src is not None:
        if not stem:
            stem = getattr(src, "stem", None)
        if not shared_context:
            shared_context = getattr(src, "shared_context", None)
        if options is None:
            options = getattr(src, "options_json", None)
    return {
        "stem": str(stem or ""),
        "shared_context": str(shared_context or ""),
        "options": list(options) if isinstance(options, (list, tuple)) else [],
        "capability_tag": str(getattr(item, "capability_tag", None) or ""),
        "structural_signature": str(getattr(item, "structural_signature", None) or ""),
        "key_condition": str(getattr(item, "key_condition", None) or payload_map.get("key_condition") or ""),
    }


def _extract_polarities_from_text(text: str) -> dict[str, str]:
    """Extract unambiguous condition poles present in a single text span."""
    norm = unicodedata.normalize("NFKC", str(text or "")).strip()
    if not norm:
        return {}
    # Mask chained bounds like "0 < x < 1" before standalone inequality checks.
    ineq_text = _CHAINED_INTERVAL_RE.sub(" ", norm)
    found: dict[str, str] = {}
    for axis in CONDITION_POLARITY_AXES:
        working = ineq_text if axis.axis in ("inequality_sign", "inequality_bound") else norm
        matched_poles: list[str] = []
        for pole_id, pattern, _label in axis.poles:
            if pattern.search(working):
                matched_poles.append(pole_id)
                working = pattern.sub(" ", working)
        if len(matched_poles) == 1:
            found[axis.axis] = matched_poles[0]
    return found


def extract_condition_polarities(item: Any) -> dict[str, str]:
    """Extract condition polarity map from Tier 1 metadata first, supplemented by stem/context."""
    fields = _read_item_fields(item)
    primary_text = " ; ".join(
        part for part in (fields["key_condition"], fields["structural_signature"]) if part.strip()
    )
    secondary_text = " ; ".join(
        part for part in (fields["stem"], fields["shared_context"]) if part.strip()
    )
    polarities = _extract_polarities_from_text(primary_text)
    if secondary_text:
        for axis_name, pole_id in _extract_polarities_from_text(secondary_text).items():
            polarities.setdefault(axis_name, pole_id)
    return polarities


def _detect_generic_negation_flip(fields_a: dict[str, Any], fields_b: dict[str, Any]) -> str | None:
    """Detect ad-hoc lexical negation contrasts (e.g. ``可微`` vs ``不可微``) across two items."""
    text_a = unicodedata.normalize(
        "NFKC",
        " ".join([fields_a["key_condition"], fields_a["structural_signature"], fields_a["stem"]]),
    )
    text_b = unicodedata.normalize(
        "NFKC",
        " ".join([fields_b["key_condition"], fields_b["structural_signature"], fields_b["stem"]]),
    )
    if not text_a.strip() or not text_b.strip():
        return None

    def _find_one_direction(neg_side: str, pos_side: str) -> str | None:
        for match in _NEGATION_ZH_RE.finditer(neg_side):
            neg_prefix = match.group("neg")
            core = match.group("core")
            # Try sub-prefixes of length 2..len(core) so e.g. "不可微且" still catches "可微".
            for length in range(len(core), 1, -1):
                candidate = core[:length]
                if candidate in _GENERIC_NEGATION_STOPWORDS:
                    continue
                pos_pat = re.compile(
                    rf"(?<!不)(?<!无)(?<!非)(?<!未)(?<!没有)(?<!要求)(?<!允许){re.escape(candidate)}"
                )
                neg_pat = re.compile(rf"(?:不要求|不允许|不可|不能|不再|没有|未|非|无|不){re.escape(candidate)}")
                if pos_pat.search(pos_side) and not neg_pat.search(pos_side) and not pos_pat.search(neg_side):
                    return f"{candidate} vs {neg_prefix}{candidate}"
        for match in _NEGATION_EN_RE.finditer(neg_side):
            neg_prefix = match.group("neg").strip()
            core = match.group("core").casefold()
            if len(core) < 4:
                continue
            pos_pat = re.compile(rf"(?<!not\s)(?<!no\s)(?<!non-)(?<!without\s)\b{re.escape(core)}\b", re.IGNORECASE)
            neg_pat = re.compile(rf"\b(?:not|no|non-|without)\s*{re.escape(core)}\b", re.IGNORECASE)
            if pos_pat.search(pos_side) and not neg_pat.search(pos_side) and not pos_pat.search(neg_side):
                return f"{core} vs {neg_prefix} {core}"
        return None

    return _find_one_direction(text_a, text_b) or _find_one_direction(text_b, text_a)


def find_condition_flips(item_a: Any, item_b: Any) -> list[dict[str, str]]:
    """Return list of detected condition-flip contrasts between two items (empty if compatible)."""
    fields_a = _read_item_fields(item_a)
    fields_b = _read_item_fields(item_b)
    pol_a = extract_condition_polarities(fields_a)
    pol_b = extract_condition_polarities(fields_b)

    flips: list[dict[str, str]] = []
    for axis_name, pole_a in pol_a.items():
        pole_b = pol_b.get(axis_name)
        if not pole_b:
            continue
        axis = _AXIS_BY_NAME.get(axis_name)
        if axis is not None and axis.is_opposite(pole_a, pole_b):
            flips.append({
                "axis": axis.axis,
                "pole_a": pole_a,
                "pole_b": pole_b,
                "display_flip": axis.display_flip,
            })
    if flips:
        return flips

    generic = _detect_generic_negation_flip(fields_a, fields_b)
    if generic:
        flips.append({
            "axis": "generic_negation",
            "pole_a": "positive",
            "pole_b": "negated",
            "display_flip": generic,
        })
    return flips


def classify_question_relation(item_a: Any, item_b: Any) -> QuestionRelation:
    """Classify structural relationship between two question items.

    Returns one of:
    - ``"reprint_duplicate"``: identical stem/options after stripping numbers & prose punctuation.
    - ``"different_capability"``: distinct normalized Tier 1 capability tags.
    - ``"distinct_condition_flip"``: opposite or negated key condition/regime (MUST NOT merge!).
    - ``"numeric_sibling"``: same structural skeleton/signature with only numbers/variables swapped.
    - ``"same_capability_diff_method"``: same capability tag but different method/structure.
    """
    fa = _read_item_fields(item_a)
    fb = _read_item_fields(item_b)

    fp_a = normalize_stem_fingerprint(fa["stem"], fa["shared_context"], fa["options"])
    fp_b = normalize_stem_fingerprint(fb["stem"], fb["shared_context"], fb["options"])
    flips = find_condition_flips(fa, fb)

    if fp_a and fp_b and fp_a == fp_b and not flips:
        return "reprint_duplicate"

    cap_a = _capability_key(fa["capability_tag"])
    cap_b = _capability_key(fb["capability_tag"])
    if cap_a and cap_b and cap_a != cap_b:
        return "different_capability"

    if flips:
        return "distinct_condition_flip"

    skel_a = structural_skeleton(fa["stem"])
    skel_b = structural_skeleton(fb["stem"])
    if skel_a and skel_b and skel_a == skel_b:
        return "numeric_sibling"

    sig_a = _normalize_signature_key(fa["structural_signature"])
    sig_b = _normalize_signature_key(fb["structural_signature"])
    if sig_a and sig_b:
        if sig_a == sig_b:
            return "numeric_sibling"
        sig_sim = SequenceMatcher(None, sig_a, sig_b).ratio()
        if sig_sim >= 0.85:
            return "numeric_sibling"

    if skel_a and skel_b:
        skel_sim = SequenceMatcher(None, skel_a, skel_b).ratio()
        if skel_sim >= 0.88:
            return "numeric_sibling"

    if cap_a and cap_b and cap_a == cap_b:
        return "same_capability_diff_method"

    if _jaccard(_char_bigrams(fa["stem"]), _char_bigrams(fb["stem"])) >= 0.35:
        return "same_capability_diff_method"
    return "different_capability"


def _make_stem_preview(stem: str | None, shared_context: str | None = None, *, max_len: int = 160) -> str:
    clean_stem = re.sub(r"\s+", " ", str(stem or "")).strip()
    clean_ctx = re.sub(r"\s+", " ", str(shared_context or "")).strip()
    if clean_ctx and len(clean_stem) < max_len // 2:
        combined = f"{clean_ctx} | {clean_stem}" if clean_stem else clean_ctx
    else:
        combined = clean_stem or clean_ctx
    if len(combined) <= max_len:
        return combined
    return combined[: max_len - 1].rstrip() + "…"


def _is_exam_material(
    material: Material,
    *,
    active_source_kinds: set[str],
) -> bool:
    stored = str(material.doc_role or "").strip().lower()
    if stored == "exam":
        return True
    if "exam" in active_source_kinds:
        return True
    if material.doc_role_source != "manual" and effective_role(material) == "exam":
        return True
    return False


def _source_bucket(source: QuestionSource, *, material_is_exam: bool, material: Material) -> str:
    kind = str(source.source_kind or "").strip().lower()
    if kind == "exam":
        return "exam"
    if kind in ("textbook", "chapter"):
        return "textbook"
    if kind == "structured_json":
        return "exam" if material_is_exam else "textbook"
    if material_is_exam:
        return "exam"
    role = str(material.doc_role or "").strip().lower()
    if role == "textbook":
        return "textbook"
    return "other"


def _pole_display_label(axis_name: str, pole_id: str) -> str:
    axis = _AXIS_BY_NAME.get(axis_name)
    if axis is None:
        return pole_id
    for pid, _pat, label in axis.poles:
        if pid == pole_id:
            return label
    return pole_id


@dataclass
class _IndexedItem:
    source: QuestionSource
    material: Material
    tier1: QuestionAnalysis
    tier2: QuestionAnalysis | None
    bucket: str  # "exam" | "textbook" | "other"
    year: int | None
    stem_fingerprint: str
    skeleton: str
    capability_tag: str
    capability_key: str
    structural_signature: str
    signature_key: str
    key_condition: str
    polarities: dict[str, str]
    polarity_sig: tuple[tuple[str, str], ...]
    dimension_key: str


@dataclass
class _PatternCluster:
    capability_tag: str
    capability_key: str
    items: list[_IndexedItem] = field(default_factory=list)
    exam_dedup_keys: set[tuple[Any, ...]] = field(default_factory=set)
    textbook_dedup_keys: set[tuple[Any, ...]] = field(default_factory=set)
    deduped_items: list[_IndexedItem] = field(default_factory=list)
    flip_labels: list[str] = field(default_factory=list)
    pattern_key: str = ""
    typical_condition_flip: str = ""
    wrong_question_ids: set[int] = field(default_factory=set)
    wrong_rows: list[WrongQuestion] = field(default_factory=list)
    quiz_records: list[QuizRecord] = field(default_factory=list)


def _items_can_cluster(candidate: _IndexedItem, cluster: _PatternCluster) -> bool:
    """Check whether ``candidate`` belongs to ``cluster`` without ever violating anti-false-merge."""
    if candidate.capability_key != cluster.capability_key:
        return False
    # Hard invariant: NEVER merge with ANY cluster member that has a condition flip!
    for member in cluster.items:
        if find_condition_flips(candidate, member):
            return False

    anchor = cluster.items[0]
    rel = classify_question_relation(candidate, anchor)
    if rel in ("reprint_duplicate", "numeric_sibling"):
        return True

    if candidate.signature_key and anchor.signature_key:
        if candidate.signature_key == anchor.signature_key:
            return True
        if SequenceMatcher(None, candidate.signature_key, anchor.signature_key).ratio() >= 0.72:
            return True
        if _jaccard(_char_bigrams(candidate.structural_signature), _char_bigrams(anchor.structural_signature)) >= 0.55:
            return True
    elif not candidate.signature_key and not anchor.signature_key:
        # Both lack structural signature: only merge if polarity signature matches and skeletons are close.
        if candidate.polarity_sig == anchor.polarity_sig:
            if _jaccard(_char_bigrams(candidate.skeleton), _char_bigrams(anchor.skeleton)) >= 0.50:
                return True
    return False


def _make_pattern_key(cluster: _PatternCluster) -> str:
    cap_clean = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "_", cluster.capability_tag).strip("_").lower()[:32]
    if not cap_clean:
        cap_clean = "pattern"
    sig_counter = Counter(it.signature_key for it in cluster.items if it.signature_key)
    rep_sig = sig_counter.most_common(1)[0][0] if sig_counter else ""
    pol_items = sorted({pair for it in cluster.items for pair in it.polarity_sig})
    seed = f"{cluster.capability_key}|{rep_sig}|{pol_items}"
    if not rep_sig and not pol_items:
        skel_first = sorted(it.skeleton for it in cluster.items if it.skeleton)
        seed += "|" + (skel_first[0] if skel_first else str(cluster.items[0].source.id))
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]
    return f"{cap_clean}:{digest}"


def _derive_typical_condition_flip(cluster: _PatternCluster) -> str:
    """Derive a concise, grounded description of the key deciding condition / observed flip."""
    # 1. Observed sibling condition flip within the same capability tag.
    if cluster.flip_labels:
        primary_flip = Counter(cluster.flip_labels).most_common(1)[0][0]
        # Attach this cluster's specific pole when available so sibling clusters stay distinguishable.
        pole_labels: list[str] = []
        for it in cluster.items:
            for axis_name, pole_id in it.polarity_sig:
                axis = _AXIS_BY_NAME.get(axis_name)
                if axis and axis.display_flip == primary_flip:
                    lbl = _pole_display_label(axis_name, pole_id)
                    if lbl not in pole_labels:
                        pole_labels.append(lbl)
        if pole_labels:
            return f"本类条件：{pole_labels[0]}（易混淆翻转：{primary_flip}）"
        return f"易混淆翻转：{primary_flip}"

    # 2. Tier 2 cached counterfactual direction if present.
    for it in cluster.items:
        if it.tier2 is not None and isinstance(it.tier2.payload_json, Mapping):
            cfs = it.tier2.payload_json.get("counterfactual_directions")
            if isinstance(cfs, list):
                for entry in cfs:
                    if isinstance(entry, Mapping):
                        change = str(entry.get("change_condition") or "").strip()
                        if change:
                            return change[:160]

    # 3. Detected condition polarity axis on this cluster.
    axis_counter: Counter[tuple[str, str]] = Counter()
    for it in cluster.items:
        for pair in it.polarity_sig:
            axis_counter[pair] += 1
    if axis_counter:
        (axis_name, pole_id), _ = axis_counter.most_common(1)[0]
        axis = _AXIS_BY_NAME.get(axis_name)
        pole_lbl = _pole_display_label(axis_name, pole_id)
        if axis is not None:
            return f"关键条件：{pole_lbl}（常见翻转：{axis.display_flip}）"

    # 4. Tier 1 key_condition or structural_signature.
    kc_counter = Counter(it.key_condition for it in cluster.items if it.key_condition)
    if kc_counter:
        return kc_counter.most_common(1)[0][0][:160]
    sig_counter = Counter(it.structural_signature for it in cluster.items if it.structural_signature)
    if sig_counter:
        return sig_counter.most_common(1)[0][0][:160]
    return "注意核对题干适用边界与隐含条件"


def _select_representative_sources(
    cluster: _PatternCluster,
    *,
    max_representatives: int,
) -> list[dict[str, Any]]:
    """Choose traceable, non-reserved representative sources prioritizing distinct recent years."""
    limit = max(1, int(max_representatives))
    # Prefer exam sources first, novel items first, newest years first, stable by source_id.
    ordered = sorted(
        cluster.deduped_items,
        key=lambda it: (
            0 if it.bucket == "exam" else 1,
            0 if bool(it.tier1.novel_vs_sibling) else 1,
            -(it.year if it.year is not None else -1),
            int(it.source.id),
        ),
    )
    selected: list[_IndexedItem] = []
    seen_ids: set[int] = set()
    seen_years: set[int] = set()

    # Pass 1: maximize year diversity among exam sources.
    for it in ordered:
        if len(selected) >= limit:
            break
        sid = int(it.source.id)
        if sid in seen_ids:
            continue
        if it.bucket == "exam" and it.year is not None and it.year not in seen_years:
            selected.append(it)
            seen_ids.add(sid)
            seen_years.add(it.year)

    # Ensure at least one textbook representative when textbook items exist and space permits.
    if len(selected) < limit:
        for it in ordered:
            if it.bucket == "textbook" and int(it.source.id) not in seen_ids:
                selected.append(it)
                seen_ids.add(int(it.source.id))
                break

    # Pass 2: fill remaining slots.
    for it in ordered:
        if len(selected) >= limit:
            break
        sid = int(it.source.id)
        if sid not in seen_ids:
            selected.append(it)
            seen_ids.add(sid)

    return [
        {
            "question_source_id": int(it.source.id),
            "material_id": int(it.material.id),
            "material_title": str(it.material.title or ""),
            "year": it.year,
            "item_no": str(it.source.item_no or ""),
            "locator": str(it.source.locator or ""),
            "page_no": int(it.source.page_no) if it.source.page_no is not None else None,
            "stem_preview": _make_stem_preview(it.source.stem, it.source.shared_context),
        }
        for it in selected
    ]


def _compute_personal_status(cluster: _PatternCluster) -> PersonalStatus:
    """Compute personal mastery status strictly from owned non-retracted practice evidence."""
    unmastered_wrongs = [w for w in cluster.wrong_rows if str(w.mastery_status or "not_mastered") != "mastered"]
    if unmastered_wrongs:
        return "needs_attention"

    records = sorted(
        cluster.quiz_records,
        key=lambda r: (r.created_at is not None, r.created_at or datetime.min, int(r.id)),
    )
    if records:
        correct = sum(1 for r in records if r.is_correct is True)
        total = len(records)
        latest = records[-1]
        if latest.is_correct is False or (total > 0 and (correct / total) < 0.7):
            return "needs_attention"
        return "steady"

    if cluster.wrong_rows:
        # All matched active wrong questions are marked mastered.
        return "steady"
    return "unpracticed"


def _resolve_scope_label(
    *,
    folder_path: str | None,
    subject: str | None,
    material_ids: Sequence[int] | None,
    years: Sequence[int] | None,
    materials: Sequence[Material],
) -> str:
    parts: list[str] = []
    if folder_path and normalize_folder_path(folder_path):
        parts.append(normalize_folder_display_path(folder_path))
    elif subject and str(subject).strip():
        parts.append(str(subject).strip())
    elif material_ids is not None:
        if len(materials) == 1:
            parts.append(str(materials[0].title or f"资料 #{materials[0].id}"))
        else:
            parts.append(f"已选 {len(materials)} 份资料")
    else:
        parts.append("全部资料")

    if subject and str(subject).strip() and folder_path and normalize_folder_path(folder_path):
        subj = str(subject).strip()
        if subj.casefold() not in parts[0].casefold():
            parts.append(subj)

    if years:
        clean_years = sorted({int(y) for y in years})
        if len(clean_years) == 1:
            parts.append(f"{clean_years[0]}年")
        elif clean_years:
            parts.append(f"{clean_years[0]}–{clean_years[-1]}年")

    return " · ".join(parts)


async def _load_scoped_materials(
    db: AsyncSession,
    user_id: int,
    *,
    folder_path: str | None = None,
    material_ids: Sequence[int] | None = None,
    subject: str | None = None,
) -> list[Material]:
    uid = int(user_id)
    stmt = select(Material).where(Material.user_id == uid)
    if material_ids is not None:
        clean_ids = [int(mid) for mid in material_ids]
        if not clean_ids:
            return []
        stmt = stmt.where(Material.id.in_(clean_ids))
    stmt = stmt.order_by(Material.title.asc(), Material.id.asc())
    materials = list((await db.scalars(stmt)).all())

    norm_folder = normalize_folder_path(folder_path) if folder_path else ""
    if norm_folder:
        materials = [
            m for m in materials
            if material_matches_folder(m.title, norm_folder, include_subfolders=True)
        ]

    clean_subject = str(subject or "").strip().casefold()
    if clean_subject:
        materials = [
            m for m in materials
            if clean_subject in str(m.title or "").casefold()
        ]
    return materials


async def _build_exam_pattern_map_internal(
    db: AsyncSession,
    user_id: int,
    *,
    folder_path: str | None = None,
    material_ids: Sequence[int] | None = None,
    subject: str | None = None,
    years: Sequence[int] | None = None,
    capability_tag: str | None = None,
    max_representatives: int = 5,
) -> tuple[dict[str, Any], list[_PatternCluster], str]:
    uid = int(user_id)
    materials = await _load_scoped_materials(
        db,
        uid,
        folder_path=folder_path,
        material_ids=material_ids,
        subject=subject,
    )
    scope_label = _resolve_scope_label(
        folder_path=folder_path,
        subject=subject,
        material_ids=material_ids,
        years=years,
        materials=materials,
    )
    if not materials:
        return (
            {
                "scope_label": scope_label,
                "comparable_years": [],
                "excluded_years": [],
                "total_exam_materials": 0,
                "comparable_exam_materials": 0,
                "total_practice_materials": 0,
                "has_year_dimension": False,
                "collection_mode": "practice_collection",
                "patterns": [],
                "interleaving_available": False,
                "excluded_counts": {
                    "disputed_sources": 0,
                    "inactive_sources": 0,
                    "needs_check_sources": 0,
                },
            },
            [],
            scope_label,
        )

    mat_by_id: dict[int, Material] = {int(m.id): m for m in materials}
    mat_ids = list(mat_by_id.keys())

    # Fetch ALL sources in scope owned by user_id (we filter reserved strictly in Python/SQL
    # while detecting pure-reserved holdout materials so they leave zero trace).
    all_sources = list(
        (
            await db.scalars(
                select(QuestionSource)
                .where(
                    QuestionSource.user_id == uid,
                    QuestionSource.source_id.in_(mat_ids),
                )
                .order_by(QuestionSource.source_id.asc(), QuestionSource.line_no.asc(), QuestionSource.id.asc())
            )
        ).all()
    )

    all_source_ids = [int(s.id) for s in all_sources]
    analyses_by_source: dict[int, list[QuestionAnalysis]] = defaultdict(list)
    if all_source_ids:
        rev_by_sid = {int(s.id): str(s.item_revision or "") for s in all_sources}
        ana_rows = list(
            (
                await db.scalars(
                    select(QuestionAnalysis)
                    .where(
                        QuestionAnalysis.user_id == uid,
                        QuestionAnalysis.question_source_id.in_(all_source_ids),
                        QuestionAnalysis.status.notin_(("superseded", "disabled")),
                    )
                    .order_by(QuestionAnalysis.updated_at.desc(), QuestionAnalysis.id.desc())
                )
            ).all()
        )
        for ana in ana_rows:
            sid = int(ana.question_source_id)
            if str(ana.item_revision or "") == rev_by_sid.get(sid):
                analyses_by_source[sid].append(ana)

    # Identify companion answer-key-only material IDs referenced by other sources in scope.
    referenced_answer_mat_ids: set[int] = set()
    sources_by_mat: dict[int, list[QuestionSource]] = defaultdict(list)
    reserved_question_ids: set[int] = set()
    disputed_question_ids: set[int] = set()
    reserved_source_ids: set[int] = set()

    for src in all_sources:
        sid = int(src.id)
        sources_by_mat[int(src.source_id)].append(src)
        current_anas = analyses_by_source.get(sid, [])
        is_reserved = (
            str(src.usability_level or "").strip().lower() == "reserved"
            or any(str(a.usability_level or "").strip().lower() == "reserved" for a in current_anas)
        )
        if is_reserved:
            reserved_source_ids.add(sid)
            if src.question_id is not None:
                reserved_question_ids.add(int(src.question_id))
            continue

        if isinstance(src.answer_source_ref, Mapping) and src.answer_source_ref.get("material_id") is not None:
            try:
                referenced_answer_mat_ids.add(int(src.answer_source_ref["material_id"]))
            except (TypeError, ValueError):
                pass

        is_disputed = (
            str(src.dispute_state or "").strip().lower() == "disputed"
            or any(str(a.status or "").strip().lower() == "disputed" for a in current_anas)
        )
        if is_disputed and src.question_id is not None:
            disputed_question_ids.add(int(src.question_id))

    year_filter = {int(y) for y in years} if years else None

    # Classify materials, compute exam comparability, and collect excluded_years.
    exam_mat_ids: set[int] = set()
    comparable_exam_mat_ids: set[int] = set()
    dated_comparable_exam_mat_ids: set[int] = set()
    practice_mat_ids: set[int] = set()
    comparable_year_set: set[int] = set()
    excluded_years: list[dict[str, Any]] = []
    mat_year_map: dict[int, int | None] = {}

    excluded_disputed_count = 0
    excluded_inactive_count = 0
    excluded_needs_check_count = 0

    eligible_items: list[_IndexedItem] = []

    shared_scope_dim = (
        normalize_folder_path(folder_path)
        if folder_path and normalize_folder_path(folder_path)
        else (str(subject).strip().casefold() if subject and str(subject).strip() else "")
    )

    for mat in materials:
        mid = int(mat.id)
        mat_sources = sources_by_mat.get(mid, [])

        # Zero-leak guard: if a material has active sources and ALL of them are reserved,
        # treat it as a reserved holdout material and skip it completely.
        active_all = [s for s in mat_sources if bool(s.is_active)]
        active_non_reserved = [s for s in active_all if int(s.id) not in reserved_source_ids]
        if active_all and not active_non_reserved:
            continue

        inactive_non_reserved = [
            s for s in mat_sources if (not bool(s.is_active)) and int(s.id) not in reserved_source_ids
        ]
        excluded_inactive_count += len(inactive_non_reserved)

        active_kinds = {str(s.source_kind or "").strip().lower() for s in active_non_reserved}
        is_exam = _is_exam_material(mat, active_source_kinds=active_kinds)
        mat_year = extract_exam_year(mat.title)
        mat_year_map[mid] = mat_year

        if is_exam and year_filter is not None and mat_year not in year_filter:
            continue

        # Skip pure companion answer-key files that have 0 extracted sources of their own.
        if is_exam and not active_non_reserved and mid in referenced_answer_mat_ids:
            continue

        # Inspect active non-reserved sources for Tier 1 readiness, disputed, and needs_check.
        non_disputed_active: list[QuestionSource] = []
        ready_pairs: list[tuple[QuestionSource, QuestionAnalysis, QuestionAnalysis | None]] = []
        needs_check_in_mat = 0
        missing_t1_in_mat = 0

        for src in active_non_reserved:
            sid = int(src.id)
            current_anas = analyses_by_source.get(sid, [])
            is_disputed = (
                str(src.dispute_state or "").strip().lower() == "disputed"
                or any(str(a.status or "").strip().lower() == "disputed" for a in current_anas)
            )
            if is_disputed:
                excluded_disputed_count += 1
                continue

            non_disputed_active.append(src)
            t1_candidates = [a for a in current_anas if a.tier == "tier1_scan"]
            t2_candidates = [a for a in current_anas if a.tier == "tier2_deep" and a.status == "ready"]
            t1 = t1_candidates[0] if t1_candidates else None
            t2 = t2_candidates[0] if t2_candidates else None

            resolved_visual_t2 = t2 is not None and str(t2.usability_level or "") != "needs_check"
            src_needs_check = str(src.usability_level or "") == "needs_check" and not resolved_visual_t2
            t1_needs_check = (
                t1 is not None
                and (str(t1.status or "") == "needs_check" or str(t1.usability_level or "") == "needs_check")
            )

            if src_needs_check or t1_needs_check:
                needs_check_in_mat += 1
                excluded_needs_check_count += 1
                continue

            if t1 is not None and str(t1.status or "") == "ready":
                ready_pairs.append((src, t1, t2))
            else:
                missing_t1_in_mat += 1

        if is_exam:
            exam_mat_ids.add(mid)
            content_status = str(mat.content_status or "extracted").strip().lower()
            exclude_reason: str | None = None
            if content_status in ("pending", "failed") or not active_non_reserved:
                exclude_reason = "unscanned"
            elif not non_disputed_active:
                exclude_reason = "needs_check"
            elif content_status == "partial":
                exclude_reason = "incomplete_scan"
            elif not ready_pairs:
                exclude_reason = "needs_check" if (needs_check_in_mat > 0 and missing_t1_in_mat == 0) else "unscanned"
            elif missing_t1_in_mat > 0:
                exclude_reason = "incomplete_scan"
            elif needs_check_in_mat > 0:
                exclude_reason = "needs_check"

            if exclude_reason is not None:
                excluded_years.append({
                    "year": mat_year,
                    "material_id": mid,
                    "title": str(mat.title or ""),
                    "reason": exclude_reason,
                })
                continue

            comparable_exam_mat_ids.add(mid)
            if mat_year is not None:
                dated_comparable_exam_mat_ids.add(mid)
                comparable_year_set.add(mat_year)

        # Build indexed items for clustering (only comparable exam materials or non-exam study materials).
        mat_folder = extract_material_folder(mat.title)
        root_dim = shared_scope_dim or (mat_folder.split("/")[0] if mat_folder else f"material:{mid}")

        for src, t1, t2 in ready_pairs:
            bucket = _source_bucket(src, material_is_exam=is_exam, material=mat)
            if bucket == "other":
                continue
            practice_mat_ids.add(mid)
            payload = t1.payload_json if isinstance(t1.payload_json, Mapping) else {}
            cap_raw = _normalize_capability_tag(t1.capability_tag)
            if not cap_raw and t2 is not None:
                cap_raw = _normalize_capability_tag(t2.capability_tag)
            if not cap_raw:
                cap_raw = "未分类考点"

            sig_raw = str(t1.structural_signature or "").strip()
            if not sig_raw and t2 is not None:
                sig_raw = str(t2.structural_signature or "").strip()
            key_cond = str(payload.get("key_condition") or "").strip()
            options = list(src.options_json) if isinstance(src.options_json, list) else []
            item_dict = {
                "stem": str(src.stem or ""),
                "shared_context": str(src.shared_context or ""),
                "options": options,
                "capability_tag": cap_raw,
                "structural_signature": sig_raw,
                "key_condition": key_cond,
            }
            pols = extract_condition_polarities(item_dict)
            eligible_items.append(
                _IndexedItem(
                    source=src,
                    material=mat,
                    tier1=t1,
                    tier2=t2,
                    bucket=bucket,
                    year=mat_year if bucket == "exam" else None,
                    stem_fingerprint=normalize_stem_fingerprint(
                        str(src.stem or ""),
                        str(src.shared_context or ""),
                        options,
                    ),
                    skeleton=structural_skeleton(str(src.stem or "")),
                    capability_tag=cap_raw,
                    capability_key=_capability_key(cap_raw),
                    structural_signature=sig_raw,
                    signature_key=_normalize_signature_key(sig_raw),
                    key_condition=key_cond,
                    polarities=pols,
                    polarity_sig=tuple(sorted(pols.items())),
                    dimension_key=root_dim,
                )
            )

    comparable_years_sorted = sorted(comparable_year_set)
    comparable_years_count = len(comparable_years_sorted)
    excluded_years.sort(key=lambda e: (e["year"] is None, e["year"] or 0, int(e["material_id"])))

    # Cluster eligible items with strict anti-false-merge guarantees.
    clusters_by_cap: dict[str, list[_PatternCluster]] = defaultdict(list)
    for item in eligible_items:
        target_cluster: _PatternCluster | None = None
        for existing in clusters_by_cap[item.capability_key]:
            if _items_can_cluster(item, existing):
                target_cluster = existing
                break
        if target_cluster is None:
            target_cluster = _PatternCluster(
                capability_tag=item.capability_tag,
                capability_key=item.capability_key,
            )
            clusters_by_cap[item.capability_key].append(target_cluster)
        target_cluster.items.append(item)

        # Deduplicate reprints/re-imports/renumbered stems per bucket.
        fp_key = item.stem_fingerprint or f"src:{int(item.source.id)}"
        if item.bucket == "exam":
            undated_key = ("exam", None, fp_key)
            if item.year is None:
                already_seen_fp = any(k[2] == fp_key for k in target_cluster.exam_dedup_keys)
                if not already_seen_fp:
                    target_cluster.exam_dedup_keys.add(undated_key)
                    target_cluster.deduped_items.append(item)
            else:
                dated_key = ("exam", item.year, fp_key)
                if undated_key in target_cluster.exam_dedup_keys:
                    # Upgrade earlier undated duplicate scan to the dated exam record without inflating count.
                    target_cluster.exam_dedup_keys.discard(undated_key)
                    target_cluster.exam_dedup_keys.add(dated_key)
                    target_cluster.deduped_items = [
                        it for it in target_cluster.deduped_items
                        if not (it.bucket == "exam" and it.year is None and (it.stem_fingerprint or f"src:{int(it.source.id)}") == fp_key)
                    ]
                    target_cluster.deduped_items.append(item)
                elif dated_key not in target_cluster.exam_dedup_keys:
                    target_cluster.exam_dedup_keys.add(dated_key)
                    target_cluster.deduped_items.append(item)
        elif item.bucket == "textbook":
            dedup_key = ("textbook", fp_key)
            if dedup_key not in target_cluster.textbook_dedup_keys:
                target_cluster.textbook_dedup_keys.add(dedup_key)
                target_cluster.deduped_items.append(item)

    all_clusters: list[_PatternCluster] = []
    for cap_clusters in clusters_by_cap.values():
        # Detect cross-cluster condition flips within the same capability tag so each
        # cluster surfaces the real observed contrast in `typical_condition_flip`.
        for i in range(len(cap_clusters)):
            for j in range(i + 1, len(cap_clusters)):
                flips = find_condition_flips(cap_clusters[i].items[0], cap_clusters[j].items[0])
                for fl in flips:
                    cap_clusters[i].flip_labels.append(fl["display_flip"])
                    cap_clusters[j].flip_labels.append(fl["display_flip"])
        for cl in cap_clusters:
            # Canonicalize display capability_tag to the most common casing/form in the cluster.
            cap_counts = Counter(it.capability_tag for it in cl.items if it.capability_tag)
            if cap_counts:
                cl.capability_tag = cap_counts.most_common(1)[0][0]
            cl.pattern_key = _make_pattern_key(cl)
            cl.typical_condition_flip = _derive_typical_condition_flip(cl)
            all_clusters.append(cl)

    # Ensure pattern_keys are strictly unique even in pathological hash collision cases.
    used_keys: dict[str, int] = {}
    for cl in all_clusters:
        base = cl.pattern_key
        if base in used_keys:
            used_keys[base] += 1
            cl.pattern_key = f"{base}_{used_keys[base]}"
        else:
            used_keys[base] = 1

    # Link active non-retracted WrongQuestions and QuizRecords strictly owned by user_id.
    if all_clusters:
        await _attach_personal_evidence(
            db,
            uid,
            all_clusters,
            mat_ids=mat_ids,
            reserved_question_ids=reserved_question_ids,
            disputed_question_ids=disputed_question_ids,
        )

    # Optional capability_tag filter (keeps scope-level comparable_years intact).
    cap_filter_norm = _capability_key(capability_tag) if capability_tag else ""
    filtered_clusters = (
        [
            cl for cl in all_clusters
            if cap_filter_norm in cl.capability_key
            or str(capability_tag or "").strip().casefold() in cl.capability_tag.casefold()
        ]
        if cap_filter_norm
        else all_clusters
    )

    # Sort deterministically: highest year coverage -> exam_count -> wrong_count -> textbook_count.
    def _cluster_sort_key(cl: _PatternCluster) -> tuple[Any, ...]:
        appeared = sorted({it.year for it in cl.deduped_items if it.bucket == "exam" and it.year in comparable_year_set})
        return (
            -len(appeared),
            -len(cl.exam_dedup_keys),
            -len(cl.wrong_question_ids),
            -len(cl.textbook_dedup_keys),
            cl.capability_tag,
            cl.pattern_key,
        )

    filtered_clusters.sort(key=_cluster_sort_key)

    patterns_out: list[dict[str, Any]] = []
    dims_with_reps: dict[str, int] = Counter()

    for cl in filtered_clusters:
        appeared_year_list = sorted({
            int(it.year)
            for it in cl.deduped_items
            if it.bucket == "exam" and it.year is not None and int(it.year) in comparable_year_set
        })
        appeared_count = len(appeared_year_list)
        coverage_label = (
            f"{appeared_count}/{comparable_years_count} 年"
            if comparable_years_count > 0
            else ""
        )
        reps = _select_representative_sources(cl, max_representatives=max_representatives)
        if reps:
            dim = cl.items[0].dimension_key if cl.items else "default"
            dims_with_reps[dim] += 1

        patterns_out.append({
            "pattern_key": cl.pattern_key,
            "capability_tag": cl.capability_tag,
            "typical_condition_flip": cl.typical_condition_flip,
            "appeared_years": appeared_count,
            "comparable_years": comparable_years_count,
            "year_coverage_label": coverage_label,
            "years": appeared_year_list,
            "exam_count": len(cl.exam_dedup_keys),
            "textbook_count": len(cl.textbook_dedup_keys),
            "wrong_count": len(cl.wrong_question_ids),
            "personal_status": _compute_personal_status(cl),
            "representative_sources": reps,
        })

    interleaving_available = any(count >= 2 for count in dims_with_reps.values())
    has_year_dimension = bool(comparable_years_count >= 1 and dated_comparable_exam_mat_ids)
    collection_mode = "dated_exams" if has_year_dimension else "practice_collection"

    result = {
        "scope_label": scope_label,
        "comparable_years": comparable_years_sorted,
        "excluded_years": excluded_years,
        "total_exam_materials": len(exam_mat_ids),
        "comparable_exam_materials": len(comparable_exam_mat_ids),
        "total_practice_materials": len(practice_mat_ids),
        "has_year_dimension": has_year_dimension,
        "collection_mode": collection_mode,
        "patterns": patterns_out,
        "interleaving_available": interleaving_available,
        "excluded_counts": {
            "disputed_sources": excluded_disputed_count,
            "inactive_sources": excluded_inactive_count,
            "needs_check_sources": excluded_needs_check_count,
        },
    }
    return result, filtered_clusters, scope_label


async def _attach_personal_evidence(
    db: AsyncSession,
    user_id: int,
    clusters: Sequence[_PatternCluster],
    *,
    mat_ids: Sequence[int],
    reserved_question_ids: set[int],
    disputed_question_ids: set[int],
) -> None:
    """Attach owned non-retracted WrongQuestions and QuizRecords to matching pattern clusters."""
    uid = int(user_id)

    # Index lookup maps from verified cluster sources.
    qid_to_clusters: dict[int, list[_PatternCluster]] = defaultdict(list)
    fp_to_clusters: dict[str, list[_PatternCluster]] = defaultdict(list)
    skel_to_clusters: dict[str, list[_PatternCluster]] = defaultdict(list)
    chapter_to_clusters: dict[int, list[_PatternCluster]] = defaultdict(list)
    cap_to_clusters: dict[str, list[_PatternCluster]] = defaultdict(list)
    all_source_qids: set[int] = set()

    # Also load chapter IDs belonging to scoped materials for chapter-based fallback linkage.
    chapter_pairs = (
        await db.execute(
            select(Chapter.id, Chapter.material_id).where(Chapter.material_id.in_(list(mat_ids)))
        )
    ).all()
    mat_to_chapters: dict[int, set[int]] = defaultdict(set)
    scoped_chapter_ids: set[int] = set()
    for ch_id, m_id in chapter_pairs:
        mat_to_chapters[int(m_id)].add(int(ch_id))
        scoped_chapter_ids.add(int(ch_id))

    for cl in clusters:
        cap_to_clusters[cl.capability_key].append(cl)
        for it in cl.items:
            if it.source.question_id is not None:
                qid = int(it.source.question_id)
                if qid not in reserved_question_ids and qid not in disputed_question_ids:
                    if cl not in qid_to_clusters[qid]:
                        qid_to_clusters[qid].append(cl)
                    all_source_qids.add(qid)
            if it.stem_fingerprint and cl not in fp_to_clusters[it.stem_fingerprint]:
                fp_to_clusters[it.stem_fingerprint].append(cl)
            if it.skeleton and cl not in skel_to_clusters[it.skeleton]:
                skel_to_clusters[it.skeleton].append(cl)
            if it.source.chapter_id is not None:
                cid = int(it.source.chapter_id)
                if cl not in chapter_to_clusters[cid]:
                    chapter_to_clusters[cid].append(cl)
            else:
                for cid in mat_to_chapters.get(int(it.material.id), ()):
                    if cl not in chapter_to_clusters[cid]:
                        chapter_to_clusters[cid].append(cl)

    # Load active non-retracted WrongQuestions joined with owned Question rows.
    wq_rows = (
        await db.execute(
            select(WrongQuestion, Question)
            .join(Question, Question.id == WrongQuestion.question_id)
            .where(
                WrongQuestion.user_id == uid,
                Question.user_id == uid,
                WrongQuestion.retracted_at.is_(None),
            )
            .order_by(WrongQuestion.id.asc())
        )
    ).all()

    matched_qids_to_clusters: dict[int, list[_PatternCluster]] = defaultdict(list)
    for qid, cl_list in qid_to_clusters.items():
        matched_qids_to_clusters[qid].extend(cl_list)

    for wq, q in wq_rows:
        qid = int(q.id)
        if qid in reserved_question_ids or qid in disputed_question_ids:
            continue

        targets: list[_PatternCluster] = []

        # Priority 1: direct question_id linkage on QuestionSource.
        if qid in qid_to_clusters:
            targets = list(qid_to_clusters[qid])
        else:
            q_content = str(q.content or "")
            q_options = list(q.options) if isinstance(q.options, list) else []
            q_fp = normalize_stem_fingerprint(q_content, "", q_options)
            q_fp_stem_only = normalize_stem_fingerprint(q_content)
            q_skel = structural_skeleton(q_content)
            q_probe = {
                "stem": q_content,
                "capability_tag": str(wq.knowledge_point or ""),
                "key_condition": str(wq.tags or ""),
            }

            # Priority 2: exact stem fingerprint match (respecting condition polarity!).
            fp_hits = fp_to_clusters.get(q_fp) or fp_to_clusters.get(q_fp_stem_only) or []
            if fp_hits:
                targets = [cl for cl in fp_hits if not find_condition_flips(q_probe, cl.items[0])]

            # Priority 3: structural skeleton match with zero condition flip.
            if not targets and q_skel and q_skel in skel_to_clusters:
                targets = [
                    cl for cl in skel_to_clusters[q_skel]
                    if not find_condition_flips(q_probe, cl.items[0])
                ]

            # Priority 4: chapter + knowledge_point / tags match (within scoped chapters only).
            if not targets and q.chapter_id is not None and int(q.chapter_id) in scoped_chapter_ids:
                ch_clusters = chapter_to_clusters.get(int(q.chapter_id), [])
                kp_key = _capability_key(wq.knowledge_point)
                tag_keys = {
                    _capability_key(tok)
                    for tok in re.split(r"[,，;；/、]+", str(wq.tags or ""))
                    if _capability_key(tok)
                }
                if kp_key or tag_keys:
                    for cl in ch_clusters:
                        cap_hit = (
                            (kp_key and (kp_key == cl.capability_key or kp_key in cl.capability_key or cl.capability_key in kp_key))
                            or any(tk == cl.capability_key or tk in cl.capability_key for tk in tag_keys)
                        )
                        if cap_hit and not find_condition_flips(q_probe, cl.items[0]):
                            targets.append(cl)
                elif len(ch_clusters) == 1 and not find_condition_flips(q_probe, ch_clusters[0].items[0]):
                    targets.append(ch_clusters[0])

        for cl in targets:
            wid = int(wq.id)
            if wid not in cl.wrong_question_ids:
                cl.wrong_question_ids.add(wid)
                cl.wrong_rows.append(wq)
            if cl not in matched_qids_to_clusters[qid]:
                matched_qids_to_clusters[qid].append(cl)

    # Load owned QuizRecords for all linked question_ids to determine steady vs needs_attention.
    query_qids = (all_source_qids | set(matched_qids_to_clusters.keys())) - reserved_question_ids - disputed_question_ids
    if query_qids:
        qr_rows = list(
            (
                await db.scalars(
                    select(QuizRecord)
                    .join(Question, Question.id == QuizRecord.question_id)
                    .where(
                        Question.user_id == uid,
                        QuizRecord.question_id.in_(list(query_qids)),
                    )
                    .order_by(QuizRecord.created_at.asc(), QuizRecord.id.asc())
                )
            ).all()
        )
        for rec in qr_rows:
            for cl in matched_qids_to_clusters.get(int(rec.question_id), ()):
                cl.quiz_records.append(rec)


async def build_exam_pattern_map(
    db: AsyncSession,
    user_id: int,
    *,
    folder_path: str | None = None,
    material_ids: Sequence[int] | None = None,
    subject: str | None = None,
    years: Sequence[int] | None = None,
    capability_tag: str | None = None,
    max_representatives: int = 5,
) -> dict[str, Any]:
    """Build cross-exam pattern map with honest multi-year coverage and strict B01 isolation."""
    result, _clusters, _scope_label = await _build_exam_pattern_map_internal(
        db,
        user_id,
        folder_path=folder_path,
        material_ids=material_ids,
        subject=subject,
        years=years,
        capability_tag=capability_tag,
        max_representatives=max_representatives,
    )
    return result


def _collect_forbidden_method_aliases(cluster: _PatternCluster) -> list[str]:
    """Collect method/pattern names to strip during interleaving without erasing problem conditions."""
    aliases: list[str] = []
    seen: set[str] = set()

    def _add(term: str) -> None:
        clean = str(term or "").strip()
        if len(clean) >= 2 and clean.casefold() not in seen:
            seen.add(clean.casefold())
            aliases.append(clean)

    _add(cluster.capability_tag)
    _add(cluster.pattern_key)
    for part in _METHOD_TERM_SPLIT_RE.split(cluster.capability_tag):
        if len(part.strip()) >= 2:
            _add(part.strip())

    for it in cluster.items:
        for text in (it.structural_signature, it.capability_tag):
            for pat in _EXPLICIT_METHOD_PATTERNS:
                for m in pat.finditer(text):
                    _add(m.group(0))
    return aliases


async def plan_pattern_interleaving_practice(
    db: AsyncSession,
    user_id: int,
    *,
    folder_path: str | None = None,
    material_ids: Sequence[int] | None = None,
    subject: str | None = None,
    years: Sequence[int] | None = None,
    pattern_keys: Sequence[str] | None = None,
    max_items_per_pattern: int = 2,
    max_total_items: int = 6,
    same_dimension: bool = True,
    user_requested: bool = False,
    foundation_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan mixed confusable interleaving discrimination drill across >= 2 adjacent patterns.

    - Strictly excludes ``reserved``, ``disputed``, and ``inactive`` sources and foreign users.
    - Reuses ``cross_domain_transfer_service.select_interleaving_discrimination`` so beginners
      without preliminary mastery (when not explicitly requesting a mix) receive separate
      worked examples first, while ready or explicitly-requesting learners receive interleaved
      prompts with method/pattern names hidden (``hide_method_names=True``).
    """
    pattern_map, clusters, scope_label = await _build_exam_pattern_map_internal(
        db,
        user_id,
        folder_path=folder_path,
        material_ids=material_ids,
        subject=subject,
        years=years,
        max_representatives=max(max_items_per_pattern, 4),
    )

    selected_clusters = list(clusters)
    if pattern_keys:
        wanted = [str(k).strip() for k in pattern_keys if str(k).strip()]
        by_key = {cl.pattern_key: cl for cl in clusters}
        selected_clusters = [by_key[k] for k in wanted if k in by_key]

    # Only keep clusters with usable non-reserved deduped sources.
    selected_clusters = [cl for cl in selected_clusters if cl.deduped_items]

    if len(selected_clusters) < 2:
        return {
            "scope_label": scope_label,
            "mode": "insufficient_patterns",
            "interleaving_allowed": False,
            "hide_method_names": False,
            "discrimination_dimension": None,
            "selected_pattern_keys": [cl.pattern_key for cl in selected_clusters],
            "missing_foundation_methods": [],
            "worked_examples": [],
            "prompts": [],
            "grants_mastery": False,
            "reason": "need_at_least_two_patterns",
        }

    # Build method specs and source lookup for select_interleaving_discrimination.
    per_pattern_limit = max(1, int(max_items_per_pattern))
    source_meta_by_prompt_id: dict[str, dict[str, Any]] = {}
    cluster_by_key: dict[str, _PatternCluster] = {cl.pattern_key: cl for cl in selected_clusters}

    # Mark condition-flip siblings within the same capability tag as mutually confusable
    # so select_interleaving_discrimination prioritizes the highest-value boundary contrast.
    confusable_map: dict[str, list[str]] = defaultdict(list)
    for i in range(len(selected_clusters)):
        for j in range(i + 1, len(selected_clusters)):
            cl_a, cl_b = selected_clusters[i], selected_clusters[j]
            if cl_a.capability_key == cl_b.capability_key or find_condition_flips(cl_a.items[0], cl_b.items[0]):
                confusable_map[cl_a.pattern_key].append(cl_b.pattern_key)
                confusable_map[cl_b.pattern_key].append(cl_a.pattern_key)

    methods: list[dict[str, Any]] = []
    foundations: dict[str, Any] = {}
    all_forbidden_terms: list[str] = []

    for cl in selected_clusters:
        aliases = _collect_forbidden_method_aliases(cl)
        all_forbidden_terms.extend(aliases)

        ordered_items = sorted(
            cl.deduped_items,
            key=lambda it: (
                0 if it.bucket == "exam" else 1,
                0 if bool(it.tier1.novel_vs_sibling) else 1,
                -(it.year if it.year is not None else -1),
                int(it.source.id),
            ),
        )[:per_pattern_limit]

        prompts_payload: list[dict[str, Any]] = []
        for it in ordered_items:
            prompt_id = f"src:{int(it.source.id)}"
            full_text = (
                f"{str(it.source.shared_context).strip()}\n{str(it.source.stem).strip()}"
                if str(it.source.shared_context or "").strip()
                else str(it.source.stem or "").strip()
            )
            prompts_payload.append({
                "prompt_id": prompt_id,
                "text": full_text,
                "boundary_note": cl.typical_condition_flip,
            })
            source_meta_by_prompt_id[prompt_id] = {
                "question_source_id": int(it.source.id),
                "material_id": int(it.material.id),
                "material_title": str(it.material.title or ""),
                "year": it.year,
                "item_no": str(it.source.item_no or ""),
                "locator": str(it.source.locator or ""),
                "page_no": int(it.source.page_no) if it.source.page_no is not None else None,
                "pattern_key": cl.pattern_key,
            }

        dim = cl.items[0].dimension_key if cl.items else (scope_label or "shared_dimension")
        methods.append({
            "method_id": cl.pattern_key,
            "name": cl.capability_tag,
            "aliases": aliases,
            "discrimination_dimension": dim,
            "subject": dim,
            "confusable_with": confusable_map.get(cl.pattern_key, []),
            "worked_example": _make_stem_preview(ordered_items[0].source.stem, ordered_items[0].source.shared_context),
            "selection_boundary": cl.typical_condition_flip,
            "prompts": prompts_payload,
        })

        status = _compute_personal_status(cl)
        if user_requested:
            foundations[cl.pattern_key] = {
                "has_foundation": True,
                "user_requested_mix": True,
                "wrong_method_selected": status == "needs_attention",
            }
        else:
            has_preliminary = status == "steady" or (
                len(cl.quiz_records) >= 1 and any(r.is_correct is True for r in cl.quiz_records)
            )
            foundations[cl.pattern_key] = {
                "has_foundation": has_preliminary,
                "attempt_count": len(cl.quiz_records),
                "wrong_method_selected": status == "needs_attention",
            }

    if foundation_overrides:
        for k, v in foundation_overrides.items():
            foundations[str(k)] = v

    plan = select_interleaving_discrimination(
        methods,
        learner_foundations=foundations,
        same_dimension=same_dimension,
    )

    # Enrich interleaved prompts with traceable non-reserved source metadata while guaranteeing
    # learner-facing fields hide all method/pattern names and never disclose expected_pattern_key.
    enriched_prompts: list[dict[str, Any]] = []
    if plan.get("interleaving_allowed"):
        selected_ids = list(plan.get("selected_method_ids") or [])
        extra_forbidden = list(all_forbidden_terms)
        for mid in selected_ids:
            cl = cluster_by_key.get(str(mid))
            if cl is not None:
                extra_forbidden.extend(_collect_forbidden_method_aliases(cl))

        for raw_prompt in list(plan.get("prompts") or [])[: max(1, int(max_total_items))]:
            pid = str(raw_prompt.get("prompt_id") or "")
            meta = source_meta_by_prompt_id.get(pid, {})
            sanitized_text = _redact_method_names(
                str(raw_prompt.get("prompt_text") or ""),
                extra_forbidden,
            )
            instruction = str(
                raw_prompt.get("task_instruction")
                or "请先判断本题应选用哪种方法，并说明选择依据与适用边界（不提示方法名）。"
            )
            visible_prompt = {
                "prompt_id": pid,
                "prompt_text": sanitized_text,
                "task_instruction": instruction,
                "method_name_hidden": True,
                "answer_category_disclosed": False,
                "question_source_id": meta.get("question_source_id"),
                "material_id": meta.get("material_id"),
                "year": meta.get("year"),
                "item_no": meta.get("item_no", ""),
                "locator": meta.get("locator", ""),
                "page_no": meta.get("page_no"),
            }
            enriched_prompts.append({
                **visible_prompt,
                "material_title": _redact_method_names(str(meta.get("material_title") or ""), extra_forbidden),
                "requires_selection_rationale": True,
                "requires_boundary_explanation": True,
                "expected_method_key": raw_prompt.get("expected_method_key"),
                "expected_pattern_key": meta.get("pattern_key") or raw_prompt.get("expected_method_key"),
                "visible_prompt": visible_prompt,
            })

    return {
        **plan,
        "scope_label": scope_label,
        "selected_pattern_keys": list(plan.get("selected_method_ids") or []),
        "prompts": enriched_prompts,
        "comparable_years": pattern_map["comparable_years"],
    }
