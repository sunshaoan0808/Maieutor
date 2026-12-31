"""Omniscient read tools & governed write-draft executors for the Maieutor Coach.

Permission Constitution:
- Tier 1 (Read-Only): Full owner-scoped awareness of memories, Learner DNA,
  immutable study history (pomodoros/quizzes/handoffs/daily stats), workspace
  catalog (materials folder tree + distillation + notes), full note content,
  and Anki review cards (including leech detection).
- Tier 2 (Governed Write Drafts): User-confirmed mutations for malleable
  artifacts only (memories, Learner DNA, notes, material folders, flashcard
  content, wrong-question reflections, uncompleted tasks).
- Tier 3 (Immutable Learning Facts): Historical pomodoros, quiz scores, FSRS
  scheduling stats, daily stats, and completed tasks are permanently read-only.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
import json
import re
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.agent import AgentJob
from app.models.anki import AnkiCard
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.learning_handoff import LearningHandoff
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.memory import MemoryDeclaration, UserMemory
from app.models.note import Note, NoteLink
from app.models.pomodoro import DailyStat, Pomodoro
from app.models.question import Question, QuizRecord, WrongQuestion
from app.services.learner_dna_distillation_service import (
    LEARNER_DNA_AGENT,
    LEARNER_DNA_MEMORY_KEY,
    assess_learner_dna_eligibility,
    get_learner_dna,
    maybe_queue_learner_dna_distillation,
    queue_learner_dna_distillation,
    update_learner_dna,
)
from app.services.learning_event_service import record_learning_event
from app.services.material_auto_filing_service import FOLDER_SEP, split_material_title
from app.services.memory_compaction_service import (
    apply_compaction_proposal,
    dismiss_compaction,
    list_compaction_proposals,
)
from app.services.memory_decision_policy import HIDDEN_MEMORY_KEYS
from app.services.memory_declaration_service import (
    expire_memory_facts,
    invalidate_derived_memory_profiles,
    list_memory_conflicts,
    record_manual_memory_declaration,
    sync_memory_declaration_review_status,
)
from app.services.review_auto_tag_service import join_tags, normalize_category, normalize_error_type
from app.services.review_stats import review_period_bounds
from app.utils.mutation_lock import lock_user_mutation
from app.utils.sync import flush_sync_mutation
from app.utils.utc import to_utc, to_utc_iso, utc_now_db

IMMUTABLE_FACT_NOTICE = "客观学习历史记录永久只读，严禁篡改或伪造"
LEARNER_DNA_AUTONOMY_NOTICE = (
    "学习 DNA 由后台根据真实学习互动与长期记忆自动静默提纯演进，无需用户逐条审批；"
    "仅当你主动想纠偏、补充偏好或立即重算时，可通过受控草案修订（支持版本回退）。"
)
FSRS_READ_ONLY_NOTICE = (
    "FSRS/SM-2 复习排程与记忆曲线统计为永久只读客观事实；"
    "如需优化题面、答案、提示或牌组，请使用 update_review_card（绝不改动复习排程）。"
)

OMNISCIENT_READ_TOOL_NAMES = frozenset({
    "inspect_memory_system",
    "inspect_learner_dna",
    "inspect_study_records",
    "browse_workspace_catalog",
    "read_note",
    "browse_review_cards",
    "inspect_question_distillation",
})

OMNISCIENT_WRITE_DRAFT_INTENTS = frozenset({
    "manage_memories",
    "update_learner_dna",
    "update_note",
    "organize_materials",
    "update_review_card",
    "update_wrong_question",
    "update_task",
    "update_material_distillation",
    "report_question_dispute",
    "update_goal",
})

_ILLEGAL_FOLDER_CHARS_RE = re.compile(r'[\x00-\x1f<>:"\\|?*]+')
_PRIORITY_LABEL_ZH = {"high": "高", "medium": "中", "low": "低"}
_PRIORITY_TAG_RE = re.compile(r"(?:^|\n)\[优先级:\s*[^\]]+\]\s*")
_REVIEW_NOTE_BLOCK_RE = re.compile(r"(?:^|\n\n)\[复盘笔记\]\s*[\s\S]*$")


class ImmutableLearningFactError(HTTPException, ValueError):
    """Raised when an operation attempts to alter an immutable historical learning fact.

    Inherits from both ``HTTPException`` (409 Conflict for HTTP callers) and
    ``ValueError`` (for direct service/unit callers).
    """

    def __init__(self, detail: str, status_code: int = 409) -> None:
        HTTPException.__init__(self, status_code=status_code, detail=detail)
        ValueError.__init__(self, detail)


def _collapse_text(value: Any, max_len: int) -> str:
    return " ".join(str(value or "").split()).strip()[:max_len]


def _safe_json_loads(raw: Any, fallback: Any) -> Any:
    if raw is None:
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return fallback


def _parse_note_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    parsed = _safe_json_loads(raw, None)
    if isinstance(parsed, list):
        return [str(item).strip() for item in parsed if str(item or "").strip()]
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def _is_hidden_or_system_memory(row: UserMemory) -> bool:
    key = str(row.memory_key or "").strip()
    if key in HIDDEN_MEMORY_KEYS or key == LEARNER_DNA_MEMORY_KEY:
        return True
    if key.startswith("agent_learning_profile"):
        return True
    if str(row.category or "").strip() in {"system", "coach_feedback"}:
        return True
    if str(row.memory_type or "").strip() == "profile":
        return True
    return False


def _extract_sighting_count(evidence_raw: str | None) -> int:
    parsed = _safe_json_loads(evidence_raw, None)
    if isinstance(parsed, dict):
        for field in ("sighting_count", "sightings", "count"):
            val = parsed.get(field)
            if isinstance(val, int) and val >= 1:
                return val
    elif isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, dict):
                val = item.get("sighting_count") or item.get("sightings")
                if isinstance(val, int) and val >= 1:
                    return val
        if parsed:
            return len(parsed)
    return 1


def _normalize_target_folder(raw: str | None) -> str:
    cleaned = str(raw or "").strip().replace("\\", "/")
    if not cleaned or cleaned in {"/", "根目录", "root", "ROOT"}:
        return ""
    parts = [p.strip() for p in re.split(r"\s*/\s*", cleaned) if p.strip()]
    safe_parts: list[str] = []
    for part in parts:
        seg = _ILLEGAL_FOLDER_CHARS_RE.sub("", part).strip(" .")
        if not seg or seg in {".", ".."}:
            continue
        safe_parts.append(seg[:40].strip())
        if len(safe_parts) >= 3:
            break
    return FOLDER_SEP.join(safe_parts)


def _compose_organized_title(folder_path: str, leaf_name: str) -> str:
    clean_leaf = _collapse_text(leaf_name, 160)
    if not folder_path:
        return clean_leaf[:200]
    combined = f"{folder_path}{FOLDER_SEP}{clean_leaf}"
    if len(combined) <= 200:
        return combined
    room = max(12, 200 - len(folder_path) - len(FOLDER_SEP))
    return f"{folder_path}{FOLDER_SEP}{clean_leaf[:room].rstrip()}"


def _is_expired_at(expires_at: datetime | None, now: datetime) -> bool:
    if expires_at is None:
        return False
    return expires_at.replace(tzinfo=None) <= now.replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Tier 1: Omniscient Read-Only Tools
# ---------------------------------------------------------------------------


async def execute_inspect_memory_system(
    db: AsyncSession,
    user_id: int,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Read-only full health audit of the learner's long-term memory system."""
    uid = int(user_id)
    include_tentative = bool(args.get("include_tentative", True))
    include_proposals = bool(args.get("include_proposals", True))
    limit = max(1, min(int(args.get("limit", 40)), 80))
    now = utc_now_db()

    rows = list(
        (
            await db.scalars(
                select(UserMemory)
                .where(
                    UserMemory.user_id == uid,
                    UserMemory.status != "merged",
                )
                .order_by(
                    UserMemory.is_locked.desc(),
                    UserMemory.last_seen_at.desc(),
                    UserMemory.id.desc(),
                )
            )
        ).all()
    )

    visible = [r for r in rows if not _is_hidden_or_system_memory(r)]

    active_rows: list[UserMemory] = []
    tentative_rows: list[UserMemory] = []
    staged_rows: list[UserMemory] = []
    by_category: dict[str, int] = defaultdict(int)
    by_status: dict[str, int] = defaultdict(int)
    locked_count = 0

    for row in visible:
        status = str(row.status or "active").strip().lower()
        review_status = str(row.review_status or "confirmed").strip().lower()
        expired = _is_expired_at(row.expires_at, now)

        if expired and status in {"active", "tentative", "staged"}:
            by_status["expired"] += 1
            continue

        if status == "tentative" or review_status == "tentative":
            by_status["tentative"] += 1
            tentative_rows.append(row)
        elif status == "staged" or review_status == "staged":
            by_status["staged"] += 1
            staged_rows.append(row)
        elif status == "active" and review_status == "confirmed":
            by_status["active_confirmed"] += 1
            active_rows.append(row)
            cat = str(row.category or "preference").strip() or "preference"
            by_category[cat] += 1
            if int(row.is_locked or 0) == 1:
                locked_count += 1
        else:
            by_status[status or "other"] += 1

    def _serialize_active(row: UserMemory) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "memory_key": row.memory_key,
            "memory_value": row.memory_value,
            "category": row.category or "preference",
            "confidence": round(float(row.confidence or 0.0), 3),
            "is_locked": bool(int(row.is_locked or 0)),
            "confirmed_by": row.confirmed_by,
            "memory_kind": row.memory_kind,
            "material_id": row.material_id,
            "recall_count": int(row.recall_count or 0),
            "updated_at": to_utc_iso(row.updated_at or row.last_seen_at),
        }

    def _serialize_tentative(row: UserMemory) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "memory_key": row.memory_key,
            "memory_value": row.memory_value,
            "category": row.category or "preference",
            "confidence": round(float(row.confidence or 0.0), 3),
            "sighting_count": _extract_sighting_count(row.evidence),
            "expires_at": to_utc_iso(row.expires_at) if row.expires_at else None,
            "updated_at": to_utc_iso(row.updated_at or row.last_seen_at),
        }

    def _serialize_staged(row: UserMemory) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "memory_key": row.memory_key,
            "memory_value": row.memory_value,
            "category": row.category or "preference",
            "confidence": round(float(row.confidence or 0.0), 3),
            "is_locked": bool(int(row.is_locked or 0)),
            "updated_at": to_utc_iso(row.updated_at or row.last_seen_at),
        }

    pending_proposals: list[dict[str, Any]] = []
    if include_proposals:
        compaction = await list_compaction_proposals(db, uid)
        pending_proposals = list(compaction.get("proposals") or [])[:limit]
    else:
        compaction = await list_compaction_proposals(db, uid)
    pending_proposals_total = len(compaction.get("proposals") or [])

    unresolved_conflicts = await list_memory_conflicts(db, user_id=uid)

    # Effective instruction overview: how the Coach currently reads confirmed memories
    effective_by_cat: dict[str, list[str]] = defaultdict(list)
    for row in active_rows[:30]:
        cat = str(row.category or "preference").strip() or "preference"
        prefix = "[锁定] " if int(row.is_locked or 0) == 1 else ""
        if len(effective_by_cat[cat]) < 8:
            effective_by_cat[cat].append(f"{prefix}{_collapse_text(row.memory_value, 160)}")

    return {
        "summary": {
            "total_visible": len(visible),
            "active_confirmed_count": len(active_rows),
            "locked_count": locked_count,
            "tentative_count": len(tentative_rows),
            "staged_count": len(staged_rows),
            "pending_proposals_count": pending_proposals_total,
            "unresolved_conflicts_count": len(unresolved_conflicts),
            "by_category": dict(by_category),
            "by_status": dict(by_status),
        },
        "active_memories": [_serialize_active(r) for r in active_rows[:limit]],
        "tentative_memories": (
            [_serialize_tentative(r) for r in tentative_rows[:limit]]
            if include_tentative
            else []
        ),
        "staged_memories": [_serialize_staged(r) for r in staged_rows[:limit]],
        "pending_proposals": pending_proposals,
        "unresolved_conflicts": unresolved_conflicts[:limit],
        "effective_instructions_overview": {
            "effective_count": len(active_rows),
            "by_category": dict(effective_by_cat),
        },
    }


async def execute_inspect_learner_dna(
    db: AsyncSession,
    user_id: int,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Read-only deep inspection of Learner DNA, version, and eligibility readiness."""
    uid = int(user_id)
    include_prompt = bool(args.get("include_rendered_prompt", False))
    dna_data = await get_learner_dna(db, uid)
    eligibility = await assess_learner_dna_eligibility(db, uid)

    job_status = await db.scalar(
        select(AgentJob.status)
        .where(
            AgentJob.user_id == uid,
            AgentJob.agent == LEARNER_DNA_AGENT,
            AgentJob.status.in_(("pending", "running")),
        )
        .order_by(AgentJob.id.desc())
        .limit(1)
    )

    dna_payload = (dna_data or {}).get("dna")
    version = int((dna_payload or {}).get("version") or 0)
    result: dict[str, Any] = {
        "has_dna": dna_data is not None,
        "version": version,
        "updated_at": (dna_data or {}).get("updated_at"),
        "edited_by_user_at": (dna_data or {}).get("edited_by_user_at"),
        "user_edited_fields": list((dna_data or {}).get("user_edited_fields") or []),
        "confirmed_by": (dna_data or {}).get("confirmed_by"),
        "can_revert": bool((dna_data or {}).get("can_revert", False)),
        "source_turn_count": int((dna_data or {}).get("source_turn_count") or 0),
        "dna": dna_payload,
        "eligibility": eligibility,
        "refresh_job_status": str(job_status or "idle"),
        "autonomy_notice": LEARNER_DNA_AUTONOMY_NOTICE,
    }
    if include_prompt and dna_data:
        result["rendered_prompt"] = dna_data.get("rendered_prompt")
    return result


async def execute_inspect_study_records(
    db: AsyncSession,
    user_id: int,
    args: dict[str, Any],
) -> dict[str, Any]:
    """STRICTLY READ-ONLY deep history of pomodoros, quizzes, handoffs, and daily stats."""
    uid = int(user_id)
    days = max(1, min(int(args.get("days", 14)), 90))
    include_pomodoros = bool(args.get("include_pomodoros", True))
    include_quizzes = bool(args.get("include_quizzes", True))
    include_handoffs = bool(args.get("include_handoffs", True))
    limit = max(1, min(int(args.get("limit", 30)), 60))

    period = await review_period_bounds(db, uid, days=days)
    since = period["start_utc"]
    until = period["end_utc"]
    tz = ZoneInfo(period["time_zone"])

    result: dict[str, Any] = {
        "read_only_fact": True,
        "immutability_notice": IMMUTABLE_FACT_NOTICE,
        "days": days,
        "period": {k: v for k, v in period.items() if k not in ("start_utc", "end_utc")},
    }

    if include_pomodoros:
        pomo_rows = (
            await db.execute(
                select(Pomodoro, Task.title)
                .outerjoin(Task, Task.id == Pomodoro.task_id)
                .where(
                    Pomodoro.user_id == uid,
                    func.coalesce(Pomodoro.started_at, Pomodoro.created_at) >= since,
                    func.coalesce(Pomodoro.started_at, Pomodoro.created_at) < until,
                )
                .order_by(func.coalesce(Pomodoro.started_at, Pomodoro.created_at).desc(), Pomodoro.id.desc())
            )
        ).all()

        completed_count = 0
        interrupted_count = 0
        abandoned_count = 0
        in_progress_count = 0
        total_focus_minutes = 0.0
        hour_buckets: dict[int, dict[str, Any]] = {}
        serialized_pomos: list[dict[str, Any]] = []

        for pomo, linked_task_title in pomo_rows:
            if pomo.completed:
                status = "completed"
                completed_count += 1
            elif pomo.stop_reason in ("interrupted", "distracted"):
                status = "interrupted"
                interrupted_count += 1
            elif pomo.ended_at is not None:
                status = "abandoned"
                abandoned_count += 1
            else:
                status = "in_progress"
                in_progress_count += 1

            planned_minutes = (
                round(float(pomo.planned_duration), 1)
                if pomo.planned_duration is not None
                else round(float(pomo.duration or 0.0), 1)
            )
            if pomo.actual_duration is not None:
                actual_minutes: float | None = round(float(pomo.actual_duration), 1)
            elif pomo.completed:
                actual_minutes = round(float(pomo.duration or 0.0), 1)
            else:
                actual_minutes = None

            counted_minutes = actual_minutes if actual_minutes is not None else 0.0
            if status in ("completed", "interrupted", "abandoned") and counted_minutes > 0:
                total_focus_minutes += counted_minutes

            anchor_dt = pomo.started_at or pomo.created_at
            if anchor_dt is not None:
                local_hour = to_utc(anchor_dt).astimezone(tz).hour
                bucket = hour_buckets.setdefault(local_hour, {"sessions": 0, "minutes": 0.0})
                bucket["sessions"] += 1
                bucket["minutes"] += counted_minutes

            if len(serialized_pomos) < limit:
                serialized_pomos.append({
                    "id": int(pomo.id),
                    "task_id": pomo.task_id,
                    "chapter_id": pomo.chapter_id,
                    "title": (pomo.task_name or linked_task_title or "专注番茄钟")[:120],
                    "planned_minutes": planned_minutes,
                    "actual_minutes": actual_minutes,
                    "status": status,
                    "stop_reason": pomo.stop_reason,
                    "started_at": to_utc_iso(pomo.started_at) if pomo.started_at else None,
                    "completed_at": (
                        to_utc_iso(pomo.ended_at)
                        if pomo.completed and pomo.ended_at
                        else None
                    ),
                    "ended_at": to_utc_iso(pomo.ended_at) if pomo.ended_at else None,
                })

        finished_total = completed_count + interrupted_count + abandoned_count
        completion_rate = round(completed_count / finished_total, 3) if finished_total > 0 else None
        hour_distribution = {
            f"{hour:02d}": {
                "sessions": info["sessions"],
                "minutes": round(info["minutes"], 1),
            }
            for hour, info in sorted(hour_buckets.items())
        }
        peak_hours = [
            f"{hour:02d}:00"
            for hour, _info in sorted(
                hour_buckets.items(),
                key=lambda item: (item[1]["minutes"], item[1]["sessions"]),
                reverse=True,
            )[:3]
        ]
        result["pomodoros"] = {
            "summary": {
                "total_sessions": len(pomo_rows),
                "completed_count": completed_count,
                "interrupted_count": interrupted_count,
                "abandoned_count": abandoned_count,
                "in_progress_count": in_progress_count,
                "completion_rate": completion_rate,
                "total_focus_minutes": round(total_focus_minutes, 1),
                "hour_of_day_distribution": hour_distribution,
                "peak_focus_hours": peak_hours,
            },
            "items": serialized_pomos,
        }

    if include_quizzes:
        attempt_rows = (
            await db.execute(
                select(ChapterQuizAttempt, Chapter.title)
                .outerjoin(Chapter, Chapter.id == ChapterQuizAttempt.chapter_id)
                .where(
                    ChapterQuizAttempt.user_id == uid,
                    ChapterQuizAttempt.created_at >= since,
                    ChapterQuizAttempt.created_at < until,
                )
                .order_by(ChapterQuizAttempt.created_at.desc(), ChapterQuizAttempt.id.desc())
            )
        ).all()

        chapter_scores = [float(a.score) for a, _ in attempt_rows if a.score is not None]
        chapter_attempts = [
            {
                "id": int(a.id),
                "chapter_id": int(a.chapter_id),
                "chapter_title": ch_title or "",
                "status": a.status,
                "score": round(float(a.score), 2) if a.score is not None else None,
                "question_count": len(a.questions_json or []),
                "submitted_at": to_utc_iso(a.submitted_at) if a.submitted_at else None,
                "created_at": to_utc_iso(a.created_at) if a.created_at else None,
            }
            for a, ch_title in attempt_rows[:limit]
        ]

        record_rows = (
            await db.execute(
                select(QuizRecord, Question.content, Question.chapter_id)
                .join(Question, Question.id == QuizRecord.question_id)
                .where(
                    Question.user_id == uid,
                    QuizRecord.created_at >= since,
                    QuizRecord.created_at < until,
                )
                .order_by(QuizRecord.created_at.desc(), QuizRecord.id.desc())
            )
        ).all()

        graded = [bool(rec.is_correct) for rec, _, _ in record_rows if rec.is_correct is not None]
        quiz_records = [
            {
                "id": int(rec.id),
                "question_id": int(rec.question_id),
                "chapter_id": int(q_chapter_id),
                "question_snippet": _collapse_text(q_content, 100),
                "is_correct": rec.is_correct,
                "time_spent": rec.time_spent,
                "created_at": to_utc_iso(rec.created_at) if rec.created_at else None,
            }
            for rec, q_content, q_chapter_id in record_rows[:limit]
        ]

        result["quizzes"] = {
            "summary": {
                "total_chapter_attempts": len(attempt_rows),
                "avg_chapter_score": (
                    round(sum(chapter_scores) / len(chapter_scores), 2)
                    if chapter_scores
                    else None
                ),
                "total_quiz_records": len(record_rows),
                "graded_records_count": len(graded),
                "correct_count": sum(1 for ok in graded if ok),
                "accuracy": round(sum(1 for ok in graded if ok) / len(graded), 3) if graded else None,
            },
            "chapter_quiz_attempts": chapter_attempts,
            "quiz_records": quiz_records,
        }

    if include_handoffs:
        start_local_date = date.fromisoformat(period["local_start"])
        handoff_rows = (
            await db.execute(
                select(LearningHandoff, Goal.title)
                .join(Goal, Goal.id == LearningHandoff.goal_id)
                .where(
                    Goal.user_id == uid,
                    LearningHandoff.study_date >= start_local_date,
                )
                .order_by(LearningHandoff.study_date.desc(), LearningHandoff.id.desc())
                .limit(min(limit, 20))
            )
        ).all()

        handoffs = []
        for h, goal_title in handoff_rows:
            content_obj = h.content if isinstance(h.content, dict) else {}
            summary_text = ""
            for key in ("summary", "focus", "next_step", "current_position", "teaching_position"):
                val = content_obj.get(key)
                if val:
                    summary_text = _collapse_text(val, 220)
                    break
            if not summary_text and content_obj:
                summary_text = _collapse_text(json.dumps(content_obj, ensure_ascii=False), 220)
            handoffs.append({
                "id": int(h.id),
                "goal_id": int(h.goal_id),
                "goal_title": goal_title or "",
                "study_date": h.study_date.isoformat() if h.study_date else None,
                "version": int(h.version or 1),
                "summary": summary_text,
                "updated_at": to_utc_iso(h.updated_at) if h.updated_at else None,
            })

        stat_rows = list(
            (
                await db.scalars(
                    select(DailyStat)
                    .where(
                        DailyStat.user_id == uid,
                        func.coalesce(DailyStat.date, DailyStat.created_at) >= since,
                        func.coalesce(DailyStat.date, DailyStat.created_at) < until,
                    )
                    .order_by(func.coalesce(DailyStat.date, DailyStat.created_at).desc(), DailyStat.id.desc())
                    .limit(days)
                )
            ).all()
        )
        daily_stats = [
            {
                "date": (
                    s.date.date().isoformat()
                    if isinstance(s.date, datetime)
                    else (s.date.isoformat() if s.date else None)
                ),
                "study_time": int(s.study_time or 0),
                "pomodoro_count": int(s.pomodoro_count or 0),
                "questions_attempted": int(s.questions_attempted or 0),
                "questions_correct": int(s.questions_correct or 0),
                "chapters_reviewed": int(s.chapters_reviewed or 0),
                "new_chapters_learned": int(s.new_chapters_learned or 0),
            }
            for s in stat_rows
        ]
        result["handoffs"] = handoffs
        result["daily_stats"] = daily_stats

    return result


async def execute_browse_workspace_catalog(
    db: AsyncSession,
    user_id: int,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Browse full Materials folder tree (with distillation status) and Note catalog."""
    uid = int(user_id)
    include_materials = bool(args.get("include_materials", True))
    include_notes = bool(args.get("include_notes", True))
    folder_filter = str(args.get("folder_filter") or "").strip().lower()
    limit = max(1, min(int(args.get("limit", 80)), 200))

    payload: dict[str, Any] = {
        "folder_filter": args.get("folder_filter") or None,
    }

    if include_materials:
        materials = list(
            (
                await db.scalars(
                    select(Material)
                    .where(Material.user_id == uid)
                    .order_by(Material.title.asc(), Material.id.desc())
                )
            ).all()
        )

        mat_ids = [int(m.id) for m in materials]
        dist_by_material: dict[int, list[str]] = defaultdict(list)
        if mat_ids:
            dist_rows = (
                await db.execute(
                    select(MaterialDistillation.material_id, MaterialDistillation.status)
                    .where(
                        MaterialDistillation.user_id == uid,
                        MaterialDistillation.material_id.in_(mat_ids),
                    )
                )
            ).all()
            for mid, dstatus in dist_rows:
                dist_by_material[int(mid)].append(str(dstatus or ""))

        folders_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        flat_materials: list[dict[str, Any]] = []
        dist_counts: dict[str, int] = defaultdict(int)

        for mat in materials:
            folder, leaf = split_material_title(mat.title)
            if folder_filter and folder_filter not in folder.lower():
                continue

            statuses = dist_by_material.get(int(mat.id), [])
            if any(s == "needs_review" for s in statuses):
                dist_status = "needs_review"
            elif any(s in ("auto_verified", "human_confirmed") for s in statuses):
                dist_status = "auto_verified"
            elif str(mat.content_status or "") == "pending":
                dist_status = "pending"
            else:
                dist_status = "none"
            dist_counts[dist_status] += 1

            if len(flat_materials) < limit:
                entry = {
                    "id": int(mat.id),
                    "title": mat.title,
                    "folder": folder or "(根目录)",
                    "name": leaf or mat.title,
                    "file_type": mat.file_type,
                    "content_status": mat.content_status,
                    "folder_source": mat.folder_source,
                    "doc_role": mat.doc_role,
                    "distillation_status": dist_status,
                    "char_length": len(mat.content or ""),
                    "page_count": mat.page_count,
                    "updated_at": to_utc_iso(mat.updated_at or mat.created_at),
                }
                flat_materials.append(entry)
                folders_map[folder or "(根目录)"].append(entry)

        folder_tree = [
            {"folder": folder_name, "count": len(items), "materials": items}
            for folder_name, items in sorted(
                folders_map.items(),
                key=lambda kv: (kv[0] == "(根目录)", kv[0]),
            )
        ]
        payload["materials_summary"] = {
            "total_matched": sum(dist_counts.values()),
            "returned_count": len(flat_materials),
            "folder_count": len(folder_tree),
            "distillation_counts": dict(dist_counts),
        }
        payload["material_folders"] = folder_tree
        payload["materials"] = flat_materials

    if include_notes:
        notes = list(
            (
                await db.scalars(
                    select(Note)
                    .where(Note.user_id == uid)
                    .order_by(Note.updated_at.desc(), Note.id.desc())
                )
            ).all()
        )
        filtered_notes = [
            n
            for n in notes
            if not folder_filter or folder_filter in str(n.folder_path or "").lower()
        ]
        serialized_notes = [
            {
                "id": int(n.id),
                "title": n.title or "(无标题笔记)",
                "folder_path": n.folder_path,
                "note_type": n.note_type or "general",
                "tags": _parse_note_tags(n.tags),
                "material_id": n.material_id,
                "chapter_id": n.chapter_id,
                "char_length": len(n.content or ""),
                "snippet": _collapse_text(n.content, 140),
                "updated_at": to_utc_iso(n.updated_at or n.created_at),
            }
            for n in filtered_notes[:limit]
        ]
        payload["notes_summary"] = {
            "total_matched": len(filtered_notes),
            "returned_count": len(serialized_notes),
        }
        payload["notes"] = serialized_notes

    return payload


async def execute_read_note(
    db: AsyncSession,
    user_id: int,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Read full content and metadata of an owned Note by ID or title query."""
    uid = int(user_id)
    note_id = args.get("note_id")
    title_query = str(args.get("title_query") or "").strip()
    offset = max(0, int(args.get("offset", 0)))
    length = max(1, min(int(args.get("length", 6000)), 12000))

    note: Note | None = None
    other_matches: list[dict[str, Any]] = []

    if note_id is not None:
        note = await db.scalar(
            select(Note).where(Note.id == int(note_id), Note.user_id == uid)
        )
    elif title_query:
        candidates = list(
            (
                await db.scalars(
                    select(Note)
                    .where(Note.user_id == uid, Note.title.ilike(f"%{title_query}%"))
                    .order_by(Note.updated_at.desc(), Note.id.desc())
                    .limit(10)
                )
            ).all()
        )
        exact = next(
            (c for c in candidates if str(c.title or "").strip().lower() == title_query.lower()),
            None,
        )
        note = exact or (candidates[0] if candidates else None)
        if note is not None and len(candidates) > 1:
            other_matches = [
                {"id": int(c.id), "title": c.title or ""}
                for c in candidates
                if int(c.id) != int(note.id)
            ][:5]

    if note is None:
        return {
            "found": False,
            "error": "note_not_found",
            "message": "未找到对应的笔记，请先通过 browse_workspace_catalog 查看笔记清单。",
        }

    link_rows = list(
        (
            await db.scalars(
                select(NoteLink)
                .where(NoteLink.note_id == int(note.id))
                .order_by(NoteLink.id.asc())
            )
        ).all()
    )
    links = [
        {"id": int(lk.id), "link_type": lk.link_type, "link_id": int(lk.link_id)}
        for lk in link_rows
    ]

    full_text = note.content or ""
    chunk = full_text[offset : offset + length]
    next_offset = min(len(full_text), offset + len(chunk))
    result: dict[str, Any] = {
        "found": True,
        "id": int(note.id),
        "title": note.title or "(无标题笔记)",
        "folder_path": note.folder_path,
        "note_type": note.note_type or "general",
        "tags": _parse_note_tags(note.tags),
        "material_id": note.material_id,
        "chapter_id": note.chapter_id,
        "content": chunk,
        "offset": offset,
        "next_offset": next_offset,
        "total_chars": len(full_text),
        "has_more": next_offset < len(full_text),
        "links": links,
        "created_at": to_utc_iso(note.created_at) if note.created_at else None,
        "updated_at": to_utc_iso(note.updated_at) if note.updated_at else None,
    }
    if other_matches:
        result["other_matches"] = other_matches
    return result


async def execute_browse_review_cards(
    db: AsyncSession,
    user_id: int,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Browse owned AnkiCard items with read-only FSRS/SM-2 stats and leech flags."""
    uid = int(user_id)
    deck_filter = str(args.get("deck") or "").strip().lower()
    query = str(args.get("query") or "").strip().lower()
    only_leeches = bool(args.get("only_leeches", False))
    limit = max(1, min(int(args.get("limit", 40)), 100))

    cards = list(
        (
            await db.scalars(
                select(AnkiCard)
                .where(
                    AnkiCard.user_id == uid,
                    AnkiCard.retracted_at.is_(None),
                )
                .order_by(AnkiCard.due_at.asc(), AnkiCard.id.desc())
            )
        ).all()
    )

    # Count historical review lapses (quality <= 1) from immutable LearningEvent logs
    lapses_by_card: dict[int, int] = defaultdict(int)
    if cards:
        review_events = (
            await db.scalars(
                select(LearningEvent.event_data)
                .where(
                    LearningEvent.user_id == uid,
                    LearningEvent.event_type == "review.completed",
                )
                .order_by(LearningEvent.timestamp.desc())
                .limit(1000)
            )
        ).all()
        for ev in review_events:
            if not isinstance(ev, dict):
                continue
            item_type = str(ev.get("item_type") or "")
            if item_type not in ("anki_card", "anki"):
                continue
            raw_id = ev.get("item_id") or ev.get("card_id")
            raw_q = ev.get("quality")
            if isinstance(raw_id, int) and isinstance(raw_q, int) and raw_q <= 1:
                lapses_by_card[raw_id] += 1

    decks_summary: dict[str, int] = defaultdict(int)
    matched: list[dict[str, Any]] = []
    leech_total = 0

    for card in cards:
        deck_name = (card.category or "").strip() or "(未分类)"
        if deck_filter:
            hay_deck = f"{card.category or ''} {card.tags or ''}".lower()
            if deck_filter not in hay_deck:
                continue
        if query:
            hay = " ".join(
                str(x or "")
                for x in (card.front, card.back, card.note, card.category, card.tags)
            ).lower()
            if query not in hay:
                continue

        lapses = lapses_by_card.get(int(card.id), 0)
        leech_reasons: list[str] = []
        if card.fsrs_state == 3:
            leech_reasons.append("处于遗忘重学状态(Relearning)")
        if lapses >= 2:
            leech_reasons.append(f"历史遗忘/失误 {lapses} 次")
        if card.difficulty is not None and float(card.difficulty) >= 7.5 and (
            card.last_review_at is not None or int(card.repetitions or 0) > 0
        ):
            leech_reasons.append(f"FSRS 难度偏高({round(float(card.difficulty), 1)})")
        if card.ease_factor is not None and int(card.ease_factor) <= 180 and (
            card.last_review_at is not None
            or int(card.repetitions or 0) > 0
            or card.last_quality is not None
        ):
            leech_reasons.append(f"熟练系数偏低({int(card.ease_factor)})")
        if card.last_quality is not None and int(card.last_quality) <= 1:
            leech_reasons.append(f"最近评分偏低({int(card.last_quality)})")

        is_leech = bool(leech_reasons)
        decks_summary[deck_name] += 1
        if is_leech:
            leech_total += 1
        if only_leeches and not is_leech:
            continue

        matched.append({
            "id": int(card.id),
            "front": card.front,
            "back": card.back,
            "deck": card.category,
            "category": card.category,
            "tags": card.tags,
            "note": card.note,
            "source": card.source,
            "chapter_id": card.chapter_id,
            "concept_id": card.concept_id,
            "due_at": to_utc_iso(card.due_at) if card.due_at else None,
            "interval_days": int(card.interval_days or 0),
            "ease_factor": int(card.ease_factor or 250),
            "repetitions": int(card.repetitions or 0),
            "last_quality": card.last_quality,
            "stability": round(float(card.stability), 2) if card.stability is not None else None,
            "difficulty": round(float(card.difficulty), 2) if card.difficulty is not None else None,
            "fsrs_state": card.fsrs_state,
            "last_review_at": to_utc_iso(card.last_review_at) if card.last_review_at else None,
            "lapses_count": lapses,
            "is_leech": is_leech,
            "leech_reasons": leech_reasons,
        })

    if only_leeches:
        matched.sort(
            key=lambda item: (
                item["lapses_count"],
                1 if item["fsrs_state"] == 3 else 0,
                float(item["difficulty"] or 0.0),
                -int(item["ease_factor"] or 250),
            ),
            reverse=True,
        )

    return {
        "read_only_fact_schedule": True,
        "read_only_schedule_notice": FSRS_READ_ONLY_NOTICE,
        "total_matched": len(matched),
        "leech_count": leech_total,
        "decks": dict(decks_summary),
        "items": matched[:limit],
    }


async def execute_inspect_question_distillation(
    db: AsyncSession,
    user_id: int,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Read-only inspection of 3-tier question distillation & cross-material pattern map.

    Hard guardrails:
    - Strict owner isolation (``user_id``).
    - NEVER exposes ``usability_level == "reserved"`` questions (zero leak).
    - Never exposes raw answer keys unless explicitly allowed on non-reserved items.
    """
    from app.models.question_distillation import QuestionAnalysis, QuestionSource
    from app.services.exam_pattern_map_service import build_exam_pattern_map

    uid = int(user_id)
    mode = str(args.get("mode") or "pattern_map").strip().lower()
    folder_path = _collapse_text(args.get("folder_path"), 240) or None
    capability_tag = _collapse_text(args.get("capability_tag"), 120) or None
    material_id = args.get("material_id")
    chapter_id = args.get("chapter_id")
    question_source_id = args.get("question_source_id")
    limit = max(1, min(int(args.get("limit") or 20), 40))

    if mode == "pattern_map":
        mat_ids = [int(material_id)] if material_id is not None else None
        raw_map = await build_exam_pattern_map(
            db,
            uid,
            folder_path=folder_path,
            material_ids=mat_ids,
            capability_tag=capability_tag,
            max_representatives=3,
        )
        patterns = list(raw_map.get("patterns") or [])[:limit]
        compact_patterns = []
        for pat in patterns:
            reps = []
            for rep in (pat.get("representative_sources") or [])[:3]:
                reps.append({
                    "question_source_id": rep.get("question_source_id"),
                    "material_id": rep.get("material_id"),
                    "material_title": rep.get("material_title"),
                    "year": rep.get("year"),
                    "item_no": rep.get("item_no"),
                    "locator": rep.get("locator"),
                    "stem_preview": _collapse_text(rep.get("stem_preview"), 180),
                })
            compact_patterns.append({
                "pattern_key": pat.get("pattern_key"),
                "capability_tag": pat.get("capability_tag"),
                "typical_condition_flip": pat.get("typical_condition_flip"),
                "appeared_years": pat.get("appeared_years"),
                "year_coverage_label": pat.get("year_coverage_label"),
                "exam_count": pat.get("exam_count"),
                "textbook_count": pat.get("textbook_count"),
                "wrong_count": pat.get("wrong_count"),
                "personal_status": pat.get("personal_status"),
                "representative_sources": reps,
            })
        return {
            "mode": "pattern_map",
            "scope_label": raw_map.get("scope_label"),
            "has_year_dimension": bool(raw_map.get("has_year_dimension")),
            "collection_mode": raw_map.get("collection_mode"),
            "total_practice_materials": int(raw_map.get("total_practice_materials") or 0),
            "comparable_years": raw_map.get("comparable_years") or [],
            "excluded_years": raw_map.get("excluded_years") or [],
            "total_patterns": len(raw_map.get("patterns") or []),
            "patterns": compact_patterns,
            "reserved_hidden_notice": "48h 独立复测保留题已自动隔离隐藏，不计入图谱或剧透。",
        }

    if mode == "detail":
        if question_source_id is None:
            return {"mode": "detail", "error": "missing_question_source_id"}
        src = await db.scalar(
            select(QuestionSource).where(
                QuestionSource.id == int(question_source_id),
                QuestionSource.user_id == uid,
            )
        )
        if src is None:
            return {"mode": "detail", "error": "not_found"}
        if src.usability_level == "reserved":
            return {
                "mode": "detail",
                "error": "reserved_question_protected",
                "message": "该题为独立复测保留题，系统硬隔离禁止提前读取或剧透。",
            }
        analyses = list((await db.scalars(
            select(QuestionAnalysis).where(
                QuestionAnalysis.user_id == uid,
                QuestionAnalysis.question_source_id == int(src.id),
                QuestionAnalysis.item_revision == src.item_revision,
            ).order_by(QuestionAnalysis.updated_at.desc())
        )).all())
        tier1 = next((a for a in analyses if a.tier == "tier1_scan"), None)
        tier2 = next((a for a in analyses if a.tier == "tier2_deep"), None)
        return {
            "mode": "detail",
            "question_source_id": int(src.id),
            "material_id": int(src.source_id),
            "chapter_id": int(src.chapter_id) if src.chapter_id is not None else None,
            "item_no": src.item_no,
            "locator": src.locator,
            "page_no": src.page_no,
            "source_kind": src.source_kind,
            "usability_level": src.usability_level,
            "dispute_state": src.dispute_state,
            "dispute_note": src.dispute_note,
            "answer_origin": src.answer_origin,
            "has_official_answer": bool(src.official_answer),
            "stem": str(src.stem or "")[:2000],
            "options": src.options_json or [],
            "tier1": {
                "status": tier1.status,
                "capability_tag": tier1.capability_tag,
                "structural_signature": tier1.structural_signature,
                "novel_vs_sibling": bool(tier1.novel_vs_sibling),
                "payload": tier1.payload_json or {},
            } if tier1 is not None else None,
            "tier2": {
                "status": tier2.status,
                "usability_level": tier2.usability_level,
                "payload": tier2.payload_json or {},
            } if tier2 is not None else None,
        }

    # mode == "sources"
    stmt = select(QuestionSource).where(
        QuestionSource.user_id == uid,
        QuestionSource.is_active.is_(True),
        QuestionSource.usability_level != "reserved",
    )
    if material_id is not None:
        stmt = stmt.where(QuestionSource.source_id == int(material_id))
    if chapter_id is not None:
        stmt = stmt.where(QuestionSource.chapter_id == int(chapter_id))
    if bool(args.get("only_disputed")):
        stmt = stmt.where(QuestionSource.dispute_state != "none")
    stmt = stmt.order_by(QuestionSource.source_id.asc(), QuestionSource.id.asc()).limit(limit)
    sources = list((await db.scalars(stmt)).all())
    src_ids = [int(s.id) for s in sources]
    tier1_map: dict[int, QuestionAnalysis] = {}
    tier2_map: dict[int, QuestionAnalysis] = {}
    if src_ids:
        a_rows = list((await db.scalars(
            select(QuestionAnalysis).where(
                QuestionAnalysis.user_id == uid,
                QuestionAnalysis.question_source_id.in_(src_ids),
            )
        )).all())
        for a in a_rows:
            sid = int(a.question_source_id)
            if a.tier == "tier1_scan":
                tier1_map[sid] = a
            elif a.tier == "tier2_deep":
                tier2_map[sid] = a

    items = []
    for s in sources:
        sid = int(s.id)
        t1 = tier1_map.get(sid)
        t2 = tier2_map.get(sid)
        items.append({
            "question_source_id": sid,
            "material_id": int(s.source_id),
            "chapter_id": int(s.chapter_id) if s.chapter_id is not None else None,
            "item_no": s.item_no,
            "locator": s.locator,
            "page_no": s.page_no,
            "source_kind": s.source_kind,
            "usability_level": s.usability_level,
            "dispute_state": s.dispute_state,
            "answer_origin": s.answer_origin,
            "stem_preview": _collapse_text(s.stem, 180),
            "tier1_ready": bool(t1 is not None and t1.status == "ready"),
            "capability_tag": t1.capability_tag if t1 is not None else "",
            "tier2_ready": bool(t2 is not None and t2.status == "ready"),
        })
    return {
        "mode": "sources",
        "material_id": int(material_id) if material_id is not None else None,
        "chapter_id": int(chapter_id) if chapter_id is not None else None,
        "returned_count": len(items),
        "tier1_ready_count": sum(1 for i in items if i["tier1_ready"]),
        "tier2_ready_count": sum(1 for i in items if i["tier2_ready"]),
        "disputed_count": sum(1 for i in items if i["dispute_state"] != "none"),
        "items": items,
        "reserved_hidden_notice": "独立复测保留题已自动过滤隐藏。",
    }


async def execute_omniscient_read_tool(
    db: AsyncSession,
    user_id: int,
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Dispatch one of the omniscient read-only tools."""
    if name == "inspect_memory_system":
        return await execute_inspect_memory_system(db, user_id, args)
    if name == "inspect_learner_dna":
        return await execute_inspect_learner_dna(db, user_id, args)
    if name == "inspect_study_records":
        return await execute_inspect_study_records(db, user_id, args)
    if name == "browse_workspace_catalog":
        return await execute_browse_workspace_catalog(db, user_id, args)
    if name == "read_note":
        return await execute_read_note(db, user_id, args)
    if name == "browse_review_cards":
        return await execute_browse_review_cards(db, user_id, args)
    if name == "inspect_question_distillation":
        return await execute_inspect_question_distillation(db, user_id, args)
    raise ValueError("unsupported_omniscient_read_tool")


# ---------------------------------------------------------------------------
# Tier 2: Governed Write-Draft Executors (run ONLY after explicit confirmation)
# ---------------------------------------------------------------------------


async def _get_owned_editable_memory(
    db: AsyncSession,
    user_id: int,
    memory_id: int,
) -> UserMemory:
    row = await db.scalar(
        select(UserMemory).where(
            UserMemory.id == int(memory_id),
            UserMemory.user_id == int(user_id),
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail=f"记忆 #{memory_id} 不存在或无权操作")
    if _is_hidden_or_system_memory(row):
        raise HTTPException(
            status_code=400,
            detail="系统内部记忆或学习 DNA 不能通过 manage_memories 直接编辑（学习 DNA 请使用 update_learner_dna）",
        )
    return row


async def execute_manage_memories(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Execute user-confirmed batch operations on long-term memories & compaction proposals."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)
    now = utc_now_db()

    operations = list(draft.get("operations") or [])
    if not operations:
        raise HTTPException(status_code=400, detail="记忆整理操作列表不能为空")

    applied: list[dict[str, Any]] = []
    dirty_memory_ids: set[int] = set()

    for raw_op in operations:
        op = str(raw_op.get("op") or "").strip()
        reason = _collapse_text(raw_op.get("reason") or draft.get("summary"), 240)

        if op == "approve_compaction":
            pid = str(raw_op.get("proposal_id") or "").strip()
            proposal = await apply_compaction_proposal(db, uid, pid, auto=False, now=now)
            applied.append({
                "op": op,
                "proposal_id": proposal.id,
                "status": proposal.status,
                "merge_group_id": proposal.merge_group_id,
            })
            continue

        if op == "dismiss_compaction":
            pid = str(raw_op.get("proposal_id") or "").strip()
            proposal = await dismiss_compaction(db, uid, pid)
            applied.append({
                "op": op,
                "proposal_id": proposal.id,
                "status": proposal.status,
            })
            continue

        memory_id = int(raw_op["memory_id"])
        row = await _get_owned_editable_memory(db, uid, memory_id)

        if op == "update":
            new_val = str(raw_op.get("memory_value") or "").strip()
            if not new_val:
                raise HTTPException(status_code=400, detail="修改后的记忆内容不能为空")
            row.memory_value = new_val[:2000]
            if raw_op.get("category"):
                row.category = str(raw_op["category"]).strip()[:50]
            row.status = "active"
            row.review_status = "confirmed"
            row.confirmed_by = "user"
            row.source_type = "manual"
            row.is_locked = 1
            row.last_seen_at = now
            row.updated_at = now
            await db.flush()
            await record_manual_memory_declaration(
                db,
                memory=row,
                user_id=uid,
                observed_at=now,
                correction_reason=reason or "coach_confirmed_memory_update",
            )
            dirty_memory_ids.add(int(row.id))
            applied.append({"op": op, "memory_id": int(row.id), "memory_value": row.memory_value})

        elif op == "delete":
            row.status = "ignored"
            row.review_status = "ignored"
            row.last_seen_at = now
            row.updated_at = now
            await db.flush()
            await sync_memory_declaration_review_status(
                db,
                user_id=uid,
                memory_id=int(row.id),
                review_status="ignored",
                reviewed_at=now,
                resolution_reason=reason or "coach_confirmed_memory_delete",
            )
            await invalidate_derived_memory_profiles(db, user_id=uid, memory_ids={int(row.id)})
            dirty_memory_ids.add(int(row.id))
            applied.append({"op": op, "memory_id": int(row.id), "status": "ignored"})

        elif op == "lock":
            row.is_locked = 1
            row.last_seen_at = now
            row.updated_at = now
            await db.flush()
            applied.append({"op": op, "memory_id": int(row.id), "is_locked": True})

        elif op == "unlock":
            row.is_locked = 0
            row.updated_at = now
            await db.flush()
            applied.append({"op": op, "memory_id": int(row.id), "is_locked": False})

        elif op == "resolve_conflict":
            edited_val = str(raw_op.get("memory_value") or "").strip()
            value_changed = bool(edited_val and edited_val != row.memory_value)
            if edited_val:
                row.memory_value = edited_val[:2000]
            if raw_op.get("category"):
                row.category = str(raw_op["category"]).strip()[:50]
            row.status = "active"
            row.review_status = "confirmed"
            row.confirmed_by = "user"
            row.is_locked = 1
            row.last_seen_at = now
            row.updated_at = now
            await db.flush()

            synced = None
            if not value_changed:
                synced = await sync_memory_declaration_review_status(
                    db,
                    user_id=uid,
                    memory_id=int(row.id),
                    review_status="confirmed",
                    reviewed_at=now,
                    resolution_reason=reason or "coach_conflict_resolved",
                )
            if value_changed or synced is None:
                await record_manual_memory_declaration(
                    db,
                    memory=row,
                    user_id=uid,
                    observed_at=now,
                    correction_reason=reason or "coach_conflict_resolved",
                )

            # Also resolve any staged conflicting declarations pointing to this memory's declarations,
            # AND supersede any target declaration this memory's declaration conflicted with.
            row_decls = list(
                (
                    await db.scalars(
                        select(MemoryDeclaration).where(
                            MemoryDeclaration.user_id == uid,
                            MemoryDeclaration.memory_id == int(row.id),
                        )
                    )
                ).all()
            )
            row_decl_ids = [int(d.id) for d in row_decls]
            target_conflict_ids = [
                int(d.conflicts_with_id)
                for d in row_decls
                if d.conflicts_with_id is not None
            ]
            if target_conflict_ids:
                targets = list(
                    (
                        await db.scalars(
                            select(MemoryDeclaration).where(
                                MemoryDeclaration.user_id == uid,
                                MemoryDeclaration.id.in_(target_conflict_ids),
                                MemoryDeclaration.memory_id != int(row.id),
                                MemoryDeclaration.review_status.in_(("confirmed", "staged")),
                            )
                        )
                    ).all()
                )
                for target_decl in targets:
                    target_decl.review_status = "superseded"
                    target_decl.valid_to = now
                    target_decl.resolution_reason = reason or "coach_conflict_resolved"
                    target_mem = await db.scalar(
                        select(UserMemory).where(
                            UserMemory.id == int(target_decl.memory_id),
                            UserMemory.user_id == uid,
                        )
                    )
                    if target_mem is not None and target_mem.id != row.id:
                        target_mem.status = "superseded"
                        target_mem.review_status = "superseded"
                        target_mem.last_seen_at = now
                        dirty_memory_ids.add(int(target_mem.id))
            if row_decl_ids:
                challengers = list(
                    (
                        await db.scalars(
                            select(MemoryDeclaration).where(
                                MemoryDeclaration.user_id == uid,
                                MemoryDeclaration.review_status == "staged",
                                MemoryDeclaration.conflicts_with_id.in_(row_decl_ids),
                                MemoryDeclaration.memory_id != int(row.id),
                            )
                        )
                    ).all()
                )
                for challenger in challengers:
                    challenger.review_status = "ignored"
                    challenger.valid_to = now
                    challenger.resolution_reason = reason or "coach_conflict_resolved"
                    other_mem = await db.scalar(
                        select(UserMemory).where(
                            UserMemory.id == int(challenger.memory_id),
                            UserMemory.user_id == uid,
                        )
                    )
                    if other_mem is not None and other_mem.id != row.id:
                        other_mem.status = "ignored"
                        other_mem.review_status = "ignored"
                        other_mem.last_seen_at = now
                        dirty_memory_ids.add(int(other_mem.id))
            dirty_memory_ids.add(int(row.id))
            applied.append({
                "op": op,
                "memory_id": int(row.id),
                "memory_value": row.memory_value,
                "status": "active",
                "review_status": "confirmed",
            })
        else:
            raise HTTPException(status_code=400, detail=f"不支持的记忆操作类型: {op}")

    if dirty_memory_ids:
        try:
            from app.services.study_brief_prep_service import mark_study_brief_dirty

            await mark_study_brief_dirty(
                db,
                uid,
                reason="coach_manage_memories",
                invalidated_memory_ids=dirty_memory_ids,
            )
        except Exception:
            pass

    await expire_memory_facts(db, user_id=uid, observed_at=now)
    try:
        await maybe_queue_learner_dna_distillation(
            db,
            uid,
            reason="coach_manage_memories",
            wakeup=False,
        )
    except Exception:
        pass
    await db.flush()

    return {
        "status": "updated",
        "intent": "manage_memories",
        "created_type": "memory_batch",
        "applied_count": len(applied),
        "results": applied,
        "route": "/memory",
        "label": "查看长期记忆",
        "message": f"已完成 {len(applied)} 项长期记忆整理",
    }


async def execute_update_learner_dna(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Execute user-confirmed Learner DNA patch or background refresh."""
    uid = int(user_id)
    mode = str(draft.get("mode") or "patch").strip()
    reason = _collapse_text(draft.get("reason"), 240)

    if mode == "patch":
        raw_patch = draft.get("patch")
        if not isinstance(raw_patch, dict) or not raw_patch:
            raise HTTPException(status_code=400, detail="DNA 修订内容 patch 不能为空")
        # Pass only user-touched keys so update_learner_dna records exact locked
        # leaf fields while deep-merging untouched subkeys internally.
        updated = await update_learner_dna(db, uid, dict(raw_patch))
        version = int((updated.get("dna") or {}).get("version") or 1)
        return {
            "status": "updated",
            "intent": "update_learner_dna",
            "created_type": "learner_dna",
            "mode": "patch",
            "version": version,
            "user_edited_fields": list(updated.get("user_edited_fields") or []),
            "can_revert": bool(updated.get("can_revert")),
            "route": "/dna",
            "label": "查看学习 DNA",
            "message": f"已更新学习 DNA 至 v{version}（已锁定手改字段防自动覆盖，随时可回退）",
        }

    if mode == "refresh":
        elig = await assess_learner_dna_eligibility(db, uid)
        if not elig["eligible"] and not elig["has_existing_dna"]:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"有效学习对话尚未达到 {elig['min_turns']} 轮"
                    f"（当前 {elig['turn_count']}/{elig['min_turns']}），暂不触发 AI 提纯"
                ),
            )
        queued = await queue_learner_dna_distillation(
            db,
            uid,
            reason=f"coach_draft:{reason[:60]}" if reason else "coach_draft_refresh",
            force=True,
        )
        if queued:
            try:
                from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup

                trigger_idle_digest_wakeup("learner_dna_coach_refresh")
            except Exception:
                pass
        current = await get_learner_dna(db, uid)
        version = int(((current or {}).get("dna") or {}).get("version") or 0)
        return {
            "status": "queued",
            "intent": "update_learner_dna",
            "created_type": "learner_dna",
            "mode": "refresh",
            "version": version,
            "queued": bool(queued),
            "route": "/dna",
            "label": "查看学习 DNA",
            "message": "已将学习 DNA 后台重算加入队列，完成后静默生效" if queued else "学习 DNA 重算任务已在队列中",
        }

    raise HTTPException(status_code=400, detail=f"不支持的 DNA 操作模式: {mode}")


async def execute_update_note(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Execute user-confirmed edits to an existing owned Note."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)
    note_id = int(draft["note_id"])
    note = await db.scalar(
        select(Note).where(Note.id == note_id, Note.user_id == uid)
    )
    if note is None:
        raise HTTPException(status_code=404, detail="笔记不存在或无权操作")

    mode = str(draft.get("mode") or "replace").strip()
    if draft.get("title") is not None:
        cleaned_title = str(draft["title"]).strip()[:200]
        if not cleaned_title:
            raise HTTPException(status_code=400, detail="笔记标题不能为空")
        note.title = cleaned_title

    if draft.get("content") is not None:
        incoming = str(draft["content"])
        if mode == "append":
            existing = (note.content or "").rstrip()
            note.content = f"{existing}\n\n{incoming.lstrip()}" if existing else incoming
        else:
            note.content = incoming

    if draft.get("tags") is not None:
        cleaned_tags = list(
            dict.fromkeys(
                str(t).strip()[:40]
                for t in (draft.get("tags") or [])
                if str(t or "").strip()
            )
        )[:12]
        note.tags = json.dumps(cleaned_tags, ensure_ascii=False)

    note.updated_at = utc_now_db()
    await flush_sync_mutation(db)
    await db.refresh(note)

    if settings.KNOWLEDGE_V2_ENABLED and (
        draft.get("title") is not None or draft.get("content") is not None
    ):
        try:
            from app.services.knowledge_source_service import register_note_source

            await register_note_source(db, user_id=uid, note_id=int(note.id))
        except Exception:
            pass

    await record_learning_event(
        db,
        uid,
        "note.updated",
        source="coach_draft",
        payload={"title": note.title, "mode": mode},
        note_id=int(note.id),
        dedupe_key=f"note.updated:{note.id}:v{note.sync_version}",
    )

    return {
        "status": "updated",
        "intent": "update_note",
        "created_type": "note",
        "id": int(note.id),
        "title": note.title or "",
        "mode": mode,
        "route": "/notes",
        "label": "查看笔记",
        "message": f"已更新笔记：《{note.title or f'#{note.id}'}》",
    }


async def execute_organize_materials(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Execute user-confirmed material folder moves/renames without altering content."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)
    moves = list(draft.get("moves") or [])
    if not moves:
        raise HTTPException(status_code=400, detail="资料整理列表不能为空")

    now = utc_now_db()
    moved_items: list[dict[str, Any]] = []

    for move in moves:
        material_id = int(move["material_id"])
        mat = await db.scalar(
            select(Material).where(Material.id == material_id, Material.user_id == uid)
        )
        if mat is None:
            raise HTTPException(status_code=404, detail=f"资料 #{material_id} 不存在或无权操作")

        old_title = mat.title or ""
        _, existing_leaf = split_material_title(old_title)
        leaf = str(move.get("new_name") or "").strip() or existing_leaf or old_title
        if not leaf:
            raise HTTPException(status_code=400, detail=f"资料 #{material_id} 名称不能为空")
        clean_folder = _normalize_target_folder(move.get("target_folder"))
        new_title = _compose_organized_title(clean_folder, leaf)

        mat.title = new_title
        mat.folder_source = "manual"
        mat.updated_at = now
        moved_items.append({
            "material_id": int(mat.id),
            "old_title": old_title,
            "new_title": new_title,
            "target_folder": clean_folder or "(根目录)",
        })

    await db.flush()
    return {
        "status": "updated",
        "intent": "organize_materials",
        "created_type": "material_organization",
        "moved_count": len(moved_items),
        "moved": moved_items,
        "route": "/materials",
        "label": "查看资料库",
        "message": f"已整理 {len(moved_items)} 份资料的目录归属",
    }


async def execute_update_review_card(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Update ONLY content fields on an owned AnkiCard; NEVER touch FSRS/SM-2 schedule."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)
    card_id = int(draft["card_id"])
    card = await db.scalar(
        select(AnkiCard).where(AnkiCard.id == card_id, AnkiCard.user_id == uid)
    )
    if card is None:
        raise HTTPException(status_code=404, detail="复习卡不存在或无权操作")

    if draft.get("front") is not None:
        front = str(draft["front"]).strip()
        if not front:
            raise HTTPException(status_code=400, detail="复习卡正面内容不能为空")
        card.front = front

    if draft.get("back") is not None:
        back = str(draft["back"]).strip()
        if not back:
            raise HTTPException(status_code=400, detail="复习卡背面内容不能为空")
        card.back = back

    if draft.get("hint") is not None:
        card.note = str(draft["hint"]).strip() or None

    if draft.get("deck") is not None:
        raw_deck = str(draft["deck"]).strip()
        next_cat = normalize_category(raw_deck) or (raw_deck[:80] if raw_deck else None)
        if next_cat != card.category:
            card.category = next_cat
            card.tags_source = "manual"

    # Hard invariant: never touch due_at, interval_days, ease_factor, repetitions,
    # last_quality, stability, difficulty, fsrs_state, fsrs_step, or last_review_at.
    card.updated_at = utc_now_db()
    await flush_sync_mutation(db)
    await db.refresh(card)

    return {
        "status": "updated",
        "intent": "update_review_card",
        "created_type": "review_card",
        "id": int(card.id),
        "front": card.front,
        "deck": card.category,
        "route": "/review",
        "label": "查看复习卡",
        "message": f"已更新复习卡 #{card.id} 的内容（FSRS 排程保持不变）",
    }


async def execute_update_wrong_question(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Update reflection/analysis/notes/tags/mastery_status on WrongQuestion ONLY.

    Never touches QuizRecord, ChapterQuizAttempt, wrong_count, or historical timestamps.
    """
    uid = int(user_id)
    await lock_user_mutation(db, uid)
    wq_id = int(draft["wrong_question_id"])
    row = (
        await db.execute(
            select(WrongQuestion, Question)
            .join(Question, Question.id == WrongQuestion.question_id)
            .where(
                WrongQuestion.id == wq_id,
                WrongQuestion.user_id == uid,
                Question.user_id == uid,
            )
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="错题不存在或无权操作")
    wq, question = row

    if draft.get("error_reason") is not None:
        wq.error_type = normalize_error_type(draft["error_reason"])
        wq.tags_source = "manual"

    analysis = draft.get("analysis")
    notes = draft.get("notes")
    if analysis is not None or notes is not None:
        base_expl = (
            str(analysis).strip()
            if analysis is not None
            else _REVIEW_NOTE_BLOCK_RE.sub("", str(question.explanation or "")).strip()
        )
        if notes is not None:
            clean_notes = str(notes).strip()
            if clean_notes:
                question.explanation = (
                    f"{base_expl}\n\n[复盘笔记] {clean_notes}" if base_expl else f"[复盘笔记] {clean_notes}"
                )
            else:
                question.explanation = base_expl or None
        else:
            question.explanation = base_expl or None

    if draft.get("tags") is not None:
        raw_tags = draft["tags"]
        if isinstance(raw_tags, list):
            tag_items = [str(t).strip() for t in raw_tags if str(t or "").strip()]
        else:
            tag_items = [p.strip() for p in re.split(r"[,，、;；]+", str(raw_tags)) if p.strip()]
        wq.tags = join_tags(tag_items) if tag_items else None
        wq.tags_source = "manual"

    if draft.get("mastery_status") is not None:
        wq.mastery_status = str(draft["mastery_status"])

    await flush_sync_mutation(db)
    await db.refresh(wq)

    return {
        "status": "updated",
        "intent": "update_wrong_question",
        "created_type": "wrong_question",
        "id": int(wq.id),
        "error_type": wq.error_type,
        "mastery_status": wq.mastery_status,
        "route": "/wrong-questions",
        "label": "查看错题本",
        "message": f"已更新错题 #{wq.id} 的复盘分析与标签",
    }


async def _sync_daily_plans_for_task_updates(
    db: AsyncSession,
    user_id: int,
    changes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep DailyPlan Markdown documents in sync when tasks change planned_date or title."""
    from app.i18n import user_locale
    from app.models.daily_plan import DailyPlan, DailyPlanRevision
    from app.services.plan_integrity_service import render_plan

    removals: dict[str, set[int]] = {}
    upserts: dict[str, list[tuple[int, str]]] = {}
    same_day_renames: dict[str, dict[int, str]] = {}

    for ch in changes:
        task: Task = ch["task"]
        old_date: date | None = ch["old_date"]
        new_date: date | None = ch["new_date"]
        title_changed: bool = bool(ch["title_changed"])
        safe_title = (task.title or "").replace("\r", " ").replace("\n", " ").strip()
        checkline = f"- [ ] {safe_title} <!-- task:{task.id}:v{task.sync_version} -->"

        if old_date != new_date:
            if old_date is not None:
                removals.setdefault(old_date.isoformat(), set()).add(int(task.id))
            if new_date is not None:
                upserts.setdefault(new_date.isoformat(), []).append((int(task.id), checkline))
        elif title_changed and new_date is not None:
            same_day_renames.setdefault(new_date.isoformat(), {})[int(task.id)] = checkline

    touched_days = sorted(set(removals) | set(upserts) | set(same_day_renames))
    if not touched_days:
        return []

    locale = await user_locale(db, user_id)
    header_label = "Study plan" if locale == "en-US" else "学习计划"
    updated_plans: list[dict[str, Any]] = []

    for day in touched_days:
        row = await db.scalar(
            select(DailyPlan).where(DailyPlan.user_id == user_id, DailyPlan.date == day)
        )
        original_content = await render_plan(db, row) if row is not None else ""
        lines = original_content.splitlines() if original_content else []
        changed = False

        remove_ids = removals.get(day, set())
        if remove_ids and lines:
            kept: list[str] = []
            for line in lines:
                matched_remove = False
                for tid in remove_ids:
                    if re.search(rf"<!--\s*task:{tid}:v\d+\s*-->", line):
                        matched_remove = True
                        changed = True
                        break
                if not matched_remove:
                    kept.append(line)
            lines = kept

        rename_map = same_day_renames.get(day, {})
        if rename_map and lines:
            for idx, line in enumerate(lines):
                for tid, new_line in rename_map.items():
                    if re.search(rf"<!--\s*task:{tid}:v\d+\s*-->", line):
                        if line != new_line:
                            lines[idx] = new_line
                            changed = True
                        break

        for tid, checkline in upserts.get(day, ()):
            pattern = re.compile(rf"<!--\s*task:{tid}:v\d+\s*-->")
            replaced = False
            for idx, line in enumerate(lines):
                if pattern.search(line):
                    if line != checkline:
                        lines[idx] = checkline
                        changed = True
                    replaced = True
                    break
            if not replaced:
                if not lines:
                    lines.append(f"# {day} {header_label}")
                lines.append(checkline)
                changed = True

        if not changed:
            continue

        new_content = "\n".join(lines).strip()
        if new_content and not new_content.startswith("#"):
            new_content = f"# {day} {header_label}\n" + new_content

        if row is not None:
            if row.content == new_content:
                continue
            old_rev = await db.scalar(
                select(DailyPlanRevision.id).where(
                    DailyPlanRevision.plan_id == row.id,
                    DailyPlanRevision.version == row.version,
                )
            )
            if old_rev is None:
                db.add(
                    DailyPlanRevision(
                        plan_id=row.id,
                        user_id=user_id,
                        version=row.version,
                        content=row.content or "",
                    )
                )
            row.content = new_content
        else:
            if not new_content:
                continue
            row = DailyPlan(user_id=user_id, date=day, content=new_content)
            db.add(row)

        await db.flush()
        db.add(
            DailyPlanRevision(
                plan_id=row.id,
                user_id=user_id,
                version=row.version,
                content=row.content or "",
            )
        )
        await db.flush()
        updated_plans.append({"id": int(row.id), "date": day, "route": "/plans"})

    if updated_plans:
        from app.services.understanding_runtime import enqueue_understanding
        await enqueue_understanding(db, user_id)

    return updated_plans


async def execute_update_task(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Update one or multiple uncompleted owned Tasks and sync DailyPlan documents."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)

    is_batch = isinstance(draft.get("tasks"), list) and len(draft["tasks"]) > 0
    raw_items: list[dict[str, Any]] = (
        [item for item in draft["tasks"][:30] if isinstance(item, dict)]
        if is_batch
        else [draft]
    )
    if not raw_items:
        raise HTTPException(status_code=400, detail="没有需要调整的任务项")

    # Pre-load and validate every owned task before mutating so batch updates are atomic.
    task_ids = [int(item["task_id"]) for item in raw_items]
    owned_rows = (
        await db.scalars(
            select(Task)
            .join(Goal, Goal.id == Task.goal_id)
            .where(Task.id.in_(task_ids), Goal.user_id == uid)
        )
    ).all()
    owned_map = {int(t.id): t for t in owned_rows}

    missing_items: list[tuple[int, str]] = []
    for item in raw_items:
        tid = int(item["task_id"])
        if tid not in owned_map:
            label = str(item.get("current_title") or item.get("title") or "").strip()
            missing_items.append((tid, label))
    if missing_items:
        first_id, first_label = missing_items[0]
        if len(missing_items) > 1:
            preview = f"「{first_label}」(#{first_id})" if first_label else f"#{first_id}"
            raise HTTPException(
                status_code=404,
                detail=(
                    f"草案中有 {len(missing_items)} 项任务已不存在或已被删除"
                    f"（如 {preview} 等），无法继续调整；请刷新计划后让教练重新读取最新任务再生成调整方案"
                ),
            )
        if first_label:
            raise HTTPException(
                status_code=404,
                detail=f"任务「{first_label}」(#{first_id}) 已不存在或已被删除，无法继续调整；请刷新任务列表后重试",
            )
        raise HTTPException(status_code=404, detail=f"任务 #{first_id} 不存在或无权操作")

    for tid in task_ids:
        task = owned_map[tid]
        # Hard Immutable Learning Fact guardrail
        if task.status == "completed" or task.completed_at is not None:
            raise ImmutableLearningFactError(
                "该任务已完成，已完成任务属于客观学习历史记录，严禁修改或篡改"
            )

    applied_by_id: dict[int, dict[str, Any]] = {}
    for item in raw_items:
        tid = int(item["task_id"])
        task = owned_map[tid]
        entry = applied_by_id.get(tid)
        if entry is None:
            entry = {
                "task": task,
                "old_date": task.planned_date,
                "old_title": task.title,
                "priority": None,
            }
            applied_by_id[tid] = entry

        if item.get("title") is not None:
            cleaned_title = str(item["title"]).strip()[:200]
            if not cleaned_title:
                raise HTTPException(status_code=400, detail="任务标题不能为空")
            task.title = cleaned_title

        raw_target_date = item.get("planned_date") if item.get("planned_date") is not None else item.get("due_date")
        if raw_target_date is not None:
            try:
                next_date = date.fromisoformat(str(raw_target_date).strip())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="计划日期格式无效，请使用 YYYY-MM-DD") from exc
            if task.planner_origin == "roadmap" and next_date != task.planned_date:
                task.date_locked = True
            task.planned_date = next_date

        if item.get("estimated_minutes") is not None:
            task.estimated_minutes = int(item["estimated_minutes"])
            task.estimate_source = "user"

        base_desc = (
            str(item["description"]).strip()
            if item.get("description") is not None
            else (task.description or "")
        )
        priority = item.get("priority")
        if priority is not None:
            label = _PRIORITY_LABEL_ZH.get(str(priority), str(priority))
            cleaned_desc = _PRIORITY_TAG_RE.sub("\n", base_desc).strip()
            task.description = f"[优先级: {label}]\n{cleaned_desc}".strip() if cleaned_desc else f"[优先级: {label}]"
            entry["priority"] = priority
        elif item.get("description") is not None:
            task.description = base_desc or None

        task.updated_at = utc_now_db()

    applied_changes: list[dict[str, Any]] = [
        {
            "task": entry["task"],
            "old_date": entry["old_date"],
            "new_date": entry["task"].planned_date,
            "title_changed": entry["task"].title != entry["old_title"],
            "priority": entry["priority"],
        }
        for entry in applied_by_id.values()
    ]

    await flush_sync_mutation(db)
    for ch in applied_changes:
        await db.refresh(ch["task"])

    updated_plans = await _sync_daily_plans_for_task_updates(db, uid, applied_changes)

    updated_summaries: list[dict[str, Any]] = []
    for ch in applied_changes:
        task = ch["task"]
        priority = ch["priority"]
        await record_learning_event(
            db,
            uid,
            "task.updated",
            source="coach_draft",
            payload={
                "title": task.title,
                "planned_date": task.planned_date.isoformat() if task.planned_date else None,
                "previous_planned_date": ch["old_date"].isoformat() if ch["old_date"] else None,
                "estimated_minutes": task.estimated_minutes,
                **({"priority": priority} if priority else {}),
            },
            goal_id=int(task.goal_id),
            task_id=int(task.id),
            dedupe_key=f"task.updated:{task.id}:v{task.sync_version}",
        )
        updated_summaries.append({
            "id": int(task.id),
            "title": task.title,
            "from_date": ch["old_date"].isoformat() if ch["old_date"] else None,
            "planned_date": task.planned_date.isoformat() if task.planned_date else None,
            "estimated_minutes": task.estimated_minutes,
            "priority": priority,
        })

    if is_batch:
        return {
            "status": "updated",
            "intent": "update_task",
            "created_type": "task",
            "updated_count": len(updated_summaries),
            "tasks": updated_summaries,
            "updated_plans": updated_plans,
            "route": "/plans" if updated_plans else "/today",
            "label": "查看学习计划" if updated_plans else "查看今日任务",
            "message": f"已批量调整 {len(updated_summaries)} 项学习任务的计划安排",
        }

    single = updated_summaries[0]
    return {
        "status": "updated",
        "intent": "update_task",
        "created_type": "task",
        "id": single["id"],
        "title": single["title"],
        "planned_date": single["planned_date"],
        "estimated_minutes": single["estimated_minutes"],
        "priority": single["priority"],
        "updated_plans": updated_plans,
        "route": "/today",
        "label": "查看今日任务",
        "message": f"已更新任务：{single['title']}",
    }


async def execute_update_material_distillation(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Execute user-confirmed edit, revert, or single-item redistill of a MaterialDistillation."""
    from uuid import uuid4
    from app.services.material_distillation_service import (
        CHAPTER_DISTILL_AGENT,
        CHAPTER_DISTILL_SCENARIO,
        EXTRACTOR_VERSION,
        content_hash,
        revert_material_distillation_by_user,
        update_material_distillation_by_user,
    )

    uid = int(user_id)
    mid = int(draft["material_id"])
    chapter_id = int(draft["chapter_id"]) if draft.get("chapter_id") is not None else None
    scope = str(draft.get("scope") or "").strip().lower() or None
    action = str(draft.get("action") or "edit").strip().lower()

    if action == "edit":
        try:
            res = await update_material_distillation_by_user(
                db,
                uid,
                material_id=mid,
                chapter_id=chapter_id,
                scope=scope,
                summary_index=draft.get("summary_index"),
                concept_updates=draft.get("concept_updates"),
                remove_concept_titles=draft.get("remove_concept_titles"),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            **res,
            "distillation_status": res.get("status"),
            "status": "updated",
            "intent": "update_material_distillation",
            "created_type": "material_distillation",
            "action": "edit",
            "route": f"/materials/{mid}",
            "label": "查看资料蒸馏",
            "message": "已修订资料知识蒸馏并锁定为人工确认版（不会被后台静默覆盖，随时可回退）",
        }

    if action == "revert":
        try:
            res = await revert_material_distillation_by_user(
                db,
                uid,
                material_id=mid,
                chapter_id=chapter_id,
                scope=scope,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            **res,
            "distillation_status": res.get("status"),
            "status": "reverted",
            "intent": "update_material_distillation",
            "created_type": "material_distillation",
            "action": "revert",
            "route": f"/materials/{mid}",
            "label": "查看资料蒸馏",
            "message": "已将资料知识蒸馏恢复至上一版快照",
        }

    if action == "redistill":
        await lock_user_mutation(db, uid)
        mat = await db.scalar(
            select(Material).where(Material.id == mid, Material.user_id == uid)
        )
        if mat is None:
            raise HTTPException(status_code=404, detail="资料不存在或无权操作")
        override_human = bool(draft.get("override_human_confirmed", False))
        now = utc_now_db()

        if chapter_id is not None:
            ch = await db.scalar(
                select(Chapter).where(Chapter.id == chapter_id, Chapter.material_id == mid)
            )
            if ch is None:
                raise HTTPException(status_code=404, detail="章节不存在")
            scope_key = f"ch:{chapter_id}"
            human_row = await db.scalar(
                select(MaterialDistillation.id).where(
                    MaterialDistillation.user_id == uid,
                    MaterialDistillation.material_id == mid,
                    MaterialDistillation.scope_key == scope_key,
                    MaterialDistillation.status == "human_confirmed",
                )
            )
            if human_row is not None and not override_human:
                raise HTTPException(
                    status_code=409,
                    detail="该章节存在你手动确认过的蒸馏版本；如需覆盖重蒸请显式开启覆盖确认。",
                )
            s_hash = content_hash(ch.content or "") if (ch.content or "").strip() else ""
            run_key = f"chdistill:{uid}:{chapter_id}:manual:{uuid4().hex[:8]}:{EXTRACTOR_VERSION}"
            db.add(AgentJob(
                id=uuid4().hex,
                user_id=uid,
                agent=CHAPTER_DISTILL_AGENT,
                task="distill_chapter",
                scenario=CHAPTER_DISTILL_SCENARIO,
                status="pending",
                run_key=run_key,
                payload={
                    "material_id": mid,
                    "chapter_id": chapter_id,
                    "source_hash": s_hash,
                    "priority": 0,
                    "force": True,
                    "force_worthy": True,
                },
                scheduled_for=now,
                created_at=now,
            ))
        else:
            scope_key = "doc"
            human_row = await db.scalar(
                select(MaterialDistillation.id).where(
                    MaterialDistillation.user_id == uid,
                    MaterialDistillation.material_id == mid,
                    MaterialDistillation.scope_key == scope_key,
                    MaterialDistillation.status == "human_confirmed",
                )
            )
            if human_row is not None and not override_human:
                raise HTTPException(
                    status_code=409,
                    detail="该资料存在你手动确认过的蒸馏版本；如需覆盖重蒸请显式开启覆盖确认。",
                )
            s_hash = content_hash(mat.content or "") if (mat.content or "").strip() else ""
            run_key = f"docdistill:{uid}:{mid}:manual:{uuid4().hex[:8]}:{EXTRACTOR_VERSION}"
            db.add(AgentJob(
                id=uuid4().hex,
                user_id=uid,
                agent=CHAPTER_DISTILL_AGENT,
                task="distill_document",
                scenario=CHAPTER_DISTILL_SCENARIO,
                status="pending",
                run_key=run_key,
                payload={
                    "material_id": mid,
                    "source_hash": s_hash,
                    "priority": 0,
                    "force": True,
                    "force_worthy": True,
                },
                scheduled_for=now,
                created_at=now,
            ))
        await db.flush()
        try:
            from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup

            trigger_idle_digest_wakeup("coach_redistill_material")
        except Exception:
            pass
        return {
            "status": "queued",
            "intent": "update_material_distillation",
            "created_type": "material_distillation",
            "action": "redistill",
            "material_id": mid,
            "chapter_id": chapter_id,
            "route": f"/materials/{mid}",
            "label": "查看资料蒸馏",
            "message": "已将指定章节/资料加入优先重蒸队列，完成后将自动保留上一版快照",
        }

    raise HTTPException(status_code=400, detail=f"不支持的蒸馏操作类型: {action}")


async def execute_report_question_dispute(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Execute user-confirmed dispute report or alternative solution recording on a QuestionSource."""
    from app.services.question_distillation_service import report_question_dispute

    uid = int(user_id)
    await lock_user_mutation(db, uid)
    source_id = int(draft["question_source_id"])
    reason_code = str(draft.get("reason_code") or "other").strip()
    note = _collapse_text(draft.get("note"), 1000)
    corrected_answer = _collapse_text(draft.get("corrected_answer"), 1000) or None
    alternative_solution = _collapse_text(draft.get("alternative_solution"), 2000) or None

    outcome = await report_question_dispute(
        db,
        uid,
        source_id,
        reason_code=reason_code,
        note=note,
        corrected_answer=corrected_answer,
        alternative_solution=alternative_solution,
    )
    if outcome.get("status") == "not_found":
        raise HTTPException(status_code=404, detail=f"题源 #{source_id} 不存在或无权操作")
    await db.flush()
    retracted_id = outcome.get("retracted_wrong_question_id")
    retracted = 1 if retracted_id is not None else int(outcome.get("retracted_wrong_questions") or 0)
    return {
        "status": "updated",
        "intent": "report_question_dispute",
        "created_type": "question_dispute",
        "question_source_id": source_id,
        "dispute_state": outcome.get("dispute_state"),
        "retracted_wrong_question_id": retracted_id,
        "retracted_wrong_questions": retracted,
        "route": "/wrong-questions",
        "label": "查看错题本",
        "message": (
            f"已标记题源 #{source_id} 纠错记录并隔离问题分析"
            + (f"，同步撤回 {retracted} 条受污染错题" if retracted > 0 else "")
        ),
    }


async def execute_update_goal(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Execute user-confirmed update to a Goal's metadata/schedule without touching completed history."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)
    goal_id = int(draft["goal_id"])
    goal = await db.scalar(
        select(Goal).where(Goal.id == goal_id, Goal.user_id == uid)
    )
    if goal is None:
        raise HTTPException(status_code=404, detail=f"学习目标 #{goal_id} 不存在或无权操作")

    if draft.get("title") is not None:
        title = _collapse_text(draft["title"], 200)
        if not title:
            raise HTTPException(status_code=400, detail="目标标题不能为空")
        goal.title = title

    if draft.get("description") is not None:
        goal.description = str(draft["description"]).strip()[:2000] or None

    if draft.get("target_level") is not None:
        goal.target_level = _collapse_text(draft["target_level"], 50) or None

    if draft.get("deadline") is not None:
        raw_deadline = str(draft["deadline"]).strip()
        if raw_deadline == "":
            goal.deadline = None
        else:
            try:
                goal.deadline = date.fromisoformat(raw_deadline[:10])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="目标截止日期格式须为 YYYY-MM-DD") from exc

    if draft.get("status") is not None:
        next_status = str(draft["status"]).strip().lower()
        if next_status not in ("active", "paused", "completed"):
            raise HTTPException(status_code=400, detail=f"不支持的目标状态: {next_status}")
        goal.status = next_status

    if draft.get("plan_study_days_per_week") is not None:
        days_pw = int(draft["plan_study_days_per_week"])
        if not (1 <= days_pw <= 7):
            raise HTTPException(status_code=400, detail="每周学习天数必须在 1 到 7 之间")
        goal.plan_study_days_per_week = days_pw

    goal.updated_at = utc_now_db()
    await flush_sync_mutation(db)
    await db.refresh(goal)

    await record_learning_event(
        db,
        uid,
        "goal.updated",
        source="coach_draft",
        payload={
            "title": goal.title,
            "status": goal.status,
            "deadline": goal.deadline.isoformat() if goal.deadline else None,
            "target_level": goal.target_level,
        },
        goal_id=int(goal.id),
        dedupe_key=f"goal.updated:{goal.id}:v{goal.sync_version}",
    )

    return {
        "status": "updated",
        "intent": "update_goal",
        "created_type": "goal",
        "id": int(goal.id),
        "title": goal.title,
        "goal_status": goal.status,
        "deadline": goal.deadline.isoformat() if goal.deadline else None,
        "target_level": goal.target_level,
        "route": "/goals",
        "label": "查看学习目标",
        "message": f"已更新学习目标：{goal.title}",
    }


async def execute_omniscient_write_draft(
    db: AsyncSession,
    user_id: int,
    intent: str,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Dispatch one of the governed write-draft executors."""
    if intent == "manage_memories":
        return await execute_manage_memories(db, user_id, draft)
    if intent == "update_learner_dna":
        return await execute_update_learner_dna(db, user_id, draft)
    if intent == "update_note":
        return await execute_update_note(db, user_id, draft)
    if intent == "organize_materials":
        return await execute_organize_materials(db, user_id, draft)
    if intent == "update_review_card":
        return await execute_update_review_card(db, user_id, draft)
    if intent == "update_wrong_question":
        return await execute_update_wrong_question(db, user_id, draft)
    if intent == "update_task":
        return await execute_update_task(db, user_id, draft)
    if intent == "update_material_distillation":
        return await execute_update_material_distillation(db, user_id, draft)
    if intent == "report_question_dispute":
        return await execute_report_question_dispute(db, user_id, draft)
    if intent == "update_goal":
        return await execute_update_goal(db, user_id, draft)
    raise ValueError(f"unsupported_omniscient_write_draft:{intent}")
