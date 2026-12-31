"""Focus Endurance & Active-Rest Cognitive Ergonomics Service.

Pure-domain analysis core (0 DB calls, 0 LLM calls, 0 implicit ``datetime.now()``)
plus a read-only async DB loader over ``Pomodoro`` and ``DailyStat``.

Core principles:
- Active Rest (主动休息保高能区): taking a brief 3-5 min recovery break while
  energy still has headroom (~80%, rebounding to ~85-87%) preserves the >=60%
  sustainable focus zone far better than grinding continuously (>=90 min) into
  burnout collapse.
- Observable Focus Endurance Growth (专注续航成长): compare an earlier baseline
  window (days -28..-8) against the recent 7 days (days -7..0) using only real
  completed focus blocks (never demo/simulation records).
- Strict epistemic honesty: fewer than 3 completed focus blocks yields
  ``has_sufficient_evidence=False`` and ``prompt_hint=""``; never fabricate
  progress, praise, or personality labels.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
import math
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.pomodoro import DailyStat, Pomodoro
from app.services.p1_behavior_coach_service import BANNED_PERSONALITY_LABEL_RE
from app.utils.utc import to_db_utc, to_utc, to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

RECENT_WINDOW_DAYS = 7
BASELINE_START_DAYS = 28
MIN_COMPLETED_FOR_EVIDENCE = 3

ACTIVE_REST_MIN_BREAK_MINUTES = 3.0
CONSECUTIVE_BOUT_MAX_GAP_MINUTES = 60.0
MARATHON_STRETCH_MINUTES = 90.0

SESSION_GROWTH_MIN_DELTA_MINUTES = 5.0
DAILY_GROWTH_MIN_DELTA_MINUTES = 30.0
HIGH_ENDURANCE_DAILY_MINUTES = 180.0
MAX_VALID_MINUTES = 1440.0

NON_REAL_RECORD_ORIGINS: frozenset[str] = frozenset({"demo", "simulation"})

FOCUS_PERSONALITY_LABEL_RE = re.compile(
    r"(?:自律|不自律|懒惰|偷懒|懒散|毅力差|没毅力|自控力差|拖延症|"
    r"\b(?:self[- ]?disciplined|disciplined|undisciplined|lazy|weak\s+willpower|"
    r"lack\s+of\s+willpower|procrastinator)\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _FocusBlock:
    """Normalized, verified completed focus block inside the 28-day window."""

    start_dt: datetime
    end_dt: datetime
    anchor_dt: datetime
    minutes: float


def parse_utc_datetime(value: datetime | date | str | None) -> datetime | None:
    """Normalize a datetime, date, or ISO-8601/RFC 3339 string to aware UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_utc(value)
    if isinstance(value, date):
        return to_utc(datetime(value.year, value.month, value.day))
    text = str(value).strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if isinstance(parsed, date) and not isinstance(parsed, datetime):
        return to_utc(datetime(parsed.year, parsed.month, parsed.day))
    return to_utc(parsed)


def _parse_utc_date(value: datetime | date | str | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_utc(value).date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 10:
        try:
            return date.fromisoformat(text)
        except ValueError:
            pass
    parsed = parse_utc_datetime(text)
    return parsed.date() if parsed is not None else None


def _valid_positive_minutes(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(num) or not (0.0 < num <= MAX_VALID_MINUTES):
        return None
    return round(num, 2)


def _get_field(item: Mapping[str, Any] | Any, name: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def _coerce_focus_block(item: Mapping[str, Any] | Pomodoro) -> tuple[_FocusBlock | None, str]:
    """Return ``(block, status)`` where status is ok / non_real / incomplete / invalid."""
    origin = str(_get_field(item, "record_origin", "") or "").strip().lower()
    if origin in NON_REAL_RECORD_ORIGINS:
        return None, "non_real"

    completed = _get_field(item, "completed", False)
    if completed is not True:
        return None, "incomplete"

    started_dt = parse_utc_datetime(_get_field(item, "started_at"))
    ended_dt = parse_utc_datetime(_get_field(item, "ended_at"))
    created_dt = parse_utc_datetime(_get_field(item, "created_at"))

    if started_dt is not None and ended_dt is not None and ended_dt < started_dt:
        return None, "invalid"

    raw_actual = _get_field(item, "actual_duration")
    if raw_actual is not None:
        minutes = _valid_positive_minutes(raw_actual)
        if minutes is None:
            return None, "invalid"
    else:
        raw_dur = _get_field(item, "duration")
        if raw_dur is None and isinstance(item, Mapping):
            raw_dur = item.get("minutes", item.get("duration_minutes"))
        minutes = _valid_positive_minutes(raw_dur)
        if minutes is None and started_dt is not None and ended_dt is not None:
            wall_minutes = (ended_dt - started_dt).total_seconds() / 60.0
            minutes = _valid_positive_minutes(wall_minutes)
        if minutes is None:
            return None, "invalid"

    if started_dt is not None and ended_dt is not None:
        start_dt = started_dt
        end_dt = ended_dt
        anchor_dt = ended_dt
    elif started_dt is not None:
        start_dt = started_dt
        end_dt = started_dt + timedelta(minutes=minutes)
        anchor_dt = started_dt
    elif ended_dt is not None:
        end_dt = ended_dt
        start_dt = ended_dt - timedelta(minutes=minutes)
        anchor_dt = ended_dt
    elif created_dt is not None:
        end_dt = created_dt
        start_dt = created_dt - timedelta(minutes=minutes)
        anchor_dt = created_dt
    else:
        return None, "invalid"

    return _FocusBlock(start_dt=start_dt, end_dt=end_dt, anchor_dt=anchor_dt, minutes=minutes), "ok"


def _fmt_minutes(value: float | int | None) -> str:
    if value is None:
        return "0"
    rounded = round(float(value), 1)
    if abs(rounded - round(rounded)) < 0.05:
        return str(int(round(rounded)))
    return f"{rounded:.1f}"


def _build_window_metrics(
    blocks: Sequence[_FocusBlock],
    daily_minutes: Mapping[date, float],
    *,
    days_range: str,
) -> dict[str, Any]:
    completed_count = len(blocks)
    block_total = round(sum(b.minutes for b in blocks), 1)
    active_day_totals = [v for v in daily_minutes.values() if v > 0.0]
    active_days = len(active_day_totals)
    combined_total = round(sum(active_day_totals), 1) if active_day_totals else block_total

    avg_session = round(block_total / completed_count, 1) if completed_count else None
    max_session = round(max(b.minutes for b in blocks), 1) if completed_count else None
    avg_active_day = round(combined_total / active_days, 1) if active_days else None

    return {
        "days_range": days_range,
        "completed_count": completed_count,
        "active_days": active_days,
        "total_minutes": combined_total,
        "avg_session_minutes": avg_session,
        "avg_active_day_minutes": avg_active_day,
        "max_session_minutes": max_session,
    }


def _analyze_active_rest_cadence(recent_blocks: Sequence[_FocusBlock]) -> dict[str, Any]:
    if not recent_blocks:
        return {
            "cadence_status": "no_recent_sessions",
            "marathon_stretch_detected": False,
            "marathon_stretch_count": 0,
            "max_continuous_stretch_minutes": 0.0,
            "healthy_break_count": 0,
            "no_break_transition_count": 0,
            "avg_healthy_break_minutes": None,
            "needs_active_rest_cue": False,
        }

    ordered = sorted(recent_blocks, key=lambda b: (b.start_dt, b.end_dt))
    stretches: list[float] = []
    healthy_break_gaps: list[float] = []
    no_break_transitions = 0

    current_stretch = ordered[0].minutes
    prev_end = ordered[0].end_dt

    for blk in ordered[1:]:
        gap_minutes = (blk.start_dt - prev_end).total_seconds() / 60.0
        if gap_minutes < ACTIVE_REST_MIN_BREAK_MINUTES:
            no_break_transitions += 1
            current_stretch += blk.minutes
            if blk.end_dt > prev_end:
                prev_end = blk.end_dt
        else:
            stretches.append(current_stretch)
            if gap_minutes <= CONSECUTIVE_BOUT_MAX_GAP_MINUTES:
                healthy_break_gaps.append(gap_minutes)
            current_stretch = blk.minutes
            prev_end = blk.end_dt

    stretches.append(current_stretch)

    max_stretch = round(max(stretches), 1)
    marathon_stretches = [s for s in stretches if s >= MARATHON_STRETCH_MINUTES]
    marathon_detected = len(marathon_stretches) > 0
    healthy_break_count = len(healthy_break_gaps)
    avg_break = (
        round(sum(healthy_break_gaps) / healthy_break_count, 1)
        if healthy_break_count > 0
        else None
    )

    if marathon_detected:
        cadence_status = "marathon_burnout_risk"
    elif healthy_break_count >= 1 and no_break_transitions <= healthy_break_count:
        cadence_status = "healthy_active_rest"
    else:
        cadence_status = "steady"

    return {
        "cadence_status": cadence_status,
        "marathon_stretch_detected": marathon_detected,
        "marathon_stretch_count": len(marathon_stretches),
        "max_continuous_stretch_minutes": max_stretch,
        "healthy_break_count": healthy_break_count,
        "no_break_transition_count": no_break_transitions,
        "avg_healthy_break_minutes": avg_break,
        "needs_active_rest_cue": marathon_detected,
    }


def _contains_personality_label(text: str) -> bool:
    return bool(BANNED_PERSONALITY_LABEL_RE.search(text) or FOCUS_PERSONALITY_LABEL_RE.search(text))


def format_focus_endurance_for_coach(
    summary: Mapping[str, Any] | None,
    locale: str = "zh-CN",
) -> str:
    """Format verified focus endurance and active-rest cues into plain coach guidance.

    Returns ``""`` when evidence is insufficient (<3 completed focus blocks) or
    there are no recent completed sessions in the last 7 days. Never uses
    personality labels.
    """
    if not isinstance(summary, Mapping) or not summary.get("has_sufficient_evidence"):
        return ""

    recent = summary.get("recent_window") or {}
    baseline = summary.get("baseline_window") or {}
    progression = summary.get("progression") or {}
    active_rest = summary.get("active_rest") or {}

    recent_count = int(recent.get("completed_count") or 0)
    if recent_count <= 0:
        return ""

    is_en = str(locale or "").strip().lower().startswith("en")
    parts: list[str] = []

    session_grew = bool(progression.get("session_duration_grew"))
    daily_grew = bool(progression.get("daily_endurance_grew"))
    r_avg = _fmt_minutes(recent.get("avg_session_minutes"))
    b_avg = _fmt_minutes(baseline.get("avg_session_minutes"))
    r_day = _fmt_minutes(recent.get("avg_active_day_minutes"))
    b_day = _fmt_minutes(baseline.get("avg_active_day_minutes"))

    if session_grew and daily_grew:
        if is_en:
            parts.append(
                f"Observed endurance growth over {recent_count} recent completed focus blocks: "
                f"average session length rose from {b_avg} min to {r_avg} min, and active-day "
                f"total rose from {b_day} min to {r_day} min; you may briefly acknowledge this "
                "concrete progress using only real minutes and session counts."
            )
        else:
            parts.append(
                f"近7天专注续航有实测提升（已完成{recent_count}个专注块）：单次均长由早期{b_avg}分钟升至{r_avg}分钟，"
                f"活跃日均由{b_day}分钟升至{r_day}分钟；可在合适时机简短肯定这一可观测时长变化，仅陈述真实分钟数与次数。"
            )
    elif session_grew:
        if is_en:
            parts.append(
                f"Observed session endurance growth over {recent_count} recent completed blocks: "
                f"average length rose from {b_avg} min to {r_avg} min; acknowledge factually when relevant."
            )
        else:
            parts.append(
                f"近7天单次专注续航有实测提升（已完成{recent_count}个专注块）：单次均长由早期{b_avg}分钟升至{r_avg}分钟；"
                "可在合适时机简短肯定这一真实时长变化。"
            )
    elif daily_grew:
        if is_en:
            parts.append(
                f"Observed daily focus capacity growth over {recent_count} recent completed blocks: "
                f"active-day total rose from {b_day} min to {r_day} min; acknowledge factually when relevant."
            )
        else:
            parts.append(
                f"近7天活跃日专注续航有实测提升（已完成{recent_count}个专注块）：活跃日均由早期{b_day}分钟升至{r_day}分钟；"
                "可在合适时机简短肯定这一真实时长变化。"
            )

    cadence_status = str(active_rest.get("cadence_status") or "")
    max_stretch = _fmt_minutes(active_rest.get("max_continuous_stretch_minutes"))
    avg_break = _fmt_minutes(active_rest.get("avg_healthy_break_minutes"))
    healthy_breaks = int(active_rest.get("healthy_break_count") or 0)

    if active_rest.get("marathon_stretch_detected"):
        if is_en:
            parts.append(
                f"A continuous {max_stretch}-min focus stretch without a 3+ min break occurred in the last 7 days; "
                "gently suggest taking a 3-5 min active break while energy is still around 80% (rebounding to ~85%) "
                "to stay above the 60% sustainable focus zone instead of grinding into exhaustion."
            )
        else:
            parts.append(
                f"近7天出现连续约{max_stretch}分钟未满3分钟间歇的连轴专注段；建议在精力尚有余量（约80%高能区）时温和提示先主动小憩3-5分钟回血至约85%，"
                "稳守60%以上可持续专注区间，避免拖到精力耗竭后再花数小时恢复。"
            )
    elif cadence_status == "healthy_active_rest":
        if is_en:
            parts.append(
                f"Recent consecutive focus blocks kept a healthy active-rest rhythm (~{avg_break}-min break across "
                f"{healthy_breaks} gaps, longest continuous stretch {max_stretch} min), preserving the 60%+ "
                "sustainable focus zone; support this steady cadence rather than pushing marathon stretches."
            )
        else:
            parts.append(
                f"近7天连续专注块间已形成约{avg_break}分钟的主动小憩节奏（{healthy_breaks}次间歇，最长连续段{max_stretch}分钟），"
                "有助于在精力余量充足时小步回血、稳守60%以上高能专注区；顺势保持该节奏即可，不催促连轴硬撑。"
            )
    elif not parts:
        if is_en:
            parts.append(
                f"Completed {recent_count} focus blocks in the last 7 days (avg {r_avg} min/block, "
                f"{r_day} min/active day); pace study steps to this observed span and encourage "
                "brief 3-5 min active breaks while energy is still high."
            )
        else:
            parts.append(
                f"近7天已完成{recent_count}个专注块（单次均长{r_avg}分钟，活跃日均{r_day}分钟）；"
                "拆解任务时贴合该实际续航，并鼓励在精力尚有余量时留出3-5分钟主动小憩以维持高能专注。"
            )

    rendered = " ".join(p.strip() for p in parts if p and p.strip()).strip()
    if not rendered or _contains_personality_label(rendered):
        return ""
    return rendered


def analyze_focus_endurance(
    records: Sequence[Mapping[str, Any] | Pomodoro],
    *,
    now_utc: datetime | str,
    daily_stats: Sequence[Mapping[str, Any] | DailyStat] | None = None,
    locale: str = "zh-CN",
) -> dict[str, Any]:
    """Pure-domain focus endurance and active-rest analyzer.

    Strict invariants:
    - 0 DB calls, 0 LLM calls, 0 implicit ``datetime.now()`` (``now_utc`` is mandatory).
    - Excludes ``demo`` and ``simulation`` records as well as incomplete blocks.
    - Returns ``has_sufficient_evidence=False`` and ``prompt_hint=""`` whenever
      fewer than 3 completed focus blocks exist inside the 28-day window.
    """
    now_dt = parse_utc_datetime(now_utc)
    if now_dt is None:
        raise ValueError("now_utc is required for pure-domain analyze_focus_endurance")

    recent_start = now_dt - timedelta(days=RECENT_WINDOW_DAYS)
    baseline_start = now_dt - timedelta(days=BASELINE_START_DAYS)

    baseline_blocks: list[_FocusBlock] = []
    recent_blocks: list[_FocusBlock] = []
    baseline_daily: dict[date, float] = defaultdict(float)
    recent_daily: dict[date, float] = defaultdict(float)

    excluded_non_real = 0
    excluded_incomplete = 0
    excluded_outside_window = 0

    for item in records or ():
        block, status = _coerce_focus_block(item)
        if status == "non_real":
            excluded_non_real += 1
            continue
        if status == "incomplete":
            excluded_incomplete += 1
            continue
        if block is None:
            continue

        if block.anchor_dt > now_dt or block.anchor_dt < baseline_start:
            excluded_outside_window += 1
            continue

        day_key = block.anchor_dt.date()
        if block.anchor_dt >= recent_start:
            recent_blocks.append(block)
            recent_daily[day_key] += block.minutes
        else:
            baseline_blocks.append(block)
            baseline_daily[day_key] += block.minutes

    # Complement daily totals from DailyStat without double-counting Pomodoro days.
    daily_stat_days_used = 0
    recent_start_date = recent_start.date()
    baseline_start_date = baseline_start.date()
    now_date = now_dt.date()
    for stat in daily_stats or ():
        stat_day = _parse_utc_date(_get_field(stat, "date") or _get_field(stat, "created_at"))
        stat_minutes = _valid_positive_minutes(_get_field(stat, "study_time"))
        if stat_day is None or stat_minutes is None:
            continue
        if stat_day > now_date or stat_day < baseline_start_date:
            continue
        if stat_day >= recent_start_date:
            if stat_minutes > recent_daily.get(stat_day, 0.0):
                recent_daily[stat_day] = stat_minutes
                daily_stat_days_used += 1
        else:
            if stat_minutes > baseline_daily.get(stat_day, 0.0):
                baseline_daily[stat_day] = stat_minutes
                daily_stat_days_used += 1

    total_completed = len(baseline_blocks) + len(recent_blocks)
    has_sufficient_evidence = total_completed >= MIN_COMPLETED_FOR_EVIDENCE

    baseline_window = _build_window_metrics(
        baseline_blocks, baseline_daily, days_range="-28..-8"
    )
    recent_window = _build_window_metrics(
        recent_blocks, recent_daily, days_range="-7..0"
    )

    if not has_sufficient_evidence:
        active_rest = {
            "cadence_status": "insufficient_evidence",
            "marathon_stretch_detected": False,
            "marathon_stretch_count": 0,
            "max_continuous_stretch_minutes": 0.0,
            "healthy_break_count": 0,
            "no_break_transition_count": 0,
            "avg_healthy_break_minutes": None,
            "needs_active_rest_cue": False,
        }
        progression = {
            "has_baseline_comparison": False,
            "avg_session_delta_minutes": None,
            "avg_active_day_delta_minutes": None,
            "session_duration_grew": False,
            "daily_endurance_grew": False,
            "sustained_high_endurance": False,
        }
    else:
        active_rest = _analyze_active_rest_cadence(recent_blocks)
        b_avg = baseline_window["avg_session_minutes"]
        r_avg = recent_window["avg_session_minutes"]
        b_day = baseline_window["avg_active_day_minutes"]
        r_day = recent_window["avg_active_day_minutes"]

        has_baseline_comparison = (
            baseline_window["completed_count"] >= 1
            and recent_window["completed_count"] >= 1
        )
        avg_session_delta = (
            round(r_avg - b_avg, 1)
            if (b_avg is not None and r_avg is not None)
            else None
        )
        avg_day_delta = (
            round(r_day - b_day, 1)
            if (b_day is not None and r_day is not None)
            else None
        )
        session_duration_grew = bool(
            baseline_window["completed_count"] >= 2
            and recent_window["completed_count"] >= 2
            and avg_session_delta is not None
            and avg_session_delta >= SESSION_GROWTH_MIN_DELTA_MINUTES
        )
        daily_endurance_grew = bool(
            baseline_window["active_days"] >= 1
            and recent_window["active_days"] >= 1
            and recent_window["completed_count"] >= 2
            and avg_day_delta is not None
            and avg_day_delta >= DAILY_GROWTH_MIN_DELTA_MINUTES
        )
        sustained_high_endurance = bool(
            r_day is not None and r_day >= HIGH_ENDURANCE_DAILY_MINUTES
        )
        progression = {
            "has_baseline_comparison": has_baseline_comparison,
            "avg_session_delta_minutes": avg_session_delta,
            "avg_active_day_delta_minutes": avg_day_delta,
            "session_duration_grew": session_duration_grew,
            "daily_endurance_grew": daily_endurance_grew,
            "sustained_high_endurance": sustained_high_endurance,
        }

    summary: dict[str, Any] = {
        "has_sufficient_evidence": has_sufficient_evidence,
        "min_completed_required": MIN_COMPLETED_FOR_EVIDENCE,
        "evaluated_at": to_utc_iso(now_dt),
        "total_completed_count": total_completed,
        "excluded_non_real_count": excluded_non_real,
        "excluded_incomplete_count": excluded_incomplete,
        "excluded_outside_window_count": excluded_outside_window,
        "daily_stat_days_used": daily_stat_days_used,
        "baseline_window": baseline_window,
        "recent_window": recent_window,
        "progression": progression,
        "active_rest": active_rest,
        "prompt_hint": "",
    }
    summary["prompt_hint"] = format_focus_endurance_for_coach(summary, locale=locale)
    return summary


async def load_focus_endurance_summary(
    db: AsyncSession,
    user_id: int,
    *,
    now_utc: datetime | str | None = None,
    locale: str = "zh-CN",
) -> dict[str, Any]:
    """Read-only async loader over ``Pomodoro`` and ``DailyStat``."""
    uid = int(user_id)
    now_dt = parse_utc_datetime(now_utc) if now_utc is not None else to_utc(utc_now_db())
    if now_dt is None:
        now_dt = to_utc(utc_now_db())

    # 1-day buffer on SQL filter; exact UTC boundaries enforced in pure analyzer.
    since_db = to_db_utc(now_dt - timedelta(days=BASELINE_START_DAYS + 1))

    pomo_rows = list(
        (
            await db.scalars(
                select(Pomodoro)
                .where(
                    Pomodoro.user_id == uid,
                    Pomodoro.completed.is_(True),
                    func.coalesce(
                        Pomodoro.ended_at,
                        Pomodoro.started_at,
                        Pomodoro.created_at,
                    )
                    >= since_db,
                )
                .order_by(
                    func.coalesce(
                        Pomodoro.started_at,
                        Pomodoro.ended_at,
                        Pomodoro.created_at,
                    ).asc(),
                    Pomodoro.id.asc(),
                )
            )
        ).all()
    )

    stat_rows: list[DailyStat] = []
    try:
        stat_rows = list(
            (
                await db.scalars(
                    select(DailyStat)
                    .where(
                        DailyStat.user_id == uid,
                        func.coalesce(DailyStat.date, DailyStat.created_at) >= since_db,
                    )
                    .order_by(
                        func.coalesce(DailyStat.date, DailyStat.created_at).asc(),
                        DailyStat.id.asc(),
                    )
                )
            ).all()
        )
    except Exception as exc:
        logger.debug("focus_endurance daily_stats fallback user_id=%s err=%s", uid, exc)
        stat_rows = []

    return analyze_focus_endurance(
        pomo_rows,
        now_utc=now_dt,
        daily_stats=stat_rows,
        locale=locale,
    )


__all__ = [
    "ACTIVE_REST_MIN_BREAK_MINUTES",
    "BASELINE_START_DAYS",
    "CONSECUTIVE_BOUT_MAX_GAP_MINUTES",
    "DAILY_GROWTH_MIN_DELTA_MINUTES",
    "FOCUS_PERSONALITY_LABEL_RE",
    "HIGH_ENDURANCE_DAILY_MINUTES",
    "MARATHON_STRETCH_MINUTES",
    "MIN_COMPLETED_FOR_EVIDENCE",
    "NON_REAL_RECORD_ORIGINS",
    "RECENT_WINDOW_DAYS",
    "SESSION_GROWTH_MIN_DELTA_MINUTES",
    "analyze_focus_endurance",
    "format_focus_endurance_for_coach",
    "load_focus_endurance_summary",
    "parse_utc_datetime",
]
