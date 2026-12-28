"""P1-02 / P1-03 / P1-04 Behavior Coach, 5-Level Fading Scaffold & Exact UTC Retest Service.

Pure-domain evaluators + async DB loaders built strictly on existing tables
(`LearningEvent`, `QuestionSource`, `WrongQuestion`, `OutcomeRetest`, `OutputEvaluation`),
introducing zero new database tables.

Key invariants:
- P1-02 (B02): Exclusion-first pipeline -> canonical root-evidence deduplication ->
  anti-inflation clamping -> 14-day cross-task proactive threshold -> immediate user
  feedback (dismiss / counter-evidence / exclude / narrow_scope / correct) -> strict
  personality-label ban. User-initiated practice is NEVER blocked.
- P1-03 (B03): Deterministic 5-level fading scaffold (`demo`, `explicit_prompt`,
  `light_cue`, `independent_try`, `delayed_verify`) with fast-start `initial_level`,
  cross-discipline isolation, undelivered no-credit, read-only -> `unknown`, help
  priority, refusal pause, 2-consecutive-failure regression (clamped at `demo`),
  2-consecutive cross-task delayed pass reminder pause, and zero-jargon UI cues.
- P1-04 (B04): Exact UTC 48-hour interval retest (no calendar-day inflation; latest of
  original assessment, remediation completion, and latest relevant help), joint
  7-day different-item x strict-novel-scenario transfer on the SAME single attempt,
  and live dispute sync from `QuestionSource.dispute_state == "disputed"` without
  deleting raw history.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
import hashlib
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.learning_event import LearningEvent
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.question import WrongQuestion
from app.models.question_distillation import QuestionSource
from app.services.memory_decision_policy import extract_evidence_root_id
from app.utils.utc import to_db_utc, to_utc, to_utc_iso, utc_now_db

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_SKILL_KEY = "check_key_condition"
DEFAULT_SKILL_LABEL = "下结论前先核对决定性条件"
DEFAULT_DISCIPLINE_SCOPE = "general"

BEHAVIOR_FEEDBACK_EVENT_TYPE = "p1.behavior.feedback"
SCAFFOLD_ATTEMPT_EVENT_TYPE = "p1.scaffold.attempt"
BEHAVIOR_OBSERVATION_EVENT_TYPE = "p1.behavior.observation"
TRANSFER_ATTEMPT_EVENT_TYPE = "p1.transfer.attempt"

BEHAVIOR_WINDOW_DAYS = 14
MIN_PROACTIVE_DISTINCT_UTC_DAYS = 2
MIN_PROACTIVE_DISTINCT_TASKS = 2
MIN_PROACTIVE_OPPORTUNITIES = 3
MIN_PROACTIVE_VERIFIED_OMISSIONS = 2

EXACT_RETEST_MIN_SECONDS = 48 * 3600
SEVEN_DAY_TRANSFER_MIN_SECONDS = 7 * 86400

SCAFFOLD_LEVELS: tuple[str, ...] = (
    "demo",
    "explicit_prompt",
    "light_cue",
    "independent_try",
    "delayed_verify",
)
_SCAFFOLD_INDEX: dict[str, int] = {lvl: idx for idx, lvl in enumerate(SCAFFOLD_LEVELS)}
_ASSISTED_ONLY_LEVELS: frozenset[str] = frozenset({"demo", "explicit_prompt", "light_cue"})
_INDEPENDENT_ELIGIBLE_LEVELS: frozenset[str] = frozenset({"independent_try", "delayed_verify"})

STRICT_NOVEL_SCENARIO_LEVELS: frozenset[str] = frozenset(
    {
        "novel_scenario",
        "unfamiliar_scenario",
        "strict_novel_scenario",
        "far_transfer",
        "synthesis",
        "real_artifact_novel",
    }
)
NON_NOVEL_SCENARIO_LEVELS: frozenset[str] = frozenset(
    {
        "same_question",
        "recall",
        "numeric_variant",
        "paraphrase",
        "same_family",
        "near_variant",
        "original",
        "same_family_variant",
        "exposed_prior",
    }
)

VALID_FEEDBACK_ACTIONS: frozenset[str] = frozenset(
    {
        "dismiss",
        "deny",
        "counter_evidence",
        "exclude_evidence",
        "narrow_scope",
        "correct",
        "accept",
        "later",
        "opt_out",
        "resume",
    }
)

_AI_SUMMARY_KINDS: frozenset[str] = frozenset(
    {
        "summary",
        "ai_summary",
        "digest_summary",
        "sleep_summary",
        "coach_summary",
        "derived_summary",
    }
)
_DERIVED_KINDS: frozenset[str] = frozenset(
    {
        *_AI_SUMMARY_KINDS,
        "wrong_question_derived",
        "anki_derived",
        "derived_chain",
        "option_log",
        "commentary",
        "review_card",
    }
)
_READING_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "material.viewed",
        "material_viewed",
        "chapter.read",
        "reading.progress",
        "reading.only",
    }
)
_READING_STAGES: frozenset[str] = frozenset(
    {
        "reading",
        "reading_only",
        "reading_stage",
        "reading_stage_only",
        "browsing",
    }
)
_REVOCATION_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "practice.revoked",
        "teaching.evidence.revoked",
        "evidence.revoked",
        "outcome.evidence.revoked",
    }
)
_HELP_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "ai.question.asked",
        "ai_question_asked",
        "coach.help.requested",
        "p1.help.requested",
        "practice.help_requested",
    }
)
_REMEDIATION_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "remediation.completed",
        "p1.remediation.completed",
        "outcome.remediation.completed",
    }
)

BANNED_PERSONALITY_LABEL_RE = re.compile(
    r"(?:马虎|粗心(?:大意)?|记性差|记忆力差|懒惰|偷懒|坏习惯|不爱动脑|懒得思考|"
    r"笨|愚钝|没耐心|浮躁|天生|性格(?:急躁|内向|马虎|粗心)?|畏难情绪?|"
    r"\b(?:careless|lazy|stupid|impatient|bad\s+memory|bad\s+habit|unmotivated)\b)",
    re.I,
)
_CONCRETE_BEHAVIOR_RE = re.compile(
    r"(?:题干|条件|步骤|公式|边界|前提|单位|符号|反例|推演|校验|核对|推导|验证|复习|作答|"
    r"遗漏|漏看|跳步|套用|混淆|概念|定义|证明|计算|结论|假设|限制|范围|题|章|例|"
    r"\b(?:condition|step|formula|boundary|verify|check|concept|question|problem|premise|constraint)\b)",
    re.I,
)

# Zero-jargon Chinese cues per scaffold level (strictly free of L1-L5 / 五级支架).
_SCAFFOLD_UI_PROJECTION: dict[str, dict[str, Any]] = {
    "demo": {
        "ui_hint_mode": "line",
        "hint_text": "先看一步示范：下结论前先圈出题干里能改变答案的关键条件，再选解法。",
        "on_demand_hints": [
            "先把题干里限定范围、先后顺序或否定词的句子单独标出来。",
            "确认这个条件是否真的满足，再套用常用结论。",
        ],
    },
    "explicit_prompt": {
        "ui_hint_mode": "line",
        "hint_text": "下结论前，先核对题干里最容易改变结论的那个关键条件。",
        "on_demand_hints": [
            "回头看一眼题干后半句，有没有附加前提或例外情况。",
            "试着问自己：如果把这条限制反过来，刚才的解法还成立吗？",
        ],
    },
    "light_cue": {
        "ui_hint_mode": "chip",
        "hint_text": "先核对条件",
        "on_demand_hints": [
            "先检查题干中的关键限制条件，再落笔作答。",
            "确认前提与所选方法匹配后再给出最终结论。",
        ],
    },
    "independent_try": {
        "ui_hint_mode": "on_demand_only",
        "hint_text": "",
        "on_demand_hints": [
            "先回头看题干里有没有限定范围、否定词或先后顺序。",
            "想想把题目里最关键的一个条件改掉，答案会不会跟着变。",
        ],
    },
    "delayed_verify": {
        "ui_hint_mode": "on_demand_only",
        "hint_text": "",
        "on_demand_hints": [
            "先独立检查题干的关键限制条件，再决定解法。",
            "如果卡住，可以拆出前提条件和结论之间的依赖关系。",
        ],
    },
}


# ---------------------------------------------------------------------------
# Pure Utility Helpers
# ---------------------------------------------------------------------------


def parse_utc(value: datetime | str | None) -> datetime | None:
    """Normalize a datetime or RFC 3339 / ISO-8601 string to an aware UTC datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_utc(value)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return to_utc(parsed)


def _resolve_now_utc(now_utc: datetime | str | None) -> datetime:
    parsed = parse_utc(now_utc)
    if parsed is not None:
        return parsed
    return to_utc(utc_now_db())


def _normalize_id_set(values: Iterable[int | str | None]) -> set[str]:
    out: set[str] = set()
    for val in values:
        if val is None:
            continue
        cleaned = str(val).strip()
        if cleaned:
            out.add(cleaned)
    return out


def contains_banned_personality_label(text: str | None) -> bool:
    """Return True if ``text`` contains any banned personality label."""
    if not text:
        return False
    return bool(BANNED_PERSONALITY_LABEL_RE.search(str(text)))


def sanitize_behavior_explanation(text: str | None, *, max_len: int = 240) -> tuple[str | None, list[str]]:
    """Strip personality labels; reject explanations that lack concrete task behavior."""
    if text is None:
        return None, []
    cleaned = re.sub(r"\s+", " ", str(text)).strip()[:max_len]
    if not cleaned:
        return None, []
    found = [m.group(0) for m in BANNED_PERSONALITY_LABEL_RE.finditer(cleaned)]
    if not found:
        return cleaned, []
    if not _CONCRETE_BEHAVIOR_RE.search(cleaned):
        return None, found
    stripped = BANNED_PERSONALITY_LABEL_RE.sub("", cleaned)
    stripped = re.sub(r"[，,、；;：:\s]{2,}", "，", stripped)
    stripped = re.sub(r"^(?:因为|由于|总是|太|有点|比较|很|是|有)+[，,、；;：:\s]*", "", stripped)
    stripped = stripped.strip("，,、；;：:。！？!? ")
    if not stripped or not _CONCRETE_BEHAVIOR_RE.search(stripped):
        return None, found
    return stripped[:max_len], found


def _coerce_event_mapping(item: Mapping[str, Any] | LearningEvent) -> dict[str, Any]:
    """Flatten a `LearningEvent` ORM row or dict into a normalized plain dict."""
    if isinstance(item, LearningEvent):
        payload = dict(item.event_data) if isinstance(item.event_data, dict) else {}
        meta = dict(item.extra_metadata) if isinstance(item.extra_metadata, dict) else {}
        merged: dict[str, Any] = {
            **meta,
            **payload,
            "event_type": item.event_type,
            "event_category": item.event_category,
            "source": payload.get("source") or item.source,
            "event_id": payload.get("event_id") or (str(item.id) if item.id is not None else None),
            "timestamp": payload.get("occurred_at") or payload.get("timestamp") or item.timestamp,
            "material_id": payload.get("material_id") if payload.get("material_id") is not None else item.material_id,
            "chapter_id": payload.get("chapter_id") if payload.get("chapter_id") is not None else item.chapter_id,
            "goal_id": payload.get("goal_id") if payload.get("goal_id") is not None else item.goal_id,
            "task_id": payload.get("task_id") if payload.get("task_id") is not None else item.task_id,
            "note_id": payload.get("note_id") if payload.get("note_id") is not None else item.note_id,
            "wrong_question_id": (
                payload.get("wrong_question_id")
                if payload.get("wrong_question_id") is not None
                else item.wrong_question_id
            ),
            "session_id": payload.get("session_id") if payload.get("session_id") is not None else item.session_id,
        }
        return merged
    return dict(item)


def _extract_canonical_root_id(ev: Mapping[str, Any]) -> str | None:
    """Resolve one canonical root-evidence ID so derived copies never double-count.

    Prioritizes explicit root identifiers, then note-origin lineage (when a single
    note spawns a wrong question, summary, or option log), then delegates to
    ``memory_decision_policy.extract_evidence_root_id``.
    """
    if ev.get("derived_without_root") is True:
        return None

    for key in (
        "evidence_root_id",
        "root_evidence_id",
        "root_id",
        "origin_root_id",
        "parent_root_id",
        "source_root_id",
    ):
        val = ev.get(key)
        if val is not None:
            raw = str(val).strip()
            if raw:
                return raw[:160]

    for key in ("derived_from_note_id", "source_note_id"):
        val = ev.get(key)
        if val is not None and str(val).strip():
            return f"note:{str(val).strip()}"[:160]

    origin_attempt = ev.get("original_attempt_id")
    if origin_attempt is not None and str(origin_attempt).strip():
        return f"attempt:{str(origin_attempt).strip()}"[:160]

    # When a single note spawns a wrong question, summary, or option log, all
    # derived children carry the same ``note_id`` and must collapse into one root
    # (even if a child also carries a new ``wrong_question_id``).
    note_id = ev.get("note_id")
    kind = str(ev.get("kind") or ev.get("source_type") or "").strip().lower()
    origin_type = str(ev.get("origin_type") or ev.get("derived_from") or "").strip().lower()
    attempt_id = ev.get("attempt_id")
    if note_id is not None and str(note_id).strip():
        if (
            origin_type == "note"
            or not (attempt_id is not None and str(attempt_id).strip())
            or kind in _DERIVED_KINDS
            or kind == "note"
        ):
            return f"note:{str(note_id).strip()}"[:160]

    # Delegate to Step 0B canonical root extractor for attempt/chat/wrong_question/eval/note chains.
    root = extract_evidence_root_id(
        dict(ev),
        source_type=kind or str(ev.get("event_type") or ""),
        source_id=str(ev.get("source_id")) if ev.get("source_id") is not None else None,
        source_conversation_id=(
            int(ev["conversation_id"])
            if ev.get("conversation_id") is not None and str(ev.get("conversation_id")).isdigit()
            else None
        ),
    )
    if root:
        return root

    if kind in _DERIVED_KINDS:
        return None

    ev_id = ev.get("event_id") or ev.get("id")
    if ev_id is not None and str(ev_id).strip():
        return f"event:{str(ev_id).strip()}"[:160]

    # Plain grounded original user answer dicts without an explicit ID still get
    # a deterministic canonical fingerprint; derived records without root stay None.
    if _is_grounded_original_answer(ev):
        ans = _extract_original_user_answer(ev)
        ts_val = str(ev.get("occurred_at") or ev.get("timestamp") or ev.get("observed_at") or "").strip()
        tk = _extract_task_key(ev) or ""
        fp = hashlib.sha256(f"{ts_val}|{tk}|{ans}".encode("utf-8")).hexdigest()[:20]
        return f"orig:{fp}"
    return None


def _extract_task_key(ev: Mapping[str, Any]) -> str | None:
    """Build a canonical task identifier for cross-task independence checks."""
    explicit = ev.get("task_key")
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()
    for field_name, prefix in (
        ("task_id", "task"),
        ("material_id", "material"),
        ("session_id", "session"),
    ):
        val = ev.get(field_name)
        if val is not None and str(val).strip():
            return f"{prefix}:{str(val).strip()}"
    return None


def _extract_source_keys(ev: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """Return `(namespaced_keys, bare_keys)` for collision-free dispute matching."""
    namespaced: set[str] = set()
    bare: set[str] = set()
    for field_name in ("question_source_id", "source_id", "question_id"):
        val = ev.get(field_name)
        if val is not None and str(val).strip():
            s = str(val).strip()
            bare.add(s)
            namespaced.add(f"{field_name}:{s}")
    source_ref = ev.get("source_ref")
    if isinstance(source_ref, Mapping):
        for field_name in ("question_source_id", "source_id", "question_id"):
            val = source_ref.get(field_name)
            if val is not None and str(val).strip():
                s = str(val).strip()
                bare.add(s)
                namespaced.add(f"{field_name}:{s}")
    return namespaced, bare


def _matches_source_id_set(ev: Mapping[str, Any], target_ids: set[str]) -> bool:
    if not target_ids:
        return False
    namespaced, bare = _extract_source_keys(ev)
    return bool((namespaced & target_ids) or (bare & target_ids))


def _is_ai_summary_event(ev: Mapping[str, Any]) -> bool:
    if ev.get("is_ai_summary") is True:
        return True
    kind = str(ev.get("kind") or ev.get("source_type") or "").strip().lower()
    if kind in _AI_SUMMARY_KINDS:
        return True
    ev_type = str(ev.get("event_type") or "").strip().lower()
    if ev_type in {"summary.created", "digest.summary", "ai.summary"}:
        return True
    if ev.get("grounded_in_original_answer") is False:
        return True
    return False


def _extract_original_user_answer(ev: Mapping[str, Any]) -> str:
    for key in ("user_answer", "original_user_answer", "answer_text", "response_text", "learner_answer"):
        val = ev.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _is_grounded_original_answer(ev: Mapping[str, Any]) -> bool:
    if _is_ai_summary_event(ev):
        return False
    if ev.get("grounded_in_original_answer") is True or ev.get("has_original_answer") is True:
        return True
    return bool(_extract_original_user_answer(ev))


def _is_omission_signal(ev: Mapping[str, Any]) -> bool:
    for key in ("omission", "is_omission", "verified_omission", "missed_key_condition", "missed_condition", "behavior_omission"):
        if key in ev and ev.get(key) is not None:
            return bool(ev.get(key))
    outcome = str(ev.get("outcome") or "").strip().lower()
    if outcome in {"omission", "missed_condition", "condition_omission"}:
        return True
    err_type = str(ev.get("error_type") or "").strip().lower()
    if err_type in {"condition_omission", "boundary_omission", "边界遗漏", "条件遗漏", "遗漏条件"}:
        return True
    return False


def _is_clean_pass_signal(ev: Mapping[str, Any]) -> bool:
    if _is_omission_signal(ev):
        return False
    if ev.get("passed") is True or ev.get("is_correct") is True:
        return True
    outcome = str(ev.get("outcome") or "").strip().lower()
    return outcome in {"passed", "correct", "condition_checked", "success"}


def _event_hint_is_none(ev: Mapping[str, Any]) -> bool:
    if ev.get("assisted") is True or ev.get("help_requested") is True or ev.get("hint_used") is True:
        return False
    if ev.get("answer_without_hints") is False:
        return False
    hint = ev.get("hint_exposure")
    if hint is None:
        return ev.get("answer_without_hints") is True or "hint_exposure" not in ev
    return str(hint).strip().lower() == "none"


# ---------------------------------------------------------------------------
# Module 1: P1-02 Behavior Attribution, Exclusion-First & Pilot Threshold
# ---------------------------------------------------------------------------


def evaluate_behavior_candidates(
    events: Sequence[Mapping[str, Any] | LearningEvent],
    *,
    disputed_source_ids: Iterable[int | str] = (),
    user_feedback_events: Sequence[Mapping[str, Any] | LearningEvent] = (),
    now_utc: datetime | str | None = None,
    skill_key: str | None = None,
    model_claimed_count: int | None = None,
    proposed_explanation: str | None = None,
    next_observable_counterexample: str | None = None,
) -> dict[str, Any]:
    """Evaluate 14-day cross-task behavior candidates with exclusion-first & root dedupe."""
    now_dt = _resolve_now_utc(now_utc)
    window_start = now_dt - timedelta(days=BEHAVIOR_WINDOW_DAYS)
    target_skill = str(skill_key or DEFAULT_SKILL_KEY).strip() or DEFAULT_SKILL_KEY
    disputed_ids = _normalize_id_set(disputed_source_ids)

    # Separate any feedback events accidentally mixed into ``events`` so they are
    # never miscounted as practice opportunities.
    raw_feedback: list[dict[str, Any]] = [_coerce_event_mapping(f) for f in user_feedback_events]
    candidate_events: list[dict[str, Any]] = []
    for raw in events:
        ev = _coerce_event_mapping(raw)
        if str(ev.get("event_type") or "").strip() == BEHAVIOR_FEEDBACK_EVENT_TYPE:
            raw_feedback.append(ev)
        else:
            candidate_events.append(ev)

    # Sort feedback chronologically to apply latest user controls deterministically.
    feedback_with_ts: list[tuple[datetime, int, dict[str, Any]]] = []
    for idx, fb in enumerate(raw_feedback):
        fb_skill = str(fb.get("skill_key") or "").strip()
        if fb_skill and fb_skill != "*" and fb_skill != target_skill:
            continue
        ts = parse_utc(fb.get("occurred_at") or fb.get("timestamp") or fb.get("created_at")) or datetime.min.replace(
            tzinfo=now_dt.tzinfo
        )
        feedback_with_ts.append((ts, idx, fb))
    feedback_with_ts.sort(key=lambda pair: (pair[0], pair[1]))

    excluded_root_ids: set[str] = set()
    allowed_chapter_ids: set[str] | None = None
    latest_dismiss_at: datetime | None = None
    latest_counter_at: datetime | None = None
    latest_user_correction: dict[str, Any] | None = None
    latest_resume_at: datetime | None = None

    for ts, _idx, fb in feedback_with_ts:
        action = str(fb.get("action") or "").strip().lower()
        root_ref = fb.get("evidence_root_id") or fb.get("root_id") or fb.get("root_evidence_id")
        if root_ref is not None and str(root_ref).strip():
            if action in {"exclude_evidence", "correct"}:
                excluded_root_ids.add(str(root_ref).strip())
        if "allowed_chapter_ids" in fb and fb.get("allowed_chapter_ids") is not None:
            raw_chapters = fb.get("allowed_chapter_ids")
            if isinstance(raw_chapters, (list, tuple, set)):
                allowed_chapter_ids = _normalize_id_set(raw_chapters)
        if action in {"dismiss", "deny", "opt_out"}:
            if latest_dismiss_at is None or ts >= latest_dismiss_at:
                latest_dismiss_at = ts
        elif action == "counter_evidence":
            if latest_counter_at is None or ts >= latest_counter_at:
                latest_counter_at = ts
        elif action == "correct":
            note_text = str(fb.get("note") or fb.get("correction") or "").strip()
            latest_user_correction = {
                "note": note_text,
                "occurred_at": to_utc_iso(ts) if ts.year > 1 else None,
                "evidence_root_id": str(root_ref).strip() if root_ref is not None and str(root_ref).strip() else None,
            }
            if fb.get("denies_attribution") is True:
                if latest_dismiss_at is None or ts >= latest_dismiss_at:
                    latest_dismiss_at = ts
        elif action == "resume":
            if latest_resume_at is None or ts >= latest_resume_at:
                latest_resume_at = ts

    # Also detect revoked evidence IDs present in events.
    revoked_ids: set[str] = set()
    for ev in candidate_events:
        if str(ev.get("event_type") or "").strip().lower() in _REVOCATION_EVENT_TYPES:
            for key in ("event_id", "source_event_id", "target_event_id", "attempt_id", "evidence_root_id", "root_id"):
                val = ev.get(key)
                if val is not None and str(val).strip():
                    revoked_ids.add(str(val).strip())

    # ------------------------------------------------------------------
    # Step 1: Exclusion-first pipeline (before counting any opportunity)
    # ------------------------------------------------------------------
    excluded_events: list[dict[str, Any]] = []
    exclusion_counts: Counter[str] = Counter()
    surviving_events: list[tuple[datetime, int, str, dict[str, Any]]] = []
    explicit_event_counter_at: datetime | None = None

    for idx, ev in enumerate(candidate_events):
        ev_type = str(ev.get("event_type") or "").strip().lower()
        if ev_type in _REVOCATION_EVENT_TYPES:
            continue

        ev_skill = str(
            ev.get("skill_key") or ev.get("behavior_skill") or ev.get("capability_tag") or ""
        ).strip()
        if ev_skill and ev_skill != target_skill:
            continue

        ev_id = str(ev.get("event_id") or ev.get("id") or f"idx:{idx}")
        root_id = _extract_canonical_root_id(ev)
        occurred_at = parse_utc(ev.get("occurred_at") or ev.get("timestamp") or ev.get("observed_at") or ev.get("created_at"))
        chapter_id = ev.get("chapter_id")
        explicit_excl = str(ev.get("exclusion_reason") or "").strip().lower()

        def _exclude(reason: str, detail: str = "") -> None:
            exclusion_counts[reason] += 1
            excluded_events.append(
                {
                    "event_id": ev_id,
                    "root_id": root_id,
                    "reason": reason,
                    "detail": detail,
                }
            )

        # 1) Missing stem or missing visual
        needs_visual = bool(ev.get("needs_visual"))
        has_visual = bool(ev.get("has_visual") or ev.get("page_image_refs"))
        vision_enabled = ev.get("vision_enabled")
        if (
            explicit_excl == "missing_stem_or_visual"
            or ev.get("missing_stem") is True
            or ev.get("missing_visual") is True
            or ev.get("missing_stem_or_visual") is True
            or ev.get("stem_incomplete") is True
            or (needs_visual and (not has_visual or vision_enabled is False))
        ):
            _exclude("missing_stem_or_visual", "题干或配图缺失，不能归因为学习行为")
            continue

        # 2) Accidental misclick
        if (
            explicit_excl == "accidental_misclick"
            or ev.get("accidental_misclick") is True
            or ev.get("is_misclick") is True
            or ev.get("misclick") is True
        ):
            _exclude("accidental_misclick", "疑似误点操作，优先排除")
            continue

        # 3) Valid alternative solution
        if (
            explicit_excl == "valid_alternative_solution"
            or ev.get("valid_alternative_solution") is True
            or ev.get("alternative_solution_valid") is True
            or ev.get("is_valid_alternative") is True
        ):
            _exclude("valid_alternative_solution", "存在有效替代解法，不计作行为遗漏")
            continue

        # 4) Question disputed / revoked
        if (
            explicit_excl == "question_disputed"
            or ev.get("question_disputed") is True
            or ev.get("disputed") is True
            or str(ev.get("dispute_state") or "").strip().lower() == "disputed"
            or ev.get("revoked") is True
            or _matches_source_id_set(ev, disputed_ids)
            or ev_id in revoked_ids
            or (root_id is not None and root_id in revoked_ids)
            or (ev.get("attempt_id") is not None and str(ev.get("attempt_id")).strip() in revoked_ids)
        ):
            _exclude("question_disputed", "题目处于争议或撤回状态，已移出行为归因")
            continue

        # 5) Reading stage only
        stage_val = str(ev.get("stage") or ev.get("learning_stage") or "").strip().lower()
        if (
            explicit_excl == "reading_stage_only"
            or ev.get("reading_stage_only") is True
            or ev.get("is_reading_only") is True
            or stage_val in _READING_STAGES
            or ev_type in _READING_EVENT_TYPES
        ):
            _exclude("reading_stage_only", "仅处于阅读浏览阶段，非可判练习机会")
            continue

        # 6) User-excluded evidence root
        attempt_id_str = str(ev.get("attempt_id")).strip() if ev.get("attempt_id") is not None else ""
        if (
            (root_id is not None and root_id in excluded_root_ids)
            or ev_id in excluded_root_ids
            or (attempt_id_str and attempt_id_str in excluded_root_ids)
            or _matches_source_id_set(ev, excluded_root_ids)
        ):
            _exclude("user_excluded_evidence", "用户已手动删除/排除该条依据")
            continue

        # 7) User-narrowed chapter scope
        if allowed_chapter_ids is not None:
            ch_str = str(chapter_id).strip() if chapter_id is not None and str(chapter_id).strip() else None
            if ch_str is None or ch_str not in allowed_chapter_ids:
                _exclude("out_of_scope_chapter", "不在用户限定的章节范围内")
                continue

        # 8) Derived chain without canonical root
        if root_id is None:
            _exclude("derived_without_root", "派生记录缺少可追溯的原始根证据")
            continue

        # 9) 14-day UTC window check
        if occurred_at is None or occurred_at < window_start or occurred_at > now_dt:
            _exclude("outside_14d_window", "超出近 14 天 UTC 观察窗口或缺少时间戳")
            continue

        # Check explicit counter-evidence marker on surviving in-window event
        if (
            ev.get("counter_evidence") is True
            or ev.get("is_counter_evidence") is True
            or ev.get("contradicts_hypothesis") is True
            or str(ev.get("outcome") or "").strip().lower() == "counter_evidence"
        ):
            if explicit_event_counter_at is None or occurred_at >= explicit_event_counter_at:
                explicit_event_counter_at = occurred_at

        surviving_events.append((occurred_at, idx, root_id, ev))

    # ------------------------------------------------------------------
    # Step 2: Root-evidence deduplication (1 root = at most 1 opportunity)
    # ------------------------------------------------------------------
    surviving_events.sort(key=lambda item: (item[0], item[1]))
    grouped_by_root: dict[str, list[tuple[datetime, int, dict[str, Any]]]] = defaultdict(list)
    for occurred_at, idx, root_id, ev in surviving_events:
        grouped_by_root[root_id].append((occurred_at, idx, ev))

    canonical_evidence: list[dict[str, Any]] = []
    for root_id, group in grouped_by_root.items():
        # Grounding check: separate original user-answer records from derived summaries/logs.
        original_records = [item for item in group if _is_grounded_original_answer(item[2])]
        non_summary_records = [item for item in group if not _is_ai_summary_event(item[2])]

        if not non_summary_records:
            # Pure AI summary with zero original answer/attempt -> cannot count as an opportunity.
            for _ts, _idx, ev in group:
                exclusion_counts["ai_summary_not_original_answer"] += 1
                excluded_events.append(
                    {
                        "event_id": str(ev.get("event_id") or ev.get("id") or ""),
                        "root_id": root_id,
                        "reason": "ai_summary_not_original_answer",
                        "detail": "AI 摘要不能独立作为行为证据，须以原答为准",
                    }
                )
            continue

        # Primary event determines the root's canonical UTC day and task (derived copies
        # created on later days or tasks NEVER inflate distinct days or tasks).
        primary_ts, _primary_idx, primary_ev = original_records[0] if original_records else non_summary_records[0]
        task_key = _extract_task_key(primary_ev)
        if task_key is None:
            for _ts, _idx, ev in non_summary_records:
                tk = _extract_task_key(ev)
                if tk is not None:
                    task_key = tk
                    break

        # Verified omission MUST come from a grounded original user answer, NEVER AI summary.
        verified_omission = any(_is_omission_signal(ev) for _ts, _idx, ev in original_records)
        unassisted_clean_pass = (
            not verified_omission
            and any(_is_clean_pass_signal(ev) and _event_hint_is_none(ev) for _ts, _idx, ev in original_records)
        )
        user_answer_quote = ""
        for _ts, _idx, ev in original_records:
            ans = _extract_original_user_answer(ev)
            if ans:
                user_answer_quote = ans
                break

        source_id_val = primary_ev.get("question_source_id") or primary_ev.get("source_id") or primary_ev.get("question_id")
        chapter_id_val = primary_ev.get("chapter_id")
        canonical_evidence.append(
            {
                "root_id": root_id,
                "occurred_at": to_utc_iso(primary_ts),
                "_occurred_dt": primary_ts,
                "utc_day": primary_ts.date().isoformat(),
                "task_key": task_key,
                "chapter_id": chapter_id_val,
                "source_id": source_id_val,
                "user_answer": user_answer_quote,
                "grounded_in_original_answer": bool(original_records),
                "verified_omission": verified_omission,
                "unassisted_clean_pass": unassisted_clean_pass,
                "derived_event_count": len(group),
            }
        )

    canonical_evidence.sort(key=lambda item: (item["_occurred_dt"], item["root_id"]))

    # ------------------------------------------------------------------
    # Step 3: Metrics, anti-inflation clamping & proactive threshold
    # ------------------------------------------------------------------
    verified_root_count = len(canonical_evidence)
    assessable_opportunities = verified_root_count
    verified_omissions = sum(1 for item in canonical_evidence if item["verified_omission"])
    distinct_utc_days = len({item["utc_day"] for item in canonical_evidence})
    distinct_tasks = len({item["task_key"] for item in canonical_evidence if item["task_key"]})

    # Anti-inflation clamping: never display more occurrences than canonical roots.
    if model_claimed_count is not None:
        claimed_int = max(0, int(model_claimed_count))
        displayed_count = min(claimed_int, verified_root_count)
        count_clamped = claimed_int > verified_root_count
    else:
        claimed_int = None
        displayed_count = verified_root_count
        count_clamped = False

    # Check consecutive unassisted clean passes strictly AFTER the latest verified omission.
    latest_omission_dt = max(
        (item["_occurred_dt"] for item in canonical_evidence if item["verified_omission"]),
        default=None,
    )
    latest_evidence_dt = max((item["_occurred_dt"] for item in canonical_evidence), default=None)

    post_omission_clean_passes = 0
    if latest_omission_dt is not None:
        for item in canonical_evidence:
            if item["_occurred_dt"] > latest_omission_dt:
                if item["unassisted_clean_pass"]:
                    post_omission_clean_passes += 1
                elif item["verified_omission"]:
                    post_omission_clean_passes = 0

    # Determine pause status from user dismissal or counter-evidence.
    effective_dismiss_at = (
        latest_dismiss_at
        if latest_dismiss_at is not None and (latest_resume_at is None or latest_dismiss_at >= latest_resume_at)
        else None
    )
    effective_counter_at = max(
        [dt for dt in (latest_counter_at, explicit_event_counter_at) if dt is not None],
        default=None,
    )
    if effective_counter_at is not None and latest_resume_at is not None and latest_resume_at > effective_counter_at:
        effective_counter_at = None

    def _meets_pilot_threshold(items: list[dict[str, Any]]) -> bool:
        opps = len(items)
        omissions = sum(1 for it in items if it["verified_omission"])
        days = len({it["utc_day"] for it in items})
        tasks = len({it["task_key"] for it in items if it["task_key"]})
        return (
            days >= MIN_PROACTIVE_DISTINCT_UTC_DAYS
            and tasks >= MIN_PROACTIVE_DISTINCT_TASKS
            and opps >= MIN_PROACTIVE_OPPORTUNITIES
            and omissions >= MIN_PROACTIVE_VERIFIED_OMISSIONS
        )

    paused = False
    pause_reason: str | None = None
    eligible = _meets_pilot_threshold(canonical_evidence)

    if effective_dismiss_at is not None:
        # Must accumulate a fresh qualifying cycle strictly AFTER dismissal.
        post_dismiss_items = [it for it in canonical_evidence if it["_occurred_dt"] > effective_dismiss_at]
        if latest_evidence_dt is None or effective_dismiss_at >= latest_evidence_dt or not _meets_pilot_threshold(post_dismiss_items):
            paused = True
            pause_reason = "user_dismissed"
            eligible = False

    if not paused and effective_counter_at is not None:
        post_counter_items = [it for it in canonical_evidence if it["_occurred_dt"] > effective_counter_at]
        if latest_evidence_dt is None or effective_counter_at >= latest_evidence_dt or not _meets_pilot_threshold(post_counter_items):
            paused = True
            pause_reason = "counter_evidence"
            eligible = False

    if not paused and post_omission_clean_passes >= 2:
        paused = True
        pause_reason = "counter_evidence"
        eligible = False

    if not eligible and pause_reason is None:
        pause_reason = "threshold_not_met"

    # Sanitize open model-proposed behavior explanation & counterexample (strictly ban personality labels).
    effective_explanation = proposed_explanation
    effective_counterexample = next_observable_counterexample
    if effective_explanation is None:
        for _ts, _idx, _rid, ev in reversed(surviving_events):
            cand = ev.get("proposed_explanation")
            if isinstance(cand, str) and cand.strip():
                effective_explanation = cand
                break
    if effective_counterexample is None:
        for _ts, _idx, _rid, ev in reversed(surviving_events):
            cand = ev.get("next_observable_counterexample")
            if isinstance(cand, str) and cand.strip():
                effective_counterexample = cand
                break
    clean_explanation, rejected_expl = sanitize_behavior_explanation(effective_explanation)
    clean_counterexample, rejected_ce = sanitize_behavior_explanation(effective_counterexample)
    rejected_personality_labels = list(dict.fromkeys([*rejected_expl, *rejected_ce]))

    # Strip internal datetime helper key before returning.
    public_evidence = [
        {k: v for k, v in item.items() if k != "_occurred_dt"}
        for item in canonical_evidence
    ]

    skill_label = DEFAULT_SKILL_LABEL if target_skill == DEFAULT_SKILL_KEY else target_skill
    suggestion: dict[str, Any] | None = None
    if eligible:
        omission_evidence = [it for it in public_evidence if it["verified_omission"]]
        suggestion = {
            "skill_key": target_skill,
            "title": clean_explanation or skill_label,
            "summary": (
                f"近 {BEHAVIOR_WINDOW_DAYS} 天在 {distinct_tasks} 个任务、{distinct_utc_days} 天内，"
                f"有 {verified_omissions} 次原答记录漏掉了关键条件（共核对 {displayed_count} 处独立记录）。"
            ),
            "evidence_count": displayed_count,
            "verified_root_count": verified_root_count,
            "verified_omissions": verified_omissions,
            "evidence_items": [
                {
                    "root_id": it["root_id"],
                    "occurred_at": it["occurred_at"],
                    "user_answer": it["user_answer"],
                    "chapter_id": it["chapter_id"],
                    "source_id": it["source_id"],
                }
                for it in omission_evidence
            ],
            "proposed_explanation": clean_explanation,
            "next_observable_counterexample": clean_counterexample,
            "actions": ["accept", "later", "dismiss", "narrow_scope", "exclude_evidence", "correct"],
        }

    return {
        "skill_key": target_skill,
        "skill_label": skill_label,
        "window_days": BEHAVIOR_WINDOW_DAYS,
        "evaluated_at": to_utc_iso(now_dt),
        "eligible": eligible,
        "user_initiated_practice_blocked": False,
        "paused": paused,
        "pause_reason": pause_reason,
        "thresholds": {
            "min_distinct_utc_days": MIN_PROACTIVE_DISTINCT_UTC_DAYS,
            "min_distinct_tasks": MIN_PROACTIVE_DISTINCT_TASKS,
            "min_assessable_opportunities": MIN_PROACTIVE_OPPORTUNITIES,
            "min_verified_omissions": MIN_PROACTIVE_VERIFIED_OMISSIONS,
        },
        "distinct_utc_days": distinct_utc_days,
        "distinct_tasks": distinct_tasks,
        "assessable_opportunities": assessable_opportunities,
        "verified_omissions": verified_omissions,
        "verified_root_count": verified_root_count,
        "displayed_count": displayed_count,
        "model_claimed_count": claimed_int,
        "count_clamped": count_clamped,
        "metrics": {
            "distinct_utc_days": distinct_utc_days,
            "distinct_tasks": distinct_tasks,
            "assessable_opportunities": assessable_opportunities,
            "verified_omissions": verified_omissions,
            "verified_root_count": verified_root_count,
            "displayed_count": displayed_count,
            "model_claimed_count": claimed_int,
            "count_clamped": count_clamped,
        },
        "excluded_events": excluded_events,
        "exclusion_counts": dict(exclusion_counts),
        "canonical_evidence": public_evidence,
        "proposed_explanation": clean_explanation,
        "next_observable_counterexample": clean_counterexample,
        "rejected_personality_labels": rejected_personality_labels,
        "active_constraints": {
            "excluded_root_ids": sorted(excluded_root_ids),
            "allowed_chapter_ids": sorted(allowed_chapter_ids) if allowed_chapter_ids is not None else None,
            "user_correction": latest_user_correction,
            "dismissed_at": to_utc_iso(effective_dismiss_at) if effective_dismiss_at is not None else None,
            "counter_evidence_at": to_utc_iso(effective_counter_at) if effective_counter_at is not None else None,
        },
        "suggestion": suggestion,
    }


async def record_behavior_feedback(
    db: AsyncSession,
    user_id: int,
    *,
    action: str,
    skill_key: str = DEFAULT_SKILL_KEY,
    evidence_root_id: str | None = None,
    allowed_chapter_ids: Sequence[int | str] | None = None,
    note: str = "",
    now_utc: datetime | str | None = None,
) -> dict[str, Any]:
    """Persist user behavior feedback as a `LearningEvent` for immediate next-turn effect."""
    clean_action = str(action or "").strip().lower()
    if clean_action not in VALID_FEEDBACK_ACTIONS:
        raise ValueError(f"Unsupported behavior feedback action: {action!r}")

    clean_skill = str(skill_key or DEFAULT_SKILL_KEY).strip() or DEFAULT_SKILL_KEY
    clean_root = str(evidence_root_id).strip()[:160] if evidence_root_id is not None and str(evidence_root_id).strip() else None
    clean_chapters = (
        [int(c) if str(c).strip().isdigit() else str(c).strip() for c in allowed_chapter_ids if c is not None and str(c).strip()]
        if allowed_chapter_ids is not None
        else None
    )
    clean_note = str(note or "").strip()[:500]
    ts = _resolve_now_utc(now_utc)

    payload: dict[str, Any] = {
        "action": clean_action,
        "skill_key": clean_skill,
        "evidence_root_id": clean_root,
        "allowed_chapter_ids": clean_chapters,
        "note": clean_note,
        "occurred_at": to_utc_iso(ts),
    }
    event = LearningEvent(
        user_id=int(user_id),
        event_type=BEHAVIOR_FEEDBACK_EVENT_TYPE,
        event_category="interaction",
        source="p1_behavior_coach",
        event_data=payload,
        timestamp=to_db_utc(ts),
    )
    db.add(event)
    await db.flush()
    return {
        "id": event.id,
        "event_type": event.event_type,
        "user_id": int(user_id),
        **payload,
    }


async def _load_disputed_source_ids(db: AsyncSession, user_id: int) -> tuple[set[str], list[int]]:
    rows = (
        await db.execute(
            select(QuestionSource.id, QuestionSource.question_id).where(
                QuestionSource.user_id == int(user_id),
                QuestionSource.dispute_state == "disputed",
            )
        )
    ).all()
    disputed_keys: set[str] = set()
    disputed_source_pk_list: list[int] = []
    for src_id, q_id in rows:
        disputed_source_pk_list.append(int(src_id))
        disputed_keys.add(f"question_source_id:{src_id}")
        disputed_keys.add(f"source_id:{src_id}")
        if q_id is not None:
            disputed_keys.add(f"question_id:{q_id}")
    return disputed_keys, sorted(set(disputed_source_pk_list))


async def load_and_evaluate_behavior_summary(
    db: AsyncSession,
    user_id: int,
    *,
    skill_key: str | None = None,
    now_utc: datetime | str | None = None,
    model_claimed_count: int | None = None,
    proposed_explanation: str | None = None,
    next_observable_counterexample: str | None = None,
) -> dict[str, Any]:
    """Load user-scoped events + live disputed sources and evaluate P1-02 behavior summary."""
    disputed_keys, _ = await _load_disputed_source_ids(db, int(user_id))
    rows = list(
        (
            await db.scalars(
                select(LearningEvent)
                .where(LearningEvent.user_id == int(user_id))
                .order_by(LearningEvent.timestamp.asc(), LearningEvent.id.asc())
            )
        ).all()
    )
    candidate_rows: list[LearningEvent] = []
    feedback_rows: list[LearningEvent] = []
    for row in rows:
        if row.event_type == BEHAVIOR_FEEDBACK_EVENT_TYPE:
            feedback_rows.append(row)
        elif row.event_type in {SCAFFOLD_ATTEMPT_EVENT_TYPE, TRANSFER_ATTEMPT_EVENT_TYPE}:
            # Scaffold/transfer events only enter behavior attribution if explicitly tagged as behavior observations.
            data = row.event_data if isinstance(row.event_data, dict) else {}
            if data.get("behavior_observation") is True:
                candidate_rows.append(row)
        else:
            candidate_rows.append(row)

    return evaluate_behavior_candidates(
        candidate_rows,
        disputed_source_ids=disputed_keys,
        user_feedback_events=feedback_rows,
        now_utc=now_utc,
        skill_key=skill_key,
        model_claimed_count=model_claimed_count,
        proposed_explanation=proposed_explanation,
        next_observable_counterexample=next_observable_counterexample,
    )


# ---------------------------------------------------------------------------
# Module 2: P1-03 Five-Level Fading Scaffold State Machine (Acceptance B03)
# ---------------------------------------------------------------------------


def _project_scaffold_ui(level: str, *, routine_reminders_paused: bool) -> dict[str, Any]:
    """Project internal scaffold stage to zero-jargon user-facing UI hint fields."""
    spec = _SCAFFOLD_UI_PROJECTION[level]
    if routine_reminders_paused:
        return {
            "ui_hint_mode": "on_demand_only",
            "hint_text": "",
            "on_demand_hints": list(spec["on_demand_hints"]),
            "help_button_label": "需要提示",
        }
    return {
        "ui_hint_mode": spec["ui_hint_mode"],
        "hint_text": spec["hint_text"],
        "on_demand_hints": list(spec["on_demand_hints"]),
        "help_button_label": "需要提示",
    }


def resolve_scaffold_state(
    attempts: Sequence[Mapping[str, Any] | LearningEvent],
    *,
    discipline_scope: str = DEFAULT_DISCIPLINE_SCOPE,
    skill_key: str = DEFAULT_SKILL_KEY,
    initial_level: str | None = None,
) -> dict[str, Any]:
    """Pure deterministic replay of the 5-level fading scaffold state machine."""
    start_level = str(initial_level or "demo").strip()
    if start_level not in _SCAFFOLD_INDEX:
        raise ValueError(f"Unsupported initial_level: {initial_level!r}; expected one of {SCAFFOLD_LEVELS}")

    target_discipline = str(discipline_scope or DEFAULT_DISCIPLINE_SCOPE).strip().lower() or DEFAULT_DISCIPLINE_SCOPE
    target_skill = str(skill_key or DEFAULT_SKILL_KEY).strip() or DEFAULT_SKILL_KEY

    normalized: list[tuple[datetime, int, dict[str, Any]]] = []
    epoch_min = datetime.min.replace(tzinfo=to_utc(utc_now_db()).tzinfo)
    for idx, raw in enumerate(attempts):
        ev = _coerce_event_mapping(raw)
        ts = parse_utc(ev.get("occurred_at") or ev.get("timestamp") or ev.get("created_at"))
        normalized.append((ts or epoch_min, idx, ev))
    normalized.sort(key=lambda pair: (pair[0], pair[1]))

    current_idx = _SCAFFOLD_INDEX[start_level]
    routine_reminders_paused = False
    pause_reason: str | None = None
    consecutive_independent_failures = 0
    consecutive_delayed_passes = 0
    delayed_pass_tasks: set[str] = set()
    independent_pass_count = 0
    assisted_count = 0
    help_requests_count = 0
    unknown_count = 0
    undelivered_count = 0
    ignored_cross_scope_count = 0
    regressed_count = 0
    regressed = False
    last_help_honored = False
    trace: list[dict[str, Any]] = []

    for _ts, idx, ev in normalized:
        ev_discipline = str(
            ev.get("discipline_scope") or ev.get("discipline") or ev.get("subject") or DEFAULT_DISCIPLINE_SCOPE
        ).strip().lower() or DEFAULT_DISCIPLINE_SCOPE
        ev_skill = str(ev.get("skill_key") or ev.get("behavior_skill") or target_skill).strip() or target_skill

        # Strict cross-discipline & skill isolation
        if ev_discipline != target_discipline or ev_skill != target_skill:
            ignored_cross_scope_count += 1
            continue

        stage_before = SCAFFOLD_LEVELS[current_idx]
        ev_id = str(ev.get("event_id") or ev.get("attempt_id") or ev.get("id") or f"step:{idx}")

        # 1) Undelivered suggestions NEVER affect pass/fail/stage
        if ev.get("delivered") is False or ev.get("actually_shown") is False or ev.get("presented") is False:
            undelivered_count += 1
            trace.append(
                {
                    "event_id": ev_id,
                    "stage_before": stage_before,
                    "stage_after": stage_before,
                    "outcome": "undelivered",
                    "independent_passed": False,
                    "assisted": False,
                    "help_honored": False,
                    "regressed": False,
                }
            )
            continue

        # 2) User refusal / opt-out immediately pauses proactive reminders
        action = str(ev.get("action") or "").strip().lower()
        if ev.get("declined") is True or ev.get("opt_out") is True or action in {"decline", "refuse", "opt_out", "dismiss"}:
            routine_reminders_paused = True
            pause_reason = "user_declined"
            trace.append(
                {
                    "event_id": ev_id,
                    "stage_before": stage_before,
                    "stage_after": stage_before,
                    "outcome": "declined",
                    "independent_passed": False,
                    "assisted": False,
                    "help_honored": False,
                    "regressed": False,
                }
            )
            continue

        if action == "resume" or ev.get("resumed") is True:
            routine_reminders_paused = False
            pause_reason = None
            trace.append(
                {
                    "event_id": ev_id,
                    "stage_before": stage_before,
                    "stage_after": stage_before,
                    "outcome": "resumed",
                    "independent_passed": False,
                    "assisted": False,
                    "help_honored": False,
                    "regressed": False,
                }
            )
            continue

        # 3) Read-only / displayed-no-attempt -> unknown, never mutates mastery or stage
        if (
            ev.get("read_only") is True
            or ev.get("attempted") is False
            or str(ev.get("outcome") or "").strip().lower() in {"read_only", "displayed_no_attempt", "unknown"}
        ):
            unknown_count += 1
            trace.append(
                {
                    "event_id": ev_id,
                    "stage_before": stage_before,
                    "stage_after": stage_before,
                    "outcome": "unknown",
                    "independent_passed": False,
                    "assisted": False,
                    "help_honored": False,
                    "regressed": False,
                }
            )
            continue

        # 4) Help priority: honor immediately, mark assisted, NEVER count as independent_passed
        hint_exp = str(ev.get("hint_exposure") or "none").strip().lower()
        help_requested = bool(ev.get("help_requested") is True or ev.get("hint_used") is True)
        assisted = help_requested or bool(ev.get("assisted") is True) or (hint_exp not in {"", "none"})
        if assisted:
            assisted_count += 1
            if help_requested:
                help_requests_count += 1
                last_help_honored = True
            # Assisted attempt cannot grant independent pass or continue a delayed-independence streak.
            consecutive_delayed_passes = 0
            delayed_pass_tasks.clear()
            trace.append(
                {
                    "event_id": ev_id,
                    "stage_before": stage_before,
                    "stage_after": stage_before,
                    "outcome": "assisted_pass" if ev.get("passed") is True else "assisted",
                    "independent_passed": False,
                    "assisted": True,
                    "help_honored": help_requested,
                    "regressed": False,
                }
            )
            continue

        # 5) Unassisted attempt outcome
        passed = ev.get("passed")
        if passed is None:
            raw_outcome = str(ev.get("outcome") or "").strip().lower()
            if raw_outcome in {"passed", "pass", "correct"}:
                passed = True
            elif raw_outcome in {"failed", "fail", "wrong", "omission"}:
                passed = False
            else:
                unknown_count += 1
                trace.append(
                    {
                        "event_id": ev_id,
                        "stage_before": stage_before,
                        "stage_after": stage_before,
                        "outcome": "unknown",
                        "independent_passed": False,
                        "assisted": False,
                        "help_honored": False,
                        "regressed": False,
                    }
                )
                continue

        step_regressed = False
        step_independent_passed = False

        if passed is True:
            consecutive_independent_failures = 0
            if stage_before in _ASSISTED_ONLY_LEVELS:
                # First 3 levels (demo, explicit_prompt, light_cue) NEVER grant independent_passed.
                current_idx = min(len(SCAFFOLD_LEVELS) - 1, current_idx + 1)
                outcome_label = "scaffold_step_passed"
            elif stage_before == "independent_try":
                step_independent_passed = True
                independent_pass_count += 1
                current_idx = _SCAFFOLD_INDEX["delayed_verify"]
                outcome_label = "independent_passed"
            else:
                # stage_before == "delayed_verify"
                step_independent_passed = True
                independent_pass_count += 1
                outcome_label = "delayed_independent_passed"
                is_delayed = ev.get("is_delayed") is not False
                if is_delayed:
                    consecutive_delayed_passes += 1
                    task_key = _extract_task_key(ev)
                    if task_key is not None:
                        delayed_pass_tasks.add(task_key)
                    if consecutive_delayed_passes >= 2 and len(delayed_pass_tasks) >= 2:
                        routine_reminders_paused = True
                        if pause_reason is None:
                            pause_reason = "mastered_delayed_cross_task"
        else:
            # Failed attempt
            consecutive_delayed_passes = 0
            delayed_pass_tasks.clear()
            comparable = ev.get("comparable") is not False
            if comparable:
                consecutive_independent_failures += 1
                if consecutive_independent_failures >= 2:
                    if current_idx > 0:
                        current_idx -= 1
                        step_regressed = True
                        regressed = True
                        regressed_count += 1
                        if pause_reason == "mastered_delayed_cross_task":
                            routine_reminders_paused = False
                            pause_reason = None
                    consecutive_independent_failures = 0
            outcome_label = "failed"

        trace.append(
            {
                "event_id": ev_id,
                "stage_before": stage_before,
                "stage_after": SCAFFOLD_LEVELS[current_idx],
                "outcome": outcome_label,
                "independent_passed": step_independent_passed,
                "assisted": False,
                "help_honored": False,
                "regressed": step_regressed,
            }
        )

    final_level = SCAFFOLD_LEVELS[current_idx]
    ui_projection = _project_scaffold_ui(final_level, routine_reminders_paused=routine_reminders_paused)

    return {
        "discipline_scope": target_discipline,
        "skill_key": target_skill,
        "initial_level": start_level,
        "level": final_level,
        "level_index": current_idx,
        "ui_hint_mode": ui_projection["ui_hint_mode"],
        "hint_text": ui_projection["hint_text"],
        "on_demand_hints": ui_projection["on_demand_hints"],
        "help_button_label": ui_projection["help_button_label"],
        "routine_reminders_paused": routine_reminders_paused,
        "pause_reason": pause_reason,
        "independent_pass_count": independent_pass_count,
        "assisted_count": assisted_count,
        "help_requests_count": help_requests_count,
        "last_help_honored": last_help_honored,
        "unknown_count": unknown_count,
        "undelivered_count": undelivered_count,
        "ignored_cross_scope_count": ignored_cross_scope_count,
        "consecutive_independent_failures": consecutive_independent_failures,
        "consecutive_delayed_passes": consecutive_delayed_passes,
        "delayed_pass_distinct_tasks": len(delayed_pass_tasks),
        "regressed": regressed,
        "regressed_count": regressed_count,
        "trace": trace,
    }


async def record_scaffold_event(
    db: AsyncSession,
    user_id: int,
    *,
    discipline_scope: str = DEFAULT_DISCIPLINE_SCOPE,
    skill_key: str = DEFAULT_SKILL_KEY,
    stage: str | None = None,
    delivered: bool = True,
    attempted: bool = True,
    read_only: bool = False,
    passed: bool | None = None,
    help_requested: bool = False,
    hint_used: bool = False,
    hint_exposure: str = "none",
    declined: bool = False,
    opt_out: bool = False,
    comparable: bool = True,
    is_delayed: bool | None = None,
    action: str | None = None,
    task_id: int | str | None = None,
    material_id: int | None = None,
    chapter_id: int | None = None,
    session_id: str | None = None,
    source_id: int | str | None = None,
    attempt_id: str | None = None,
    now_utc: datetime | str | None = None,
) -> dict[str, Any]:
    """Append one `p1.scaffold.attempt` `LearningEvent` for deterministic replay."""
    if stage is not None and stage not in _SCAFFOLD_INDEX:
        raise ValueError(f"Unsupported scaffold stage: {stage!r}")
    ts = _resolve_now_utc(now_utc)
    clean_discipline = str(discipline_scope or DEFAULT_DISCIPLINE_SCOPE).strip().lower() or DEFAULT_DISCIPLINE_SCOPE
    clean_skill = str(skill_key or DEFAULT_SKILL_KEY).strip() or DEFAULT_SKILL_KEY
    clean_hint = str(hint_exposure or "none").strip().lower() or "none"

    payload: dict[str, Any] = {
        "discipline_scope": clean_discipline,
        "skill_key": clean_skill,
        "stage": stage,
        "delivered": bool(delivered),
        "attempted": bool(attempted),
        "read_only": bool(read_only),
        "passed": passed,
        "help_requested": bool(help_requested),
        "hint_used": bool(hint_used),
        "hint_exposure": clean_hint,
        "declined": bool(declined),
        "opt_out": bool(opt_out),
        "comparable": bool(comparable),
        "is_delayed": is_delayed,
        "action": str(action).strip().lower() if action else None,
        "task_id": task_id,
        "material_id": material_id,
        "chapter_id": chapter_id,
        "session_id": session_id,
        "source_id": source_id,
        "attempt_id": attempt_id,
        "occurred_at": to_utc_iso(ts),
    }

    int_task_id = int(task_id) if isinstance(task_id, int) or (isinstance(task_id, str) and task_id.isdigit()) else None
    event = LearningEvent(
        user_id=int(user_id),
        event_type=SCAFFOLD_ATTEMPT_EVENT_TYPE,
        event_category="practice",
        source="p1_behavior_coach",
        event_data=payload,
        timestamp=to_db_utc(ts),
        material_id=material_id,
        chapter_id=chapter_id,
        task_id=int_task_id,
        session_id=str(session_id)[:50] if session_id is not None else None,
    )
    db.add(event)
    await db.flush()
    return {
        "id": event.id,
        "event_type": event.event_type,
        "user_id": int(user_id),
        **payload,
    }


# ---------------------------------------------------------------------------
# Module 3: P1-04 Exact UTC 48h Retest, Joint 7-Day x Novel Transfer & Summary
# ---------------------------------------------------------------------------


def evaluate_exact_utc_retest(
    *,
    original_assessment_at: datetime | str | None = None,
    remediation_completed_at: datetime | str | None = None,
    latest_relevant_help_at: datetime | str | None = None,
    now_utc: datetime | str | None = None,
) -> dict[str, Any]:
    """Compute exact UTC elapsed interval from the latest anchor (never calendar days)."""
    now_dt = _resolve_now_utc(now_utc)
    # Priority order on exact tie: help > remediation > original assessment.
    anchors: list[tuple[datetime, int, str]] = []
    for priority, name, raw_val in (
        (1, "original_assessment", original_assessment_at),
        (2, "remediation_completed", remediation_completed_at),
        (3, "latest_relevant_help", latest_relevant_help_at),
    ):
        parsed = parse_utc(raw_val)
        if parsed is not None:
            anchors.append((parsed, priority, name))

    if not anchors:
        return {
            "status": "unknown",
            "meets_48h_no_help": False,
            "elapsed_utc_seconds": None,
            "elapsed_utc_hours": None,
            "remaining_utc_seconds": None,
            "anchor_source": None,
            "anchor_at": None,
            "evaluated_at": to_utc_iso(now_dt),
            "badge_label": "间隔待确认",
        }

    anchor_utc, _prio, anchor_source = max(anchors, key=lambda item: (item[0], item[1]))
    elapsed_seconds = (now_dt - anchor_utc).total_seconds()
    if elapsed_seconds < 0:
        return {
            "status": "unknown",
            "meets_48h_no_help": False,
            "elapsed_utc_seconds": round(elapsed_seconds, 3),
            "elapsed_utc_hours": round(elapsed_seconds / 3600.0, 4),
            "remaining_utc_seconds": None,
            "anchor_source": anchor_source,
            "anchor_at": to_utc_iso(anchor_utc),
            "evaluated_at": to_utc_iso(now_dt),
            "badge_label": "间隔待确认",
        }

    elapsed_hours = elapsed_seconds / 3600.0
    meets_48h = elapsed_seconds >= EXACT_RETEST_MIN_SECONDS
    if meets_48h:
        status = "ready_48h_independent"
        badge_label = "独立复测"
    elif elapsed_hours < 1.0:
        status = "cooling_down"
        badge_label = "距上次提示不足 1 小时"
    else:
        status = "cooling_down"
        badge_label = f"距上次提示 {int(elapsed_hours)} 小时"

    return {
        "status": status,
        "meets_48h_no_help": meets_48h,
        "elapsed_utc_seconds": round(elapsed_seconds, 3),
        "elapsed_utc_hours": round(elapsed_hours, 4),
        "remaining_utc_seconds": 0.0 if meets_48h else round(max(0.0, EXACT_RETEST_MIN_SECONDS - elapsed_seconds), 3),
        "anchor_source": anchor_source,
        "anchor_at": to_utc_iso(anchor_utc),
        "evaluated_at": to_utc_iso(now_dt),
        "badge_label": badge_label,
    }


def evaluate_joint_seven_day_novel_transfer(
    attempts: Sequence[Mapping[str, Any] | LearningEvent],
    *,
    disputed_source_ids: Iterable[int | str] = (),
) -> dict[str, Any]:
    """Count ONLY single attempts that jointly satisfy 7-day different-item AND strict novel."""
    disputed_ids = _normalize_id_set(disputed_source_ids)
    seen_attempt_keys: set[str] = set()
    qualifying_attempt_ids: list[str] = []

    joint_pass_count = 0
    seven_day_different_item_only_count = 0
    strict_novel_only_count = 0
    disputed_or_revoked_count = 0
    assisted_or_failed_count = 0
    total_evaluated = 0

    for idx, raw in enumerate(attempts):
        ev = _coerce_event_mapping(raw)
        total_evaluated += 1
        attempt_key = str(ev.get("attempt_id") or ev.get("event_id") or ev.get("id") or f"idx:{idx}").strip()
        if attempt_key in seen_attempt_keys:
            continue
        seen_attempt_keys.add(attempt_key)

        # 1) Exclude disputed or revoked sources/attempts
        if (
            ev.get("revoked") is True
            or ev.get("disputed") is True
            or ev.get("question_disputed") is True
            or str(ev.get("dispute_state") or "").strip().lower() == "disputed"
            or _matches_source_id_set(ev, disputed_ids)
        ):
            disputed_or_revoked_count += 1
            continue

        # 2) Unassisted pass required
        passed = ev.get("passed") is True
        hint_exposure = str(ev.get("hint_exposure") or "unknown").strip().lower()
        unassisted = (
            hint_exposure == "none"
            and ev.get("answer_without_hints") is not False
            and ev.get("assisted") is not True
            and ev.get("hint_used") is not True
            and ev.get("help_requested") is not True
        )
        if not (passed and unassisted):
            assisted_or_failed_count += 1
            continue

        # 3) Exact UTC 7-day different-item check on THIS attempt
        is_diff_raw = ev.get("is_different_item")
        if is_diff_raw is not None:
            is_different_item = is_diff_raw is True
        else:
            prior_item = ev.get("prior_item_id") or ev.get("prior_question_id")
            curr_item = ev.get("item_id") or ev.get("question_id")
            is_different_item = (
                prior_item is not None
                and curr_item is not None
                and str(prior_item).strip() != ""
                and str(curr_item).strip() != ""
                and str(prior_item).strip() != str(curr_item).strip()
            )

        attempted_utc = parse_utc(
            ev.get("attempted_at") or ev.get("completed_at") or ev.get("occurred_at") or ev.get("timestamp")
        )
        prior_utc = parse_utc(
            ev.get("prior_anchor_at") or ev.get("prior_passed_at") or ev.get("prior_assessment_at") or ev.get("baseline_at")
        )
        elapsed_seconds: float | None = None
        if attempted_utc is not None and prior_utc is not None:
            elapsed_seconds = (attempted_utc - prior_utc).total_seconds()
        elif ev.get("elapsed_utc_seconds") is not None:
            try:
                elapsed_seconds = float(ev["elapsed_utc_seconds"])
            except (TypeError, ValueError):
                elapsed_seconds = None
        elif ev.get("elapsed_utc_days") is not None:
            try:
                elapsed_seconds = float(ev["elapsed_utc_days"]) * 86400.0
            except (TypeError, ValueError):
                elapsed_seconds = None

        meets_seven_day_different = (
            is_different_item
            and elapsed_seconds is not None
            and elapsed_seconds >= SEVEN_DAY_TRANSFER_MIN_SECONDS
        )

        # 4) Strict novel scenario check on THIS SAME attempt
        scenario_level = str(
            ev.get("scenario_level") or ev.get("transfer_level") or ev.get("scenario_novelty") or ""
        ).strip().lower()
        prior_exposed = bool(ev.get("prior_exposure_seen") or ev.get("already_seen"))
        exposure_blocked = ev.get("exposure_verified") is False
        meets_strict_novel = (
            scenario_level in STRICT_NOVEL_SCENARIO_LEVELS
            and not prior_exposed
            and not exposure_blocked
        )

        if meets_seven_day_different and meets_strict_novel:
            joint_pass_count += 1
            qualifying_attempt_ids.append(attempt_key)
        elif meets_seven_day_different:
            seven_day_different_item_only_count += 1
        elif meets_strict_novel:
            strict_novel_only_count += 1

    return {
        "label": "七日异题陌生情境联合通过",
        "joint_pass_count": joint_pass_count,
        "qualifying_attempt_ids": qualifying_attempt_ids,
        "seven_day_different_item_only_count": seven_day_different_item_only_count,
        "strict_novel_only_count": strict_novel_only_count,
        "disputed_or_revoked_count": disputed_or_revoked_count,
        "assisted_or_failed_count": assisted_or_failed_count,
        "total_evaluated": total_evaluated,
    }


def _build_factual_before_after_summary(
    *,
    behavior_summary: Mapping[str, Any],
    scaffold_state: Mapping[str, Any],
    retest_status: Mapping[str, Any],
    joint_transfer: Mapping[str, Any],
    verified_independent_retest_count: int,
) -> dict[str, Any]:
    """Build strictly fact-grounded 4-part feedback without fabricating improvement."""
    evidence = list(behavior_summary.get("canonical_evidence") or [])
    omissions = [it for it in evidence if it.get("verified_omission")]
    clean_passes = [it for it in evidence if it.get("unassisted_clean_pass")]

    if omissions and omissions[-1].get("user_answer"):
        what_was_answered = f"最近一次遗漏条件的原答记录：「{str(omissions[-1]['user_answer'])[:80]}」"
    elif evidence and evidence[-1].get("user_answer"):
        what_was_answered = f"最近一次原答记录：「{str(evidence[-1]['user_answer'])[:80]}」"
    else:
        what_was_answered = "暂无可回溯的原始作答记录。"

    has_comparable_before_after = bool(omissions and (clean_passes or verified_independent_retest_count > 0))
    if joint_transfer.get("joint_pass_count", 0) > 0:
        what_can_do_now = f"已完成 {joint_transfer['joint_pass_count']} 次满七日异题且陌生情境的独立作答。"
    elif verified_independent_retest_count > 0:
        what_can_do_now = f"已完成 {verified_independent_retest_count} 次无提示独立复测通过。"
    elif clean_passes:
        what_can_do_now = f"已有 {len(clean_passes)} 次无提示核对条件后独立答对的记录。"
    else:
        what_can_do_now = "目前尚未观察到无提示条件下的独立通过记录（仅呈事实，不做推断）。"

    if not retest_status.get("meets_48h_no_help"):
        unverified_step = f"尚未完成停止帮助满 48 小时的独立复测（当前状态：{retest_status.get('badge_label')}）。"
    elif joint_transfer.get("joint_pass_count", 0) == 0:
        unverified_step = "尚未完成满七日异题且陌生情境的联合独立迁移验证。"
    else:
        unverified_step = "当前关键验证节点均已有独立证据记录。"

    if scaffold_state.get("routine_reminders_paused"):
        next_practice_step = "常规提醒已暂停；你可以随时主动发起一道新题做抽查。"
    elif retest_status.get("meets_48h_no_help"):
        next_practice_step = "现在已满 48 小时无提示间隔，可直接做一道独立复测题验证。"
    elif scaffold_state.get("hint_text"):
        next_practice_step = f"下一题练习时试试：{scaffold_state['hint_text']}"
    else:
        next_practice_step = "下一题尝试独立作答，不确定时再点「需要提示」。"

    return {
        "has_comparable_before_after": has_comparable_before_after,
        "what_was_answered": what_was_answered,
        "what_can_do_now": what_can_do_now,
        "unverified_step": unverified_step,
        "next_practice_step": next_practice_step,
    }


async def build_p1_behavior_summary(
    db: AsyncSession,
    user_id: int,
    *,
    skill_key: str | None = None,
    discipline_scope: str = DEFAULT_DISCIPLINE_SCOPE,
    now_utc: datetime | str | None = None,
    initial_scaffold_level: str | None = None,
    model_claimed_count: int | None = None,
    proposed_explanation: str | None = None,
    next_observable_counterexample: str | None = None,
) -> dict[str, Any]:
    """Build the unified P1 behavior coach summary, syncing live QuestionSource disputes."""
    uid = int(user_id)
    now_dt = _resolve_now_utc(now_utc)
    target_skill = str(skill_key or DEFAULT_SKILL_KEY).strip() or DEFAULT_SKILL_KEY
    target_discipline = str(discipline_scope or DEFAULT_DISCIPLINE_SCOPE).strip().lower() or DEFAULT_DISCIPLINE_SCOPE

    disputed_keys, disputed_source_pk_list = await _load_disputed_source_ids(db, uid)

    all_events = list(
        (
            await db.scalars(
                select(LearningEvent)
                .where(LearningEvent.user_id == uid)
                .order_by(LearningEvent.timestamp.asc(), LearningEvent.id.asc())
            )
        ).all()
    )

    behavior_candidates: list[LearningEvent] = []
    behavior_feedback: list[LearningEvent] = []
    scaffold_events: list[LearningEvent] = []
    transfer_attempts: list[dict[str, Any]] = []

    latest_assessment_at: datetime | None = None
    latest_remediation_at: datetime | None = None
    latest_help_at: datetime | None = None

    def _update_max(current: datetime | None, candidate: datetime | None) -> datetime | None:
        if candidate is None:
            return current
        if current is None or candidate > current:
            return candidate
        return current

    for row in all_events:
        ev = _coerce_event_mapping(row)
        ev_type = str(row.event_type or "").strip()
        ev_ts = parse_utc(ev.get("occurred_at") or ev.get("timestamp") or row.timestamp)

        if ev_type == BEHAVIOR_FEEDBACK_EVENT_TYPE:
            behavior_feedback.append(row)
            continue

        if ev_type == SCAFFOLD_ATTEMPT_EVENT_TYPE:
            scaffold_events.append(row)
            if ev.get("help_requested") is True or ev.get("hint_used") is True or str(ev.get("hint_exposure") or "none").strip().lower() not in {"", "none"}:
                latest_help_at = _update_max(latest_help_at, ev_ts)
            if ev.get("behavior_observation") is True:
                behavior_candidates.append(row)
            continue

        if ev_type in _HELP_EVENT_TYPES:
            latest_help_at = _update_max(latest_help_at, ev_ts)
            continue

        if ev_type in _REMEDIATION_EVENT_TYPES:
            latest_remediation_at = _update_max(latest_remediation_at, ev_ts)
            continue

        # Check help / remediation / assessment timestamps on practice events too
        hint_val = str(ev.get("hint_exposure") or "none").strip().lower()
        if ev.get("help_requested") is True or ev.get("hint_used") is True or hint_val not in {"", "none"}:
            latest_help_at = _update_max(latest_help_at, ev_ts)
        if ev.get("remediation_completed_at") is not None:
            latest_remediation_at = _update_max(latest_remediation_at, parse_utc(ev.get("remediation_completed_at")))
        if ev.get("original_assessment_at") is not None:
            latest_assessment_at = _update_max(latest_assessment_at, parse_utc(ev.get("original_assessment_at")))
        if ev.get("latest_relevant_help_at") is not None:
            latest_help_at = _update_max(latest_help_at, parse_utc(ev.get("latest_relevant_help_at")))

        if ev_type in {TRANSFER_ATTEMPT_EVENT_TYPE, "outcome.objective_assessed", "retest.completed"} or any(
            k in ev for k in ("scenario_level", "transfer_level", "scenario_novelty", "is_different_item")
        ):
            transfer_attempts.append(ev)

        if ev_type != TRANSFER_ATTEMPT_EVENT_TYPE or ev.get("behavior_observation") is True:
            behavior_candidates.append(row)

    # Load user's OutcomeRetest + OutputEvaluation records (read-only; never mutating history)
    retests = list(
        (
            await db.scalars(
                select(OutcomeRetest)
                .where(OutcomeRetest.user_id == uid)
                .order_by(OutcomeRetest.created_at.asc(), OutcomeRetest.id.asc())
            )
        ).all()
    )
    eval_ids = [int(r.evaluation_id) for r in retests if r.evaluation_id is not None]
    eval_created_by_id: dict[int, datetime] = {}
    if eval_ids:
        eval_rows = (
            await db.execute(
                select(OutputEvaluation.id, OutputEvaluation.created_at).where(
                    OutputEvaluation.user_id == uid,
                    OutputEvaluation.id.in_(eval_ids),
                )
            )
        ).all()
        for eid, created_at in eval_rows:
            parsed = parse_utc(created_at)
            if parsed is not None:
                eval_created_by_id[int(eid)] = parsed

    verified_independent_retest_count = 0
    excluded_disputed_retest_count = 0
    for rt in retests:
        src_ref = rt.source_ref if isinstance(rt.source_ref, dict) else {}
        is_rt_disputed = _matches_source_id_set({"question_id": rt.question_id, "source_ref": src_ref}, disputed_keys)

        orig_eval_ts = eval_created_by_id.get(int(rt.evaluation_id)) if rt.evaluation_id is not None else None
        latest_assessment_at = _update_max(latest_assessment_at, orig_eval_ts or parse_utc(rt.created_at))
        if src_ref.get("remediation_completed_at") is not None:
            latest_remediation_at = _update_max(latest_remediation_at, parse_utc(src_ref.get("remediation_completed_at")))
        if src_ref.get("latest_relevant_help_at") is not None:
            latest_help_at = _update_max(latest_help_at, parse_utc(src_ref.get("latest_relevant_help_at")))

        if rt.completed_at is not None and rt.status in {"passed", "failed"}:
            if is_rt_disputed:
                excluded_disputed_retest_count += 1
            elif rt.status == "passed" and rt.answer_without_hints is True:
                verified_independent_retest_count += 1

            # Project OutcomeRetest into transfer evaluator when scenario metadata is present.
            if any(k in src_ref for k in ("scenario_level", "transfer_level", "scenario_novelty", "is_different_item")):
                transfer_attempts.append(
                    {
                        "attempt_id": f"retest:{rt.id}",
                        "question_id": rt.question_id,
                        "source_ref": src_ref,
                        "passed": rt.status == "passed",
                        "hint_exposure": "none" if rt.answer_without_hints is True else "assisted",
                        "answer_without_hints": rt.answer_without_hints,
                        "attempted_at": rt.completed_at,
                        "prior_anchor_at": src_ref.get("prior_anchor_at") or orig_eval_ts or rt.created_at,
                        "is_different_item": src_ref.get("is_different_item"),
                        "scenario_level": (
                            src_ref.get("scenario_level")
                            or src_ref.get("transfer_level")
                            or src_ref.get("scenario_novelty")
                        ),
                        "disputed": is_rt_disputed,
                    }
                )

    # Load user's WrongQuestion rows (never deleting raw rows; sync active vs disputed counts)
    wrong_questions = list(
        (
            await db.scalars(
                select(WrongQuestion).where(WrongQuestion.user_id == uid)
            )
        ).all()
    )
    active_wrong_question_count = 0
    excluded_disputed_wrong_question_count = 0
    for wq in wrong_questions:
        if wq.retracted_at is not None:
            continue
        if _matches_source_id_set({"question_id": wq.question_id}, disputed_keys):
            excluded_disputed_wrong_question_count += 1
        else:
            active_wrong_question_count += 1

    # Evaluate all 3 P1 modules cohesively
    proactive_suggestion = evaluate_behavior_candidates(
        behavior_candidates,
        disputed_source_ids=disputed_keys,
        user_feedback_events=behavior_feedback,
        now_utc=now_dt,
        skill_key=target_skill,
        model_claimed_count=model_claimed_count,
        proposed_explanation=proposed_explanation,
        next_observable_counterexample=next_observable_counterexample,
    )
    scaffold_hint = resolve_scaffold_state(
        scaffold_events,
        discipline_scope=target_discipline,
        skill_key=target_skill,
        initial_level=initial_scaffold_level,
    )
    exact_retest = evaluate_exact_utc_retest(
        original_assessment_at=latest_assessment_at,
        remediation_completed_at=latest_remediation_at,
        latest_relevant_help_at=latest_help_at,
        now_utc=now_dt,
    )
    joint_transfer = evaluate_joint_seven_day_novel_transfer(
        transfer_attempts,
        disputed_source_ids=disputed_keys,
    )
    retest_status = {
        **exact_retest,
        "joint_seven_day_novel_transfer": joint_transfer,
    }
    before_after_facts = _build_factual_before_after_summary(
        behavior_summary=proactive_suggestion,
        scaffold_state=scaffold_hint,
        retest_status=retest_status,
        joint_transfer=joint_transfer,
        verified_independent_retest_count=verified_independent_retest_count,
    )

    report_signals = {
        "disputed_source_ids": disputed_source_pk_list,
        "disputed_count": len(disputed_source_pk_list),
        "active_wrong_question_count": active_wrong_question_count,
        "excluded_disputed_wrong_question_count": excluded_disputed_wrong_question_count,
        "verified_independent_retest_count": verified_independent_retest_count,
        "excluded_disputed_retest_count": excluded_disputed_retest_count,
        "joint_seven_day_novel_pass_count": joint_transfer["joint_pass_count"],
        "verified_behavior_root_count": proactive_suggestion["verified_root_count"],
        "verified_behavior_omissions": proactive_suggestion["verified_omissions"],
        "raw_history_preserved": True,
        "before_after_facts": before_after_facts,
    }

    return {
        "user_id": uid,
        "skill_key": target_skill,
        "discipline_scope": target_discipline,
        "generated_at": to_utc_iso(now_dt),
        "proactive_suggestion": proactive_suggestion,
        "scaffold_hint": scaffold_hint,
        "retest_status": retest_status,
        "report_signals": report_signals,
    }
