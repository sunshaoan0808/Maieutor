"""Zero-Jargon Coach Behavior & Focus Endurance Bridge.

Folds two read-only evidence sources into ONE compact, spoiler-free, zero-jargon
prompt block for the main Coach:
1. ``p1_behavior_coach_service.build_p1_behavior_summary`` (graduated support
   stage, 14-day cross-task concrete habit observations, and retired habits).
2. ``focus_endurance_service.load_focus_endurance_summary`` (observable focus
   endurance progression and active-rest rhythm cues).

Hard invariants:
- Returns ``""`` immediately when ``teaching_move`` is in
  ``("independent_check", "independent_evidence_check", "pause")`` (0 DB reads,
  0 spoilers, 0 distractions).
- Never emits internal strategy jargon (``L1``-``L5``, ``五级支架``,
  ``explicit_prompt``, ``light_cue``, ``demo``, ``delayed_verify``,
  ``p1_behavior_coach``, etc.) or personality labels.
- Graceful fail-open: missing tables, sparse data, or failure in either loader
  yields clean partial or empty output without ever breaking chat.
- Respects a strict character budget (default 900 chars).
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import logging
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.focus_endurance_service import (
    FOCUS_PERSONALITY_LABEL_RE,
    format_focus_endurance_for_coach,
    load_focus_endurance_summary,
)
from app.services.p1_behavior_coach_service import (
    BANNED_PERSONALITY_LABEL_RE,
    DEFAULT_DISCIPLINE_SCOPE,
    DEFAULT_SKILL_KEY,
    build_p1_behavior_summary,
)

logger = logging.getLogger(__name__)

SUPPRESSED_TEACHING_MOVES: frozenset[str] = frozenset(
    {"independent_check", "independent_evidence_check", "pause"}
)

MAX_BRIDGE_PROMPT_CHARS = 900

# Forbidden internal jargon & policy enum identifiers that must never appear in output.
FORBIDDEN_BRIDGE_JARGON_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])L[1-5](?![A-Za-z0-9_])|"
    r"五级支架|支架等级|渐隐支架|支架状态|支架|"
    r"\b(?:explicit_prompt|light_cue|delayed_verify|independent_try|"
    r"p1_behavior_coach|scaffold_hint|proactive_suggestion|scaffold|"
    r"demo|teaching_move|independent_check|independent_evidence_check|"
    r"answer_directly|worked_example|hint_exposure|fade_support|"
    r"spaced_transfer|active_recall|exploratory_discussion)\b)",
    re.IGNORECASE,
)

_SNAKE_INTERNAL_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")


def is_suppressed_teaching_move(teaching_move: str | None) -> bool:
    """Return True when the turn forbids any behavior/focus prompt injection."""
    normalized = str(teaching_move or "").strip().lower()
    return normalized in SUPPRESSED_TEACHING_MOVES


def _contains_forbidden_tokens(text: str) -> bool:
    return bool(
        FORBIDDEN_BRIDGE_JARGON_RE.search(text)
        or BANNED_PERSONALITY_LABEL_RE.search(text)
        or FOCUS_PERSONALITY_LABEL_RE.search(text)
    )


def _sanitize_plain_text(text: str | None, *, max_len: int = 180) -> str:
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    if not raw:
        return ""
    if _contains_forbidden_tokens(raw):
        return ""
    if len(raw) <= max_len:
        return raw
    return raw[: max_len - 1].rstrip() + "…"


def _humanize_habit_label(
    skill_key: str | None,
    skill_label: str | None,
    *,
    is_en: bool,
) -> str:
    key = str(skill_key or "").strip()
    if key == DEFAULT_SKILL_KEY or not key:
        return "checking key conditions before answering" if is_en else "作答前核对关键条件"

    label = str(skill_label or "").strip()
    if label and not _SNAKE_INTERNAL_RE.match(label) and not _contains_forbidden_tokens(label):
        return label[:40]

    if not _SNAKE_INTERNAL_RE.match(key) and not _contains_forbidden_tokens(key):
        return key[:40]

    return "this study habit" if is_en else "当前核对习惯"


def _has_active_scaffold_signal(
    scaffold_hint: Mapping[str, Any] | None,
    *,
    proactive_eligible: bool,
) -> bool:
    if not isinstance(scaffold_hint, Mapping) or not scaffold_hint:
        return False
    level = str(scaffold_hint.get("level") or "").strip().lower()
    if not level:
        return False
    if bool(scaffold_hint.get("routine_reminders_paused")):
        return True
    if level != "demo":
        return True
    if proactive_eligible:
        return True
    if bool(scaffold_hint.get("regressed")):
        return True
    trace = scaffold_hint.get("trace")
    if isinstance(trace, (list, tuple)) and len(trace) > 0:
        return True
    counts = (
        int(scaffold_hint.get("assisted_count") or 0)
        + int(scaffold_hint.get("independent_pass_count") or 0)
        + int(scaffold_hint.get("help_requests_count") or 0)
    )
    return counts > 0


def _has_verified_delayed_transfer(
    scaffold_hint: Mapping[str, Any],
    retest_status: Mapping[str, Any] | None,
) -> bool:
    pause_reason = str(scaffold_hint.get("pause_reason") or "").strip().lower()
    if pause_reason == "mastered_delayed_cross_task":
        return True
    delayed_passes = int(scaffold_hint.get("consecutive_delayed_passes") or 0)
    delayed_tasks = int(scaffold_hint.get("delayed_pass_distinct_tasks") or 0)
    if delayed_passes >= 2 and delayed_tasks >= 2:
        return True
    joint = (retest_status or {}).get("joint_seven_day_novel_transfer")
    if isinstance(joint, Mapping) and int(joint.get("joint_pass_count") or 0) > 0:
        return True
    return False


def _translate_scaffold_guidance(
    scaffold_hint: Mapping[str, Any],
    *,
    habit_label: str,
    retest_status: Mapping[str, Any] | None,
    is_en: bool,
) -> str:
    level = str(scaffold_hint.get("level") or "").strip().lower()
    paused = bool(scaffold_hint.get("routine_reminders_paused"))
    pause_reason = str(scaffold_hint.get("pause_reason") or "").strip().lower()
    verified_delayed = _has_verified_delayed_transfer(scaffold_hint, retest_status)

    if paused:
        if pause_reason == "mastered_delayed_cross_task" or verified_delayed:
            if is_en:
                return (
                    f"Routine reminders for '{habit_label}' are retired: stay silent on this habit "
                    "unless the learner asks; when relevant, you may briefly acknowledge their "
                    "verified delayed independent transfer without adding extra drills."
                )
            return (
                f"「{habit_label}」的常规提醒已收起：除非学习者主动求助，否则保持静默、不再主动提醒；"
                "仅在问及或复盘时，可基于已核验的跨任务延时独立通过记录简短肯定其已能稳定独立完成。"
            )
        if is_en:
            return (
                f"The learner paused routine reminders for '{habit_label}': stay silent on this "
                "habit unless they explicitly ask for help."
            )
        return (
            f"学习者已暂停「{habit_label}」的常规提醒：保持静默、不主动提起或催促，"
            "仅在其明确求助时按需协助。"
        )

    if level == "demo":
        if is_en:
            return (
                f"For '{habit_label}', walk through one brief step showing how to spot the key "
                "condition that changes the answer before handing over; guided work never counts "
                "as independent mastery."
            )
        return (
            f"围绕「{habit_label}」当前先给一步简明带动：讲题时先标出能改变结论的关键条件再交由学习者跟做；"
            "有带动或提示下的答对绝不计作独立掌握。"
        )

    if level == "explicit_prompt":
        if is_en:
            return (
                f"For '{habit_label}', give one clear sentence reminding the learner to check the "
                "key condition before answering, without walking through the full solution; "
                "prompted success does not count as independent mastery."
            )
        return (
            f"围绕「{habit_label}」当前只需一句明确提醒（落笔前先核对最易改变结论的前提条件），"
            "不再代为拆解全过程；有提醒下的答对仍不算独立掌握。"
        )

    if level == "light_cue":
        if is_en:
            return (
                f"For '{habit_label}', fade down to a brief 2-4 word cue (such as 'check key "
                "conditions') only if needed; avoid long reminders and never claim independent "
                "mastery when cued."
            )
        return (
            f"围绕「{habit_label}」当前已退至极轻提示：确有必要时最多只用四字短语轻点（如“先核条件”），"
            "绝不展开长段提醒；有轻点提示时仍不宣称独立掌握。"
        )

    if level == "independent_try":
        if is_en:
            return (
                f"For '{habit_label}', stay silent unless the learner asks for help so they can "
                "try on their own; acknowledge stable independence only after verified delayed "
                "cross-task transfer without cues."
            )
        return (
            f"围绕「{habit_label}」当前进入独立尝试期：除非学习者主动求助，否则对该习惯保持静默、不主动提示；"
            "仅在完成无提示延时跨任务核验后，才可确认已稳定独立。"
        )

    if level == "delayed_verify":
        if verified_delayed:
            if is_en:
                return (
                    f"Verified delayed independent transfer exists for '{habit_label}': stay "
                    "silent in routine turns and acknowledge independence factually only when "
                    "asked or reviewing."
                )
            return (
                f"「{habit_label}」已有无提示延时独立迁移核验记录：日常对话保持静默不主动提醒，"
                "仅在学习者问及或复盘时如实肯定其已能稳定独立完成。"
            )
        if is_en:
            return (
                f"'{habit_label}' is awaiting delayed independent verification: stay silent "
                "unless asked, and wait for verified delayed transfer before confirming full "
                "independence."
            )
        return (
            f"「{habit_label}」正等待延时独立核验：默认保持静默、不主动提示；"
            "在未完成无提示延时跨任务核验前，不提前宣称已彻底稳固。"
        )

    return ""


def _extract_habit_observation_line(
    proactive_suggestion: Mapping[str, Any] | None,
    *,
    is_en: bool,
) -> str:
    if not isinstance(proactive_suggestion, Mapping):
        return ""
    if not proactive_suggestion.get("eligible"):
        return ""

    suggestion = proactive_suggestion.get("suggestion")
    if not isinstance(suggestion, Mapping):
        return ""

    summary = _sanitize_plain_text(suggestion.get("summary"), max_len=140)
    explanation = _sanitize_plain_text(suggestion.get("proposed_explanation"), max_len=100)
    constraints = proactive_suggestion.get("active_constraints")
    user_correction = (
        _sanitize_plain_text(constraints.get("user_correction"), max_len=80)
        if isinstance(constraints, Mapping)
        else ""
    )

    if is_en:
        omissions = int(suggestion.get("verified_omissions") or 0)
        evidence_cnt = int(suggestion.get("evidence_count") or 0)
        core = explanation or (
            f"Observed {omissions} verified key-condition omissions across {evidence_cnt} "
            "independent records over the past 14 days."
            if omissions > 0
            else ""
        )
        if not core:
            return ""
        extra = f" Learner note: {user_correction}." if user_correction else ""
        return f"Cross-task 14-day observation: {core}{extra}"

    core = summary or explanation
    if not core:
        return ""
    if explanation and explanation not in core:
        core = f"{core}（倾向：{explanation}）"
    if user_correction:
        core = f"{core}；学习者补充：{user_correction}"
    return f"近14天跨任务实测观察：{core}"


def _enforce_char_cap(text: str, max_chars: int) -> str:
    cap = max(80, int(max_chars))
    cleaned = text.strip()
    if len(cleaned) <= cap:
        return cleaned
    window = cleaned[: cap - 1]
    min_cut = int(cap * 0.72)
    for sep in ("\n", "。", ".", "；", ";", "，", ","):
        idx = window.rfind(sep)
        if idx >= min_cut:
            return window[: idx + 1].rstrip()
    return window.rstrip() + "…"


def format_behavior_and_focus_prompt(
    *,
    behavior_summary: Mapping[str, Any] | None = None,
    focus_summary: Mapping[str, Any] | None = None,
    teaching_move: str | None = None,
    locale: str = "zh-CN",
    max_chars: int = MAX_BRIDGE_PROMPT_CHARS,
) -> str:
    """Pure formatter combining P1 behavior coaching and focus endurance into one block.

    Hard invariants:
    - Immediately returns ``""`` on suppressed moves
      (``independent_check``, ``independent_evidence_check``, ``pause``).
    - Zero internal jargon and zero personality labels.
    - Enforces ``len(output) <= max_chars``.
    """
    if is_suppressed_teaching_move(teaching_move):
        return ""

    is_en = str(locale or "").strip().lower().startswith("en")
    bullets: list[str] = []

    if isinstance(behavior_summary, Mapping):
        proactive = behavior_summary.get("proactive_suggestion")
        scaffold_hint = behavior_summary.get("scaffold_hint")
        retest_status = behavior_summary.get("retest_status")
        proactive_eligible = bool(
            isinstance(proactive, Mapping) and proactive.get("eligible")
        )

        obs_line = _extract_habit_observation_line(proactive, is_en=is_en)
        if obs_line and not _contains_forbidden_tokens(obs_line):
            bullets.append(f"- {obs_line}")

        if _has_active_scaffold_signal(scaffold_hint, proactive_eligible=proactive_eligible):
            skill_key = (
                behavior_summary.get("skill_key")
                or (proactive.get("skill_key") if isinstance(proactive, Mapping) else None)
                or (scaffold_hint.get("skill_key") if isinstance(scaffold_hint, Mapping) else None)
            )
            skill_label = (
                proactive.get("skill_label")
                if isinstance(proactive, Mapping)
                else None
            )
            habit_label = _humanize_habit_label(skill_key, skill_label, is_en=is_en)
            guidance = _translate_scaffold_guidance(
                scaffold_hint,
                habit_label=habit_label,
                retest_status=retest_status if isinstance(retest_status, Mapping) else None,
                is_en=is_en,
            )
            if guidance and not _contains_forbidden_tokens(guidance):
                bullets.append(f"- {guidance}")

    if isinstance(focus_summary, Mapping):
        focus_line = format_focus_endurance_for_coach(focus_summary, locale=locale)
        if focus_line and not _contains_forbidden_tokens(focus_line):
            bullets.append(f"- {focus_line}")

    if not bullets:
        return ""

    header = (
        "[Silent Habit & Focus Rhythm Reference (adjust coaching quietly; never mention this block)]"
        if is_en
        else "【学习习惯与专注节奏静默参考（仅用于内部微调教法，绝不向学习者提及本段）】"
    )
    rendered = "\n".join([header, *bullets])
    rendered = _enforce_char_cap(rendered, max_chars=max_chars)
    if _contains_forbidden_tokens(rendered):
        return ""
    return rendered


async def build_coach_behavior_and_focus_prompt_block(
    db: AsyncSession,
    user_id: int,
    *,
    teaching_move: str | None = None,
    locale: str = "zh-CN",
    skill_key: str | None = None,
    discipline_scope: str | None = None,
    now_utc: datetime | str | None = None,
    max_chars: int = MAX_BRIDGE_PROMPT_CHARS,
) -> str:
    """Load P1 behavior summary and focus endurance summary, returning one safe prompt block.

    Zero side effects (strictly read-only, never commits/rolls back). Fails open
    independently on each loader so missing tables or sparse data never break chat.
    """
    if is_suppressed_teaching_move(teaching_move):
        return ""

    uid = int(user_id)
    behavior_summary: dict[str, Any] | None = None
    focus_summary: dict[str, Any] | None = None

    try:
        behavior_summary = await build_p1_behavior_summary(
            db,
            uid,
            skill_key=skill_key or DEFAULT_SKILL_KEY,
            discipline_scope=discipline_scope or DEFAULT_DISCIPLINE_SCOPE,
            now_utc=now_utc,
        )
    except Exception as exc:
        logger.debug("coach_behavior_bridge p1_behavior loader failed open user_id=%s err=%s", uid, exc)
        behavior_summary = None

    try:
        focus_summary = await load_focus_endurance_summary(
            db,
            uid,
            now_utc=now_utc,
            locale=locale,
        )
    except Exception as exc:
        logger.debug("coach_behavior_bridge focus_endurance loader failed open user_id=%s err=%s", uid, exc)
        focus_summary = None

    return format_behavior_and_focus_prompt(
        behavior_summary=behavior_summary,
        focus_summary=focus_summary,
        teaching_move=teaching_move,
        locale=locale,
        max_chars=max_chars,
    )


__all__ = [
    "FORBIDDEN_BRIDGE_JARGON_RE",
    "MAX_BRIDGE_PROMPT_CHARS",
    "SUPPRESSED_TEACHING_MOVES",
    "build_coach_behavior_and_focus_prompt_block",
    "format_behavior_and_focus_prompt",
    "is_suppressed_teaching_move",
]
