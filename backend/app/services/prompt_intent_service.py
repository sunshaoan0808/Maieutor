"""Auto-activate user-configured Settings PromptTemplates inside main Coach chat.

Users can configure specialized teaching prompts in Settings (feynman, socratic,
quiz, review, error, summary, explain, distracted_care, okr), yet main Coach
conversations always run in unified `normal`/`coach` mode without isolated mode
pages or manual mode buttons.

This service bridges that gap seamlessly:
1. Detects natural learner intent from the current message (both Chinese & English).
2. Preserves multi-turn continuity for interactive flows (e.g., Turn 1 "我想用费曼
   学习法" -> Coach asks which topic -> Turn 2 user teaches back without repeating
   the word "费曼").
3. Fetches the user's custom `PromptTemplate` rows from the database (falling back
   to `DEFAULT_PROMPTS`) in a single query, strips offline batch placeholders such
   as `{user_explanation}`, and appends crisp live-dialogue instructions to the
   Coach system prompt.
"""
from __future__ import annotations

import re
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatMessage
from app.models.prompt_template import MODE_KEYS, PromptTemplate
from app.services.learning_intent import TurnIntent, negated_at, parse_turn_constraints
from app.routers.prompt_templates import DEFAULT_PROMPTS

# Modes that naturally continue across adjacent user turns unless exited or switched.
INTERACTIVE_CONTINUITY_MODES = frozenset({"feynman", "socratic", "quiz", "summary"})

# Map explicit `/skill` IDs to corresponding Settings PromptTemplate keys so a
# user's customized Settings template is still respected when invoking a skill.
SKILL_TO_PROMPT_MODE: dict[str, str] = {
    "feynman": "feynman",
    "review": "review",
    "plan": "okr",
    "roadmap": "okr",
}

# Explicit learner cues asking to exit an ongoing interactive method.
_EXIT_INTERACTIVE_CUES: tuple[str, ...] = (
    "结束费曼",
    "不用费曼",
    "停止费曼",
    "退出费曼",
    "结束苏格拉底",
    "不用苏格拉底",
    "别追问了",
    "不要追问",
    "别反问了",
    "不要反问",
    "不测了",
    "不出题了",
    "结束测验",
    "结束出题",
    "换个话题",
    "stop feynman",
    "exit feynman",
    "stop socratic",
    "stop quizzing",
)

# Ordered by pedagogical specificity. `explain` is checked last and only added
# when fewer than 2 higher-specificity modes matched.
_MODE_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "feynman",
        (
            "用费曼",
            "开始费曼",
            "use feynman",
            "我讲给你听",
            "我来讲给你听",
            "讲给你听",
            "我来复述",
            "复述给你",
            "用我的话讲",
            "用自己的话讲",
            "以教代学",
            "你来听我讲",
            "听我讲",
            "听我解释",
            "考考我讲得对不对",
            "看看我讲得对不对",
            "teach back",
            "explain it back",
            "let me explain",
        ),
    ),
    (
        "socratic",
        (
            "用苏格拉底",
            "开始苏格拉底",
            "use socratic",
            "反问我",
            "用提问引导",
            "通过提问引导",
            "启发式提问",
            "别直接告诉我答案",
            "不要直接告诉我答案",
            "别直接给答案",
            "不要直接给答案",
            "一步步引导我思考",
            "引导我推导",
            "追问我",
            "don't give me the answer",
            "guide me with questions",
        ),
    ),
    (
        "quiz",
        (
            "出题",
            "考考我",
            "考我",
            "测测我",
            "测一测",
            "自测",
            "抽查我",
            "来几道题",
            "来道题",
            "主动回忆题",
            "随堂测",
            "出几道题",
            "给我出几道",
            "quiz me",
            "test me",
            "recall questions",
            "practice questions",
        ),
    ),
    (
        "error",
        (
            "错题分析",
            "分析错题",
            "错因分析",
            "分析错因",
            "为什么总错",
            "为什么老错",
            "这道题我错在哪",
            "我错在哪",
            "帮我复盘错题",
            "error analysis",
            "mistake analysis",
            "why did i get this wrong",
        ),
    ),
    (
        "summary",
        (
            "每日复盘",
            "今日复盘",
            "复盘一下今天",
            "总结一下今天",
            "总结今天",
            "今天学了什么",
            "学习总结",
            "帮我复盘",
            "复盘今天",
            "daily review",
            "daily recap",
            "summarize today",
            "recap what i learned",
        ),
    ),
    (
        "review",
        (
            "带我复习",
            "复习一下",
            "帮我复习",
            "复习之前",
            "回忆一下之前",
            "间隔复习",
            "抽背",
            "帮我巩固",
            "help me review",
            "review what we learned",
        ),
    ),
    (
        "okr",
        (
            "排学习计划",
            "排个学习计划",
            "排个计划",
            "学习计划",
            "学习方案",
            "定一个学习方案",
            "制定计划",
            "制定学习目标",
            "okr",
            "拆解目标",
            "目标拆解",
            "study plan",
            "learning plan",
            "break down my goal",
        ),
    ),
    (
        "distracted_care",
        (
            "学不进去",
            "好累啊",
            "太累了",
            "一直走神",
            "总是走神",
            "注意力不集中",
            "心态崩了",
            "不想学了",
            "完全没动力",
            "很焦虑",
            "太难了想放弃",
            "burnt out",
            "burned out",
            "can't focus",
            "feeling overwhelmed",
        ),
    ),
    (
        "explain",
        (
            "大白话",
            "通俗讲",
            "通俗解释",
            "通俗一点",
            "用例子讲",
            "举个例子讲",
            "没听懂",
            "看不懂",
            "帮我解释",
            "帮我精讲",
            "看图精讲",
            "是什么原理",
            "怎么理解",
            "explain simply",
            "explain like",
            "eli5",
            "help me understand",
        ),
    ),
)

_PLACEHOLDER_ONLY_RE = re.compile(r"^\s*\{[a-zA-Z0-9_]+\}\s*$")
_INLINE_PLACEHOLDER_LINE_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")
_LABEL_HEADER_RE = re.compile(r"^[^。\n]{1,24}[：:]\s*$")


def _normalize(text: str | None) -> str:
    return (text or "").strip().lower()


def _exits_method(turn: TurnIntent) -> bool:
    return (turn.no_quiz or turn.intent == 'stop' or turn.is_translation_or_quote
            or any(cue in turn.cleaned_text.casefold() for cue in _EXIT_INTERACTIVE_CUES))


_THIRD_PARTY_DISTRACTED_RE = re.compile(
    r'(?:作者|文章|小说|书中|主角|人物|角色|论文|患者|儿童|孩子|为什么人会|人类|神经机制|心理学|医学上|什么是|什么叫)',
    re.I,
)
_SPEAKER_SELF_CUE_RE = re.compile(r'(?:^|[，,。；;\s])(?:我|自己|最近|今天|现在|总是|一直|好累|太累|学不进去|不想学|心态崩|\bi\b|\bmy\b)', re.I)


def _is_concept_inquiry_for_cue(text_lower: str, mode_key: str, cue: str, idx: int) -> bool:
    """Avoid activating workflow templates when the user is asking about a concept itself."""
    before = text_lower[max(0, idx - 14):idx]
    after = text_lower[idx + len(cue):idx + len(cue) + 18]
    if re.search(r'(?:什么是|什么叫|解释一下|讲讲|介绍一下|了解|学习|分析一下|what is|define)\s*$', before):
        return True
    if re.match(r'^\s*(?:是什么|什么意思|怎么(?:制定|写|做|用|算|分析)才|的原理|法|概念|理论|机制)', after):
        return True
    if mode_key == 'quiz' and re.search(r'(?:为什么|为何|怎么|干嘛|居然|竟然)[^，,。！？?\n]{0,8}$', before):
        return True
    if mode_key == 'distracted_care':
        if _THIRD_PARTY_DISTRACTED_RE.search(text_lower) and not _SPEAKER_SELF_CUE_RE.search(before):
            return True
    return False


def _match_single_message(text_lower: str, *, max_modes: int = 2) -> list[str]:
    if not text_lower:
        return []
    matched: list[str] = []
    for mode_key, cues in _MODE_PATTERNS:
        if mode_key == "explain" and matched:
            # Keep `explain` as a focused fallback rather than crowding out
            # explicit methods such as `feynman`, `socratic`, `quiz`, or `okr`.
            continue
        if any(
            (idx := text_lower.find(cue)) >= 0
            and not negated_at(text_lower, idx)
            and not _is_concept_inquiry_for_cue(text_lower, mode_key, cue, idx)
            for cue in cues
        ):
            matched.append(mode_key)
            if len(matched) >= max_modes:
                break
    return matched


def detect_implicit_prompt_modes(
    message: str,
    *,
    recent_user_messages: Sequence[str] | None = None,
    explicit_skill_id: str | None = None,
    max_modes: int = 2,
    constraints: TurnIntent | None = None,
) -> list[str]:
    """Detect which Settings prompt templates should auto-activate for this turn."""
    turn = constraints or parse_turn_constraints(message)
    text_lower = _normalize(turn.cleaned_text)
    if not text_lower:
        return []

    # Use the same speaker-only constraints for activation and carry-over.
    # A declined quiz cannot become an invitation on the following turn.
    exiting = _exits_method(turn)
    matched = _match_single_message(text_lower, max_modes=max_modes)
    if exiting:
        matched = [m for m in matched if m not in INTERACTIVE_CONTINUITY_MODES]

    # Multi-turn continuity: if this turn doesn't switch modes or exit, carry
    # forward an interactive mode initiated in the immediately preceding 1-2 turns.
    if not matched and not exiting and recent_user_messages:
        for prev in recent_user_messages:
            prior = parse_turn_constraints(prev)
            prev_lower = _normalize(prior.cleaned_text)
            if not prev_lower or _exits_method(prior):
                break
            prev_modes = _match_single_message(prev_lower, max_modes=max_modes)
            carry = [m for m in prev_modes if m in INTERACTIVE_CONTINUITY_MODES]
            if carry:
                matched = carry[:1]
                break

    # If an explicit /skill is running and corresponds to a Settings template,
    # include that mode key here; caller decides whether to inject (custom only
    # when explicit_skill_id already supplies the built-in instructions).
    if explicit_skill_id and explicit_skill_id in SKILL_TO_PROMPT_MODE:
        mapped = SKILL_TO_PROMPT_MODE[explicit_skill_id]
        if mapped not in matched and len(matched) < max_modes:
            matched.append(mapped)

    return matched


def sanitize_template_for_live_chat(raw_prompt: str) -> str:
    """Strip offline `{placeholder}` input blocks so templates work cleanly in live chat."""
    lines = (raw_prompt or "").splitlines()
    kept: list[str] = []
    for raw_line in lines:
        stripped = raw_line.strip()
        if _PLACEHOLDER_ONLY_RE.match(stripped):
            # Drop the preceding single-line label such as "知识点原文：" / "用户的解释："
            if kept and _LABEL_HEADER_RE.match(kept[-1].strip()):
                kept.pop()
            continue
        if _INLINE_PLACEHOLDER_LINE_RE.search(stripped):
            # Remove offline instruction lines like "请生成 {num_questions} 道题目。"
            continue
        kept.append(raw_line)

    cleaned = "\n".join(kept)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


async def _recent_user_turns(
    db: AsyncSession,
    *,
    conversation_id: int | None,
    current_message: str,
    limit: int = 2,
) -> list[str]:
    if not conversation_id:
        return []
    result = await db.execute(
        select(ChatMessage.content)
        .where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.role == "user",
        )
        .order_by(ChatMessage.id.desc())
        .limit(limit + 1)
    )
    rows = [str(row[0] or "") for row in result.all()]
    # If the current message was already persisted before prompt assembly, skip it once.
    cur_norm = _normalize(current_message)
    if rows and _normalize(rows[0]) == cur_norm:
        rows = rows[1:]
    return rows[:limit]


async def build_auto_activated_prompt_appendix(
    db: AsyncSession,
    *,
    user_id: int,
    message: str,
    chat_mode: str = "normal",
    conversation_id: int | None = None,
    explicit_skill_id: str | None = None,
    constraints: TurnIntent | None = None,
) -> tuple[str, list[str]]:
    """Resolve and format Settings prompt templates to inject into main Coach chat.

    Returns `(appendix_text, activated_mode_keys)`.
    """
    if chat_mode not in ("normal", "coach"):
        return "", []

    recent_turns = await _recent_user_turns(
        db,
        conversation_id=conversation_id,
        current_message=message,
        limit=2,
    )
    candidate_modes = detect_implicit_prompt_modes(
        message,
        recent_user_messages=recent_turns,
        explicit_skill_id=explicit_skill_id,
        constraints=constraints,
    )
    if not candidate_modes:
        return "", []

    # Single batched lookup for any user-customized templates in Settings.
    result = await db.execute(
        select(PromptTemplate).where(
            PromptTemplate.user_id == user_id,
            PromptTemplate.mode_key.in_(candidate_modes),
        )
    )
    custom_map = {
        str(row.mode_key): str(row.content)
        for row in result.scalars().all()
        if str(row.content or "").strip()
    }

    skill_mapped_mode = SKILL_TO_PROMPT_MODE.get(explicit_skill_id or "")
    sections: list[str] = []
    activated: list[str] = []

    for mode_key in candidate_modes:
        is_custom = mode_key in custom_map
        # Avoid duplicating built-in instructions when the matching explicit /skill
        # is already active unless the user explicitly customized this template in Settings.
        if skill_mapped_mode == mode_key and not is_custom:
            continue

        raw_template = custom_map.get(mode_key) or DEFAULT_PROMPTS.get(mode_key, "")
        cleaned = sanitize_template_for_live_chat(raw_template)
        if not cleaned:
            continue

        label = MODE_KEYS.get(mode_key, mode_key)
        source_tag = "用户自定义模板" if is_custom else "系统内置模板"
        sections.append(
            f"【可选「{label}」方法指导（{source_tag} · 可在设置中调整）】\n"
            "仅在学员确实想用这种方法时参考；讨论方法或人物、已改口、与本轮要求冲突时忽略。\n"
            f"{cleaned}"
        )
        activated.append(mode_key)

    if not sections:
        return "", []

    return "\n\n" + "\n\n".join(sections), activated
