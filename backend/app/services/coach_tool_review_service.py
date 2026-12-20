"""Coach daily tool self-review: rank hot tools & skills from real usage without LLM cost.

Reads recent ``chat_tool_calls`` receipts per user (14-day recency-decayed window),
promotes high-frequency reliable tools into the progressive-disclosure hot pool,
demotes persistently failing tools back to on-demand loading, and prioritizes
recently used built-in Skills in ``load_skill``.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
import math
import time
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatToolCall
from app.utils.utc import utc_now_db

logger = logging.getLogger(__name__)

REVIEW_LOOKBACK_DAYS = 14
DECAY_HALF_LIFE_DAYS = 7.0
CACHE_TTL_SECONDS = 6 * 3600
MAX_REVIEW_CACHE_ENTRIES = 2048
SCHEDULER_POLL_SECONDS = 6 * 3600
SCHEDULER_STARTUP_DELAY_SECONDS = 45
DEMOTION_MIN_CALLS = 3
DEMOTION_ERROR_RATE = 0.5
HOT_POOL_LIMIT = 8
SKILL_RANK_LIMIT = 8

# Meta / internal runtime records that should never be ranked as dynamic business tools.
IGNORED_TOOL_NAMES = frozenset({
    "load_tools",
    "load_skill",
    "user_steer",
    "read_session_state",
    "update_session_state",
})

# Fixed core tools always live in the initial hot pool, so don't spend dynamic slots on them.
CORE_TOOL_NAMES = frozenset({
    "search_materials",
    "read_material",
    "search_notes",
    "update_session_state",
})

DEFAULT_DYNAMIC_HOT_TOOLS: tuple[str, ...] = (
    "web_search",
    "fetch_url",
    "present_mindmap",
    "present_question_set",
    "create_note",
)

DEFAULT_SKILL_ORDER: tuple[str, ...] = (
    "interactive_card",
    "diagram",
    "compare",
    "feynman",
    "socratic",
    "deepread",
    "quiz",
    "roadmap",
)


@dataclass(frozen=True)
class ToolUsageStat:
    tool_name: str
    total_calls: int
    ok_calls: int
    error_calls: int
    score: float
    demoted: bool


@dataclass(frozen=True)
class CoachToolReviewSnapshot:
    user_id: int
    reviewed_day: str
    computed_at_mono: float
    hot_tools: tuple[str, ...]
    demoted_tools: frozenset[str]
    ranked_skills: tuple[str, ...]
    stats: tuple[ToolUsageStat, ...] = ()


_REVIEW_CACHE: OrderedDict[int, CoachToolReviewSnapshot] = OrderedDict()
_LAST_FULL_REVIEW_DAY: str | None = None


def _store_tool_review_cache(
    user_id: int,
    snapshot: CoachToolReviewSnapshot,
    *,
    max_entries: int = MAX_REVIEW_CACHE_ENTRIES,
) -> None:
    key = int(user_id)
    _REVIEW_CACHE[key] = snapshot
    _REVIEW_CACHE.move_to_end(key)
    limit = max(1, int(max_entries))
    while len(_REVIEW_CACHE) > limit:
        _REVIEW_CACHE.popitem(last=False)


def clear_tool_review_cache(user_id: int | None = None) -> None:
    """Clear cached tool review snapshots (primarily for tests or manual refresh)."""
    global _LAST_FULL_REVIEW_DAY
    if user_id is None:
        _REVIEW_CACHE.clear()
        _LAST_FULL_REVIEW_DAY = None
    else:
        _REVIEW_CACHE.pop(int(user_id), None)


def _utc_day_str(now: datetime | None = None) -> str:
    dt = now or utc_now_db()
    return dt.strftime("%Y-%m-%d")


def _age_days(created_at: datetime | None, now: datetime) -> float:
    if created_at is None:
        return 0.0
    if created_at.tzinfo is not None and now.tzinfo is None:
        created_at = created_at.astimezone(timezone.utc).replace(tzinfo=None)
    elif created_at.tzinfo is None and now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    delta = (now - created_at).total_seconds()
    return max(0.0, delta / 86400.0)


def compute_tool_review_from_rows(
    user_id: int,
    rows: Iterable[tuple[str, str, str | None, datetime | None]],
    *,
    now: datetime | None = None,
) -> CoachToolReviewSnapshot:
    """Pure scoring function over ``(tool_name, status, args_json, created_at)`` rows."""
    current = now or utc_now_db()
    tool_totals: dict[str, int] = defaultdict(int)
    tool_oks: dict[str, int] = defaultdict(int)
    tool_errors: dict[str, int] = defaultdict(int)
    tool_ok_weight: dict[str, float] = defaultdict(float)
    skill_weights: dict[str, float] = defaultdict(float)

    for raw_name, raw_status, raw_args, created_at in rows:
        name = str(raw_name or "").strip()
        if not name:
            continue
        status = str(raw_status or "").strip().lower()
        age = _age_days(created_at, current)
        decay = math.exp(-age / DECAY_HALF_LIFE_DAYS)

        if name == "load_skill" and status == "ok" and raw_args:
            try:
                parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                skill_id = str((parsed or {}).get("skill_id") or "").strip()
                if skill_id:
                    skill_weights[skill_id] += decay
            except Exception:
                pass
            continue

        if name in IGNORED_TOOL_NAMES or name in CORE_TOOL_NAMES:
            continue

        tool_totals[name] += 1
        if status == "ok":
            tool_oks[name] += 1
            tool_ok_weight[name] += decay
        else:
            tool_errors[name] += 1

    stats: list[ToolUsageStat] = []
    demoted: set[str] = set()
    for tool_name, total in tool_totals.items():
        ok_count = tool_oks[tool_name]
        err_count = tool_errors[tool_name]
        err_rate = err_count / total if total > 0 else 0.0
        is_demoted = total >= DEMOTION_MIN_CALLS and err_rate >= DEMOTION_ERROR_RATE
        if is_demoted:
            demoted.add(tool_name)
            score = 0.0
        else:
            score = tool_ok_weight[tool_name] * (1.0 - 0.5 * err_rate)
        stats.append(ToolUsageStat(
            tool_name=tool_name,
            total_calls=total,
            ok_calls=ok_count,
            error_calls=err_count,
            score=round(score, 4),
            demoted=is_demoted,
        ))

    stats.sort(key=lambda item: (-item.score, -item.ok_calls, item.tool_name))

    hot_ranked: list[str] = []
    for item in stats:
        if item.demoted or item.score <= 0.0:
            continue
        hot_ranked.append(item.tool_name)
        if len(hot_ranked) >= HOT_POOL_LIMIT:
            break

    # Cold-start / sparse backfill from balanced defaults (skipping demoted tools).
    for fallback in DEFAULT_DYNAMIC_HOT_TOOLS:
        if len(hot_ranked) >= HOT_POOL_LIMIT:
            break
        if fallback not in hot_ranked and fallback not in demoted:
            hot_ranked.append(fallback)

    ranked_skills: list[str] = [
        sid for sid, _ in sorted(skill_weights.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    for sid in DEFAULT_SKILL_ORDER:
        if sid not in ranked_skills:
            ranked_skills.append(sid)

    return CoachToolReviewSnapshot(
        user_id=user_id,
        reviewed_day=_utc_day_str(current),
        computed_at_mono=time.monotonic(),
        hot_tools=tuple(hot_ranked[:HOT_POOL_LIMIT]),
        demoted_tools=frozenset(demoted),
        ranked_skills=tuple(ranked_skills[:SKILL_RANK_LIMIT]),
        stats=tuple(stats[:20]),
    )


def default_tool_review_snapshot(user_id: int = 0) -> CoachToolReviewSnapshot:
    return CoachToolReviewSnapshot(
        user_id=user_id,
        reviewed_day=_utc_day_str(),
        computed_at_mono=time.monotonic(),
        hot_tools=DEFAULT_DYNAMIC_HOT_TOOLS,
        demoted_tools=frozenset(),
        ranked_skills=DEFAULT_SKILL_ORDER,
        stats=(),
    )


async def refresh_user_tool_review(
    db: AsyncSession,
    user_id: int,
    *,
    now: datetime | None = None,
) -> CoachToolReviewSnapshot:
    """Recompute and cache one user's tool & skill review from the last 14 days."""
    if user_id <= 0:
        return default_tool_review_snapshot(0)
    current = now or utc_now_db()
    cutoff = current - timedelta(days=REVIEW_LOOKBACK_DAYS)
    result = await db.execute(
        select(
            ChatToolCall.tool_name,
            ChatToolCall.status,
            ChatToolCall.args,
            ChatToolCall.created_at,
        )
        .where(
            ChatToolCall.user_id == user_id,
            ChatToolCall.created_at >= cutoff,
        )
        .order_by(ChatToolCall.created_at.desc())
        .limit(800)
    )
    rows = result.all()
    snapshot = compute_tool_review_from_rows(user_id, rows, now=current)
    _store_tool_review_cache(user_id, snapshot)
    return snapshot


async def get_user_tool_review(
    db: AsyncSession | None,
    user_id: int,
    *,
    force_refresh: bool = False,
) -> CoachToolReviewSnapshot:
    """Return cached daily tool review snapshot, lazily computing on cache miss/expiry."""
    if user_id <= 0:
        return default_tool_review_snapshot(0)
    today = _utc_day_str()
    key = int(user_id)
    cached = _REVIEW_CACHE.get(key)
    if (
        not force_refresh
        and cached is not None
        and cached.reviewed_day == today
        and (time.monotonic() - cached.computed_at_mono) < CACHE_TTL_SECONDS
    ):
        _REVIEW_CACHE.move_to_end(key)
        return cached
    if db is None:
        return cached or default_tool_review_snapshot(user_id)
    try:
        return await refresh_user_tool_review(db, user_id)
    except Exception as exc:
        logger.warning("coach tool review lookup skipped user_id=%s: %s", user_id, exc)
        return cached or default_tool_review_snapshot(user_id)


async def run_daily_coach_tool_review_cycle(
    session_maker,
    *,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, int]:
    """Daily background self-review across active users (zero LLM cost)."""
    global _LAST_FULL_REVIEW_DAY
    current = now or utc_now_db()
    today = _utc_day_str(current)
    if not force and _LAST_FULL_REVIEW_DAY == today:
        return {"users_reviewed": 0, "demoted_total": 0}

    cutoff = current - timedelta(days=REVIEW_LOOKBACK_DAYS)
    async with session_maker() as db:
        user_ids = list(
            (await db.scalars(
                select(ChatToolCall.user_id).distinct().where(ChatToolCall.created_at >= cutoff)
            )).all()
        )

    reviewed = 0
    demoted_total = 0
    for uid in user_ids:
        try:
            async with session_maker() as db:
                snap = await refresh_user_tool_review(db, int(uid), now=current)
            reviewed += 1
            demoted_total += len(snap.demoted_tools)
        except Exception as exc:
            logger.warning("coach daily tool review failed user_id=%s: %s", uid, exc)

    _LAST_FULL_REVIEW_DAY = today
    return {"users_reviewed": reviewed, "demoted_total": demoted_total}


async def run_coach_tool_review_scheduler(session_maker) -> None:
    """Lifespan background loop running the coach daily tool self-review."""
    await asyncio.sleep(SCHEDULER_STARTUP_DELAY_SECONDS)
    while True:
        try:
            summary = await run_daily_coach_tool_review_cycle(session_maker)
            if summary["users_reviewed"] > 0:
                logger.info(
                    "Coach daily tool self-review finished: users=%d demoted_tools=%d",
                    summary["users_reviewed"],
                    summary["demoted_total"],
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Coach daily tool review scheduler error: %s", exc)
        await asyncio.sleep(SCHEDULER_POLL_SECONDS)
