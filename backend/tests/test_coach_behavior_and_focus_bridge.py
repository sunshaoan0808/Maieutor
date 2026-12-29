"""Tests for focus_endurance_service and coach_behavior_bridge.

Covers:
1. Pure-domain ``analyze_focus_endurance``:
   - Explicit ``now_utc`` requirement (0 implicit clocks).
   - Sparse-data epistemic silence (<3 completed real pomodoros) & exclusion of
     demo/simulation/incomplete/out-of-window records.
   - Observable focus endurance progression (baseline days -28..-8 vs recent
     days -7..0: session duration growth 15m -> 35m and daily total 30m -> 210m).
   - Marathon burnout-risk detection (>=90 min continuous stretch without >=3 min
     break, both chained back-to-back blocks and single long blocks).
   - Healthy active-rest rhythm recognition (>=3 min recovery breaks preserving
     the >=60% sustainable focus zone).
   - Non-double-counted ``DailyStat`` merging & zero personality labels.
2. Async DB loader ``load_focus_endurance_summary`` over SQLite ``Pomodoro`` and
   ``DailyStat`` with strict user scoping.
3. ``coach_behavior_bridge``:
   - Immediate ``""`` return (0 DB queries) on ``independent_check``,
     ``independent_evidence_check``, and ``pause``.
   - Zero-jargon translation across all 5 graduated support stages + retired
     habits (both ``zh-CN`` and ``en``).
   - Unified folding of 14-day cross-task habit observations, graduated support,
     and focus endurance under the 900-char cap.
   - Empty DB silence & graceful fail-open when tables/loaders fail.
   - Full post-assembly invariant compliance with ``PromptAssembler`` and
     ``verify_assembled_prompt``.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.learning_event import LearningEvent
from app.models.pomodoro import DailyStat, Pomodoro
from app.models.user import User
from app.services.coach_behavior_bridge import (
    FORBIDDEN_BRIDGE_JARGON_RE,
    MAX_BRIDGE_PROMPT_CHARS,
    SUPPRESSED_TEACHING_MOVES,
    build_coach_behavior_and_focus_prompt_block,
    format_behavior_and_focus_prompt,
    is_suppressed_teaching_move,
)
from app.services.focus_endurance_service import (
    FOCUS_PERSONALITY_LABEL_RE,
    analyze_focus_endurance,
    format_focus_endurance_for_coach,
    load_focus_endurance_summary,
)
from app.services.p1_behavior_coach_service import (
    BANNED_PERSONALITY_LABEL_RE,
    DEFAULT_SKILL_KEY,
    SCAFFOLD_LEVELS,
    record_scaffold_event,
)
from app.services.prompt_assembler import (
    PromptAssembler,
    PromptFragment,
    verify_assembled_prompt,
)
from app.utils.utc import to_db_utc

UTC = timezone.utc
NOW = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)

_STRICT_JARGON_TOKENS = (
    "L1",
    "L2",
    "L3",
    "L4",
    "L5",
    "五级支架",
    "支架",
    "explicit_prompt",
    "light_cue",
    "demo",
    "delayed_verify",
    "independent_try",
    "p1_behavior_coach",
    "scaffold",
)

_PERSONALITY_TOKENS = (
    "自律",
    "懒惰",
    "毅力差",
    "马虎",
    "粗心",
    "偷懒",
    "lazy",
    "disciplined",
    "willpower",
)


def _assert_zero_jargon_and_labels(text: str) -> None:
    assert not FORBIDDEN_BRIDGE_JARGON_RE.search(text), f"Jargon leaked in: {text!r}"
    assert not BANNED_PERSONALITY_LABEL_RE.search(text), f"Personality label leaked in: {text!r}"
    assert not FOCUS_PERSONALITY_LABEL_RE.search(text), f"Focus label leaked in: {text!r}"
    lowered = text.lower()
    for token in _STRICT_JARGON_TOKENS:
        if token.startswith("L") and len(token) == 2:
            assert not re.search(rf"(?<![A-Za-z0-9_]){token}(?![A-Za-z0-9_])", text, re.I)
        elif token.isascii():
            assert not re.search(rf"\b{re.escape(token.lower())}\b", lowered), f"Token {token!r} leaked"
        else:
            assert token not in text, f"Token {token!r} leaked"
    for label in _PERSONALITY_TOKENS:
        assert label not in lowered, f"Personality label {label!r} leaked in: {text!r}"


def _make_block(
    start: datetime,
    minutes: float,
    *,
    completed: bool = True,
    record_origin: str = "recorded",
) -> dict[str, Any]:
    return {
        "started_at": start,
        "ended_at": start + timedelta(minutes=minutes),
        "actual_duration": minutes,
        "duration": minutes,
        "completed": completed,
        "record_origin": record_origin,
    }


@pytest_asyncio.fixture
async def db_session(tmp_path):
    db_path = tmp_path / "coach_behavior_focus_bridge.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add_all(
            [
                User(id=1, username="learner_1", email="l1@test.local", hashed_password="x", is_active=True),
                User(id=2, username="learner_2", email="l2@test.local", hashed_password="x", is_active=True),
            ]
        )
        await session.commit()
        yield session
    await engine.dispose()


# ---------------------------------------------------------------------------
# 1. Pure-domain analyze_focus_endurance tests
# ---------------------------------------------------------------------------


def test_focus_endurance_requires_explicit_now_utc():
    with pytest.raises(ValueError, match="now_utc"):
        analyze_focus_endurance([], now_utc="")


def test_focus_endurance_sparse_data_stays_silent_and_filters_non_real():
    empty_res = analyze_focus_endurance([], now_utc=NOW)
    assert empty_res["has_sufficient_evidence"] is False
    assert empty_res["total_completed_count"] == 0
    assert empty_res["prompt_hint"] == ""
    assert format_focus_endurance_for_coach(empty_res, locale="zh-CN") == ""
    assert format_focus_endurance_for_coach(empty_res, locale="en-US") == ""

    records = [
        _make_block(NOW - timedelta(days=1, hours=3), 25.0),
        _make_block(NOW - timedelta(days=2, hours=3), 25.0),
        # Should be excluded: incomplete
        _make_block(NOW - timedelta(days=1, hours=1), 20.0, completed=False),
        _make_block(NOW - timedelta(days=2, hours=1), 15.0, completed=False),
        # Should be excluded: demo / simulation
        _make_block(NOW - timedelta(days=1, hours=2), 30.0, record_origin="demo"),
        _make_block(NOW - timedelta(days=3, hours=2), 30.0, record_origin="simulation"),
        # Should be excluded: older than 28 days
        _make_block(NOW - timedelta(days=31), 30.0),
    ]
    res = analyze_focus_endurance(records, now_utc=NOW)
    assert res["has_sufficient_evidence"] is False
    assert res["total_completed_count"] == 2
    assert res["excluded_incomplete_count"] == 2
    assert res["excluded_non_real_count"] == 2
    assert res["excluded_outside_window_count"] == 1
    assert res["active_rest"]["cadence_status"] == "insufficient_evidence"
    assert res["prompt_hint"] == ""


def test_focus_endurance_observable_growth_progression_15m_to_35m_and_35m_to_210m():
    records: list[dict[str, Any]] = []
    # Baseline window (days -28..-8): 2 active days, 2 sessions/day -> 15m + 20m?
    # Wait: test exact 15m avg session (2x15m=30m on day -20, 2x15m=30m on day -14; plus DailyStat 35m on day -20/-14)
    # Or directly: day -21 has 15m + 20m? Even better: day -21 has 2x15m (30m) and day -14 has 2x15m (30m),
    # OR let's use day -21: 15m + 15m + 5m? No, let's check both session 15m->35m and daily 35m->210m via clean blocks + daily_stat:
    # Baseline: day -21 (15m, 15m), day -14 (15m, 15m) -> avg_session=15.0m; DailyStat records 35m/day on those days -> avg_active_day=35.0m
    for days_ago in (21, 14):
        day_base = NOW - timedelta(days=days_ago, hours=4)
        records.append(_make_block(day_base, 15.0))
        records.append(_make_block(day_base + timedelta(minutes=20), 15.0))

    daily_stats = [
        {"date": (NOW - timedelta(days=21)).date(), "study_time": 35},
        {"date": (NOW - timedelta(days=14)).date(), "study_time": 35},
    ]

    # Recent window (days -7..0): 2 active days, 6 completed 35m blocks/day (=210m/day) with 5m active breaks
    for days_ago in (3, 1):
        cursor = NOW - timedelta(days=days_ago, hours=6)
        for _ in range(6):
            records.append(_make_block(cursor, 35.0))
            cursor = cursor + timedelta(minutes=40)  # 35m focus + 5m active break

    res = analyze_focus_endurance(records, now_utc=NOW, daily_stats=daily_stats)
    assert res["has_sufficient_evidence"] is True
    assert res["baseline_window"]["completed_count"] == 4
    assert res["baseline_window"]["avg_session_minutes"] == 15.0
    assert res["baseline_window"]["avg_active_day_minutes"] == 35.0
    assert res["recent_window"]["completed_count"] == 12
    assert res["recent_window"]["avg_session_minutes"] == 35.0
    assert res["recent_window"]["avg_active_day_minutes"] == 210.0

    prog = res["progression"]
    assert prog["has_baseline_comparison"] is True
    assert prog["avg_session_delta_minutes"] == 20.0
    assert prog["avg_active_day_delta_minutes"] == 175.0
    assert prog["session_duration_grew"] is True
    assert prog["daily_endurance_grew"] is True
    assert prog["sustained_high_endurance"] is True

    ar = res["active_rest"]
    assert ar["cadence_status"] == "healthy_active_rest"
    assert ar["marathon_stretch_detected"] is False
    assert ar["healthy_break_count"] == 10
    assert ar["avg_healthy_break_minutes"] == 5.0
    assert ar["max_continuous_stretch_minutes"] == 35.0

    zh_hint = format_focus_endurance_for_coach(res, "zh-CN")
    en_hint = format_focus_endurance_for_coach(res, "en-US")
    assert "15" in zh_hint and "35" in zh_hint and "210" in zh_hint
    assert "主动小憩" in zh_hint
    assert "15" in en_hint and "35" in en_hint and "210" in en_hint
    assert "active-rest" in en_hint.lower()
    _assert_zero_jargon_and_labels(zh_hint)
    _assert_zero_jargon_and_labels(en_hint)


def test_focus_endurance_detects_marathon_burnout_risk_chained_and_single():
    # Chained back-to-back blocks (<3 min gap): 35m + 1m + 35m + 0.5m + 35m = 105m continuous
    base = NOW - timedelta(days=1, hours=4)
    chained_records = [
        _make_block(base, 35.0),
        _make_block(base + timedelta(minutes=36), 35.0),
        _make_block(base + timedelta(minutes=71, seconds=30), 35.0),
    ]
    res = analyze_focus_endurance(chained_records, now_utc=NOW)
    assert res["has_sufficient_evidence"] is True
    ar = res["active_rest"]
    assert ar["cadence_status"] == "marathon_burnout_risk"
    assert ar["marathon_stretch_detected"] is True
    assert ar["marathon_stretch_count"] == 1
    assert ar["max_continuous_stretch_minutes"] == 105.0
    assert ar["no_break_transition_count"] == 2
    assert ar["needs_active_rest_cue"] is True

    zh_hint = format_focus_endurance_for_coach(res, locale="zh-CN")
    en_hint = format_focus_endurance_for_coach(res, locale="en")
    assert "105" in zh_hint
    assert "80%" in zh_hint and "60%" in zh_hint
    assert "主动小憩" in zh_hint
    assert "105" in en_hint and "80%" in en_hint and "60%" in en_hint
    _assert_zero_jargon_and_labels(zh_hint)
    _assert_zero_jargon_and_labels(en_hint)

    # Single marathon block >= 90 min
    single_marathon = [
        _make_block(NOW - timedelta(days=4, hours=2), 25.0),
        _make_block(NOW - timedelta(days=3, hours=2), 25.0),
        _make_block(NOW - timedelta(days=1, hours=3), 95.0),
    ]
    res_single = analyze_focus_endurance(single_marathon, now_utc=NOW)
    assert res_single["active_rest"]["marathon_stretch_detected"] is True
    assert res_single["active_rest"]["max_continuous_stretch_minutes"] == 95.0
    assert res_single["active_rest"]["cadence_status"] == "marathon_burnout_risk"


def test_focus_endurance_recognizes_healthy_active_rest_rhythm():
    base = NOW - timedelta(days=2, hours=5)
    # 4 blocks of 25m separated by 5m, 4m, 6m breaks (all >= 3 min)
    records = [
        _make_block(base, 25.0),
        _make_block(base + timedelta(minutes=30), 25.0),
        _make_block(base + timedelta(minutes=59), 25.0),
        _make_block(base + timedelta(minutes=90), 25.0),
    ]
    res = analyze_focus_endurance(records, now_utc=NOW)
    assert res["has_sufficient_evidence"] is True
    ar = res["active_rest"]
    assert ar["cadence_status"] == "healthy_active_rest"
    assert ar["marathon_stretch_detected"] is False
    assert ar["healthy_break_count"] == 3
    assert ar["no_break_transition_count"] == 0
    assert ar["avg_healthy_break_minutes"] == 5.0
    assert ar["max_continuous_stretch_minutes"] == 25.0
    assert ar["needs_active_rest_cue"] is False
    assert "主动小憩" in res["prompt_hint"]
    assert "5分钟" in res["prompt_hint"]
    _assert_zero_jargon_and_labels(res["prompt_hint"])


def test_focus_endurance_no_fabricated_growth_on_regression_or_double_count():
    # Shorter recent sessions (40m -> 20m) must NOT claim growth and must stay non-judgmental.
    records = [
        _make_block(NOW - timedelta(days=20, hours=3), 40.0),
        _make_block(NOW - timedelta(days=15, hours=3), 40.0),
        _make_block(NOW - timedelta(days=2, hours=3), 20.0),
        _make_block(NOW - timedelta(days=1, hours=3), 20.0),
    ]
    # DailyStat on day -1 with smaller value than Pomodoro must NOT inflate or double-count.
    daily_stats = [
        {"date": (NOW - timedelta(days=1)).date(), "study_time": 15},
    ]
    res = analyze_focus_endurance(records, now_utc=NOW, daily_stats=daily_stats)
    assert res["has_sufficient_evidence"] is True
    assert res["progression"]["avg_session_delta_minutes"] == -20.0
    assert res["progression"]["session_duration_grew"] is False
    assert res["progression"]["daily_endurance_grew"] is False
    assert res["recent_window"]["avg_active_day_minutes"] == 20.0
    assert res["daily_stat_days_used"] == 0
    assert "提升" not in res["prompt_hint"]
    _assert_zero_jargon_and_labels(res["prompt_hint"])


# ---------------------------------------------------------------------------
# 2. Async DB loader load_focus_endurance_summary tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_load_focus_endurance_summary_reads_db_and_isolates_users(db_session):
    # User 1: 2 baseline sessions (15m) + 4 recent sessions (30m) with 5m active breaks
    for days_ago in (18, 12):
        st = to_db_utc(NOW - timedelta(days=days_ago, hours=2))
        db_session.add(
            Pomodoro(
                user_id=1,
                started_at=st,
                ended_at=st + timedelta(minutes=15),
                duration=15.0,
                actual_duration=15.0,
                completed=True,
                record_origin="recorded",
                time_basis="utc",
            )
        )
    recent_start = to_db_utc(NOW - timedelta(days=1, hours=4))
    for idx in range(4):
        st = recent_start + timedelta(minutes=idx * 35)  # 30m focus + 5m break
        db_session.add(
            Pomodoro(
                user_id=1,
                started_at=st,
                ended_at=st + timedelta(minutes=30),
                duration=30.0,
                actual_duration=30.0,
                completed=True,
                record_origin="recorded",
                time_basis="utc",
            )
        )
    # Demo record for user 1 (must be ignored)
    db_session.add(
        Pomodoro(
            user_id=1,
            started_at=to_db_utc(NOW - timedelta(hours=3)),
            ended_at=to_db_utc(NOW - timedelta(hours=1)),
            duration=120.0,
            actual_duration=120.0,
            completed=True,
            record_origin="demo",
            time_basis="utc",
        )
    )
    # User 2 marathon record (must NOT leak into user 1)
    db_session.add(
        Pomodoro(
            user_id=2,
            started_at=to_db_utc(NOW - timedelta(hours=5)),
            ended_at=to_db_utc(NOW - timedelta(hours=3)),
            duration=120.0,
            actual_duration=120.0,
            completed=True,
            record_origin="recorded",
            time_basis="utc",
        )
    )
    db_session.add(
        DailyStat(
            user_id=1,
            date=to_db_utc(NOW - timedelta(days=15)),
            study_time=30,
            pomodoro_count=2,
        )
    )
    await db_session.commit()

    summary_u1 = await load_focus_endurance_summary(db_session, 1, now_utc=NOW)
    assert summary_u1["has_sufficient_evidence"] is True
    assert summary_u1["total_completed_count"] == 6
    assert summary_u1["excluded_non_real_count"] == 1
    assert summary_u1["progression"]["session_duration_grew"] is True
    assert summary_u1["active_rest"]["cadence_status"] == "healthy_active_rest"
    assert summary_u1["active_rest"]["marathon_stretch_detected"] is False
    assert summary_u1["prompt_hint"] != ""
    _assert_zero_jargon_and_labels(summary_u1["prompt_hint"])

    summary_u2 = await load_focus_endurance_summary(db_session, 2, now_utc=NOW)
    assert summary_u2["has_sufficient_evidence"] is False
    assert summary_u2["prompt_hint"] == ""


# ---------------------------------------------------------------------------
# 3. coach_behavior_bridge tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "move",
    [
        "independent_check",
        "independent_evidence_check",
        "pause",
        " INDEPENDENT_CHECK ",
        "Pause",
    ],
)
async def test_bridge_returns_empty_immediately_on_suppressed_moves(move):
    assert is_suppressed_teaching_move(move) is True
    assert SUPPRESSED_TEACHING_MOVES == frozenset(
        {"independent_check", "independent_evidence_check", "pause"}
    )

    rich_behavior = {
        "skill_key": DEFAULT_SKILL_KEY,
        "proactive_suggestion": {
            "eligible": True,
            "skill_key": DEFAULT_SKILL_KEY,
            "suggestion": {
                "summary": "近 14 天在 2 个任务、2 天内，有 2 次原答记录漏掉了关键条件。",
                "verified_omissions": 2,
                "evidence_count": 3,
            },
        },
        "scaffold_hint": {"level": "light_cue", "routine_reminders_paused": False},
    }
    rich_focus = {
        "has_sufficient_evidence": True,
        "recent_window": {"completed_count": 4, "avg_session_minutes": 35.0, "avg_active_day_minutes": 140.0},
        "baseline_window": {"completed_count": 4, "avg_session_minutes": 15.0, "avg_active_day_minutes": 30.0},
        "progression": {"session_duration_grew": True, "daily_endurance_grew": True},
        "active_rest": {
            "cadence_status": "marathon_burnout_risk",
            "marathon_stretch_detected": True,
            "max_continuous_stretch_minutes": 100.0,
        },
    }

    assert (
        format_behavior_and_focus_prompt(
            behavior_summary=rich_behavior,
            focus_summary=rich_focus,
            teaching_move=move,
        )
        == ""
    )

    class _FailIfTouchedDB:
        async def scalars(self, *args, **kwargs):
            raise AssertionError("DB must not be queried on suppressed teaching_move")

        async def execute(self, *args, **kwargs):
            raise AssertionError("DB must not be queried on suppressed teaching_move")

    async_out = await build_coach_behavior_and_focus_prompt_block(
        _FailIfTouchedDB(),  # type: ignore[arg-type]
        1,
        teaching_move=move,
        now_utc=NOW,
    )
    assert async_out == ""


@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
def test_bridge_translates_all_scaffold_levels_and_retired_habits_without_jargon(locale):
    is_en = locale.startswith("en")
    for level in SCAFFOLD_LEVELS:
        behavior = {
            "skill_key": DEFAULT_SKILL_KEY,
            "proactive_suggestion": {"eligible": False},
            "scaffold_hint": {
                "level": level,
                "routine_reminders_paused": False,
                "assisted_count": 1,
                "trace": [{"stage": level}],
            },
            "retest_status": {"joint_seven_day_novel_transfer": {"joint_pass_count": 0}},
        }
        out = format_behavior_and_focus_prompt(
            behavior_summary=behavior,
            teaching_move="guided_practice",
            locale=locale,
        )
        assert out != "", f"Expected guidance for level={level} locale={locale}"
        assert len(out) <= MAX_BRIDGE_PROMPT_CHARS
        _assert_zero_jargon_and_labels(out)

        if level == "light_cue":
            assert ("2-4 word" in out.lower()) if is_en else ("四字" in out)
        elif level == "independent_try":
            assert ("stay silent" in out.lower() and "delayed" in out.lower()) if is_en else (
                "保持静默" in out and "延时" in out
            )
        elif level == "delayed_verify":
            assert ("stay silent" in out.lower()) if is_en else ("保持静默" in out)

    # Retired after mastered cross-task delayed passes
    retired_behavior = {
        "skill_key": DEFAULT_SKILL_KEY,
        "proactive_suggestion": {"eligible": False},
        "scaffold_hint": {
            "level": "delayed_verify",
            "routine_reminders_paused": True,
            "pause_reason": "mastered_delayed_cross_task",
            "consecutive_delayed_passes": 2,
            "delayed_pass_distinct_tasks": 2,
        },
        "retest_status": {"joint_seven_day_novel_transfer": {"joint_pass_count": 1}},
    }
    retired_out = format_behavior_and_focus_prompt(
        behavior_summary=retired_behavior,
        teaching_move="guided_practice",
        locale=locale,
    )
    assert retired_out != ""
    assert ("stay silent" in retired_out.lower() and "verified delayed" in retired_out.lower()) if is_en else (
        "保持静默" in retired_out and "延时独立通过" in retired_out
    )
    _assert_zero_jargon_and_labels(retired_out)

    # User opted out / refused reminders
    refused_behavior = {
        "skill_key": DEFAULT_SKILL_KEY,
        "proactive_suggestion": {"eligible": False},
        "scaffold_hint": {
            "level": "explicit_prompt",
            "routine_reminders_paused": True,
            "pause_reason": "user_refused",
        },
    }
    refused_out = format_behavior_and_focus_prompt(
        behavior_summary=refused_behavior,
        teaching_move="guided_practice",
        locale=locale,
    )
    assert refused_out != ""
    assert ("stay silent" in refused_out.lower()) if is_en else ("保持静默" in refused_out)
    _assert_zero_jargon_and_labels(refused_out)


def test_bridge_folds_behavior_and_focus_and_enforces_char_cap():
    behavior = {
        "skill_key": DEFAULT_SKILL_KEY,
        "proactive_suggestion": {
            "eligible": True,
            "skill_key": DEFAULT_SKILL_KEY,
            "suggestion": {
                "summary": "近 14 天在 2 个任务、2 天内，有 2 次原答记录漏掉了关键条件（共核对 3 处独立记录）。",
                "proposed_explanation": "遇到复合前提时容易跳过边界条件直接套公式",
                "verified_omissions": 2,
                "evidence_count": 3,
            },
            "active_constraints": {"user_correction": "只在立体几何边界题里需要多看一眼"},
        },
        "scaffold_hint": {
            "level": "light_cue",
            "routine_reminders_paused": False,
            "assisted_count": 2,
        },
    }
    # Build real focus summary with growth + marathon stretch
    records = [
        _make_block(NOW - timedelta(days=20, hours=3), 15.0),
        _make_block(NOW - timedelta(days=15, hours=3), 15.0),
        _make_block(NOW - timedelta(days=1, hours=4), 35.0),
        _make_block(NOW - timedelta(days=1, hours=4) + timedelta(minutes=36), 35.0),
        _make_block(NOW - timedelta(days=1, hours=4) + timedelta(minutes=72), 35.0),
    ]
    focus = analyze_focus_endurance(records, now_utc=NOW)

    combined = format_behavior_and_focus_prompt(
        behavior_summary=behavior,
        focus_summary=focus,
        teaching_move="guided_practice",
        locale="zh-CN",
    )
    assert combined != ""
    assert len(combined) <= MAX_BRIDGE_PROMPT_CHARS
    assert "近14天跨任务实测观察" in combined
    assert "立体几何边界题" in combined
    assert "四字短语" in combined
    assert "105" in combined
    assert "主动小憩" in combined
    _assert_zero_jargon_and_labels(combined)

    # Tight char cap enforcement
    capped = format_behavior_and_focus_prompt(
        behavior_summary=behavior,
        focus_summary=focus,
        teaching_move="guided_practice",
        locale="zh-CN",
        max_chars=240,
    )
    assert 0 < len(capped) <= 240
    _assert_zero_jargon_and_labels(capped)


@pytest.mark.asyncio
async def test_bridge_empty_db_stays_completely_silent(db_session):
    out = await build_coach_behavior_and_focus_prompt_block(
        db_session,
        1,
        teaching_move="guided_practice",
        now_utc=NOW,
    )
    assert out == ""


@pytest.mark.asyncio
async def test_bridge_end_to_end_db_integration_and_independent_suppression(db_session):
    # 1. Seed 14-day cross-task omission evidence (2 tasks, 2 UTC days, 3 opportunities, 2 omissions)
    db_session.add_all(
        [
            LearningEvent(
                user_id=1,
                event_type="p1.behavior.observation",
                timestamp=to_db_utc(NOW - timedelta(days=4)),
                event_data={
                    "attempt_id": "att-1",
                    "task_id": 101,
                    "original_user_answer": "直接套用极限公式得出 1",
                    "missed_key_condition": True,
                    "hint_exposure": "none",
                },
            ),
            LearningEvent(
                user_id=1,
                event_type="p1.behavior.observation",
                timestamp=to_db_utc(NOW - timedelta(days=2)),
                event_data={
                    "attempt_id": "att-2",
                    "task_id": 102,
                    "original_user_answer": "忽略分母非零前提直接约分",
                    "missed_key_condition": True,
                    "hint_exposure": "none",
                },
            ),
            LearningEvent(
                user_id=1,
                event_type="p1.behavior.observation",
                timestamp=to_db_utc(NOW - timedelta(days=1)),
                event_data={
                    "attempt_id": "att-3",
                    "task_id": 102,
                    "original_user_answer": "先写了定义域 x != 0 再求解",
                    "passed": True,
                    "hint_exposure": "none",
                },
            ),
        ]
    )
    # 2. Advance scaffold from demo -> explicit_prompt -> light_cue
    await record_scaffold_event(
        db_session, 1, delivered=True, passed=True, now_utc=NOW - timedelta(days=3)
    )
    await record_scaffold_event(
        db_session, 1, delivered=True, passed=True, now_utc=NOW - timedelta(days=2)
    )
    # 3. Seed focus endurance progression (baseline 15m -> recent 35m with 5m active breaks)
    for days_ago in (20, 14):
        st = to_db_utc(NOW - timedelta(days=days_ago, hours=2))
        db_session.add(
            Pomodoro(
                user_id=1,
                started_at=st,
                ended_at=st + timedelta(minutes=15),
                duration=15.0,
                actual_duration=15.0,
                completed=True,
                record_origin="recorded",
                time_basis="utc",
            )
        )
    recent_base = to_db_utc(NOW - timedelta(days=1, hours=5))
    for i in range(4):
        st = recent_base + timedelta(minutes=i * 40)
        db_session.add(
            Pomodoro(
                user_id=1,
                started_at=st,
                ended_at=st + timedelta(minutes=35),
                duration=35.0,
                actual_duration=35.0,
                completed=True,
                record_origin="recorded",
                time_basis="utc",
            )
        )
    await db_session.commit()

    # Normal / guided coaching turn gets the unified block
    prompt_block = await build_coach_behavior_and_focus_prompt_block(
        db_session,
        1,
        teaching_move="guided_practice",
        locale="zh-CN",
        now_utc=NOW,
    )
    assert prompt_block != ""
    assert len(prompt_block) <= MAX_BRIDGE_PROMPT_CHARS
    assert "近14天跨任务实测观察" in prompt_block
    assert "四字短语" in prompt_block
    assert "15分钟升至35分钟" in prompt_block
    assert "主动小憩" in prompt_block
    _assert_zero_jargon_and_labels(prompt_block)

    # Independent check and pause turns MUST stay completely empty on the exact same DB
    for blocked in ("independent_check", "independent_evidence_check", "pause"):
        assert (
            await build_coach_behavior_and_focus_prompt_block(
                db_session,
                1,
                teaching_move=blocked,
                locale="zh-CN",
                now_utc=NOW,
            )
            == ""
        )

    # Verify post-assembly invariants with PromptAssembler
    assembler = PromptAssembler()
    for move, allow_q in (("short_example", 1), ("answer_directly", 0)):
        assembled = assembler.assemble(
            teaching_move=move,
            allow_questions=allow_q,
            token_budget=4096,
            fragments=[
                PromptFragment(
                    name="coach_behavior_and_focus",
                    tier=2,
                    source="coach:behavior_focus_bridge",
                    content=prompt_block,
                    truncatable=True,
                    required=False,
                    min_tokens=20,
                )
            ],
        )
        check = verify_assembled_prompt(
            assembled,
            teaching_move=move,
            allow_questions=allow_q,
        )
        assert check.ok is True, f"PromptAssembler violations for {move}: {check.violations}"


@pytest.mark.asyncio
async def test_bridge_fail_open_on_missing_tables_or_partial_loader_failure(tmp_path):
    # Case A: Brand-new SQLite DB with ZERO tables at all -> must fail open to ""
    empty_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'no_tables.sqlite'}")
    empty_factory = async_sessionmaker(empty_engine, expire_on_commit=False)
    async with empty_factory() as broken_db:
        out = await build_coach_behavior_and_focus_prompt_block(
            broken_db, 1, teaching_move="guided_practice", now_utc=NOW
        )
        assert out == ""
    await empty_engine.dispose()

    # Case B: Only users + pomodoros tables exist (missing learning_events / question_sources)
    # -> behavior loader fails open while focus loader still returns endurance cue!
    partial_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'partial.sqlite'}")
    async with partial_engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(
                sync_conn,
                tables=[User.__table__, Pomodoro.__table__],
            )
        )
    partial_factory = async_sessionmaker(partial_engine, expire_on_commit=False)
    async with partial_factory() as partial_db:
        partial_db.add(
            User(id=1, username="u1", email="u1@test.local", hashed_password="x", is_active=True)
        )
        base = to_db_utc(NOW - timedelta(days=1, hours=4))
        for i in range(3):
            st = base + timedelta(minutes=i * 36)  # 35m focus + 1m gap -> 105m marathon
            partial_db.add(
                Pomodoro(
                    user_id=1,
                    started_at=st,
                    ended_at=st + timedelta(minutes=35),
                    duration=35.0,
                    actual_duration=35.0,
                    completed=True,
                    record_origin="recorded",
                    time_basis="utc",
                )
            )
        await partial_db.commit()

        out_partial = await build_coach_behavior_and_focus_prompt_block(
            partial_db, 1, teaching_move="guided_practice", now_utc=NOW
        )
        assert out_partial != ""
        assert "105" in out_partial
        assert "主动小憩" in out_partial
        _assert_zero_jargon_and_labels(out_partial)
    await partial_engine.dispose()

    # Case C: Focus loader fails (missing pomodoros table) while behavior loader works
    from app.models.outcome import OutcomeRetest
    from app.models.progress import OutputEvaluation
    from app.models.question import WrongQuestion
    from app.models.question_distillation import QuestionSource

    beh_only_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'behavior_only.sqlite'}")
    async with beh_only_engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(
                sync_conn,
                tables=[
                    User.__table__,
                    LearningEvent.__table__,
                    QuestionSource.__table__,
                    WrongQuestion.__table__,
                    OutcomeRetest.__table__,
                    OutputEvaluation.__table__,
                ],
            )
        )
    beh_only_factory = async_sessionmaker(beh_only_engine, expire_on_commit=False)
    async with beh_only_factory() as beh_db:
        beh_db.add(
            User(id=1, username="u1", email="u1@test.local", hashed_password="x", is_active=True)
        )
        await record_scaffold_event(
            beh_db, 1, delivered=True, passed=True, now_utc=NOW - timedelta(days=2)
        )
        await record_scaffold_event(
            beh_db, 1, delivered=True, passed=True, now_utc=NOW - timedelta(days=1)
        )
        await beh_db.commit()

        out_beh = await build_coach_behavior_and_focus_prompt_block(
            beh_db, 1, teaching_move="guided_practice", now_utc=NOW
        )
        assert out_beh != ""
        assert "四字短语" in out_beh
        _assert_zero_jargon_and_labels(out_beh)
    await beh_only_engine.dispose()
