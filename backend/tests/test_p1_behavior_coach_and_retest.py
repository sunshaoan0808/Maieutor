"""Comprehensive tests for P1-02, P1-03, P1-04 (Acceptance B02, B03, B04).

Covers:
- B02: Exclusion-first pipeline, canonical root deduplication (single note spawning
  wrong question + summary + option log), anti-inflation clamping (model claims 9 vs
  1 root), 14-day cross-task threshold, AI-summary non-grounding, open unnamed
  behavior explanation + personality-label ban, and immediate DB feedback effects
  (dismiss / counter_evidence / exclude_evidence / narrow_scope / correct).
- B03: Five-level fading scaffold deterministic replay (demo -> explicit_prompt ->
  light_cue -> independent_try -> delayed_verify), fast-start `initial_level`,
  first-3-level non-independence, 2-consecutive-failure regression + clamp at demo,
  2-consecutive cross-task delayed pass reminder pause, cross-discipline isolation,
  undelivered no-credit, read-only -> unknown, help priority, refusal pause, and
  zero-jargon UI projection.
- B04: Exact UTC 48h interval retest (calendar trap 20日 23:55 -> 22日 00:05 = 24h10m,
  47:59:59 vs 48:00:00, cross-timezone +08:00 / -05:00 / UTC, last-minute help reset,
  missing anchor -> unknown), joint 7-day different-item x strict-novel-scenario
  transfer on the SAME attempt, and live `QuestionSource.dispute_state == "disputed"`
  refresh in `build_p1_behavior_summary` without deleting raw history.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.question import Question, WrongQuestion
from app.models.question_distillation import QuestionSource
from app.models.user import User
from app.services.p1_behavior_coach_service import (
    DEFAULT_SKILL_KEY,
    SCAFFOLD_LEVELS,
    build_p1_behavior_summary,
    contains_banned_personality_label,
    evaluate_behavior_candidates,
    evaluate_exact_utc_retest,
    evaluate_joint_seven_day_novel_transfer,
    load_and_evaluate_behavior_summary,
    record_behavior_feedback,
    record_scaffold_event,
    resolve_scaffold_state,
)

UTC = timezone.utc
TZ_SHANGHAI = timezone(timedelta(hours=8))
TZ_NEW_YORK = timezone(timedelta(hours=-5))
NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)
_JARGON_RE = re.compile(r"(?:L[1-5]|五级支架|支架等级|scaffold)", re.I)


@pytest_asyncio.fixture
async def db_session(tmp_path):
    db_path = tmp_path / "p1_behavior_coach.sqlite"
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


# ===========================================================================
# B02: P1-02 Behavior Attribution, Exclusion-First, Deduplication & Feedback
# ===========================================================================


def test_b02_exclusion_first_logs_and_excludes_all_confounders():
    events = [
        {
            "event_id": "e1",
            "attempt_id": "a1",
            "occurred_at": NOW - timedelta(days=3),
            "task_id": 1,
            "user_answer": "猜选B",
            "omission": True,
            "missing_stem": True,
        },
        {
            "event_id": "e2",
            "attempt_id": "a2",
            "occurred_at": NOW - timedelta(days=3),
            "task_id": 2,
            "user_answer": "图看不清随便答",
            "omission": True,
            "needs_visual": True,
            "has_visual": False,
        },
        {
            "event_id": "e3",
            "attempt_id": "a3",
            "occurred_at": NOW - timedelta(days=2),
            "task_id": 3,
            "user_answer": "点错选项",
            "omission": True,
            "accidental_misclick": True,
        },
        {
            "event_id": "e4",
            "attempt_id": "a4",
            "occurred_at": NOW - timedelta(days=2),
            "task_id": 4,
            "user_answer": "用了等价对称法证明",
            "omission": True,
            "valid_alternative_solution": True,
        },
        {
            "event_id": "e5",
            "attempt_id": "a5",
            "source_id": 777,
            "occurred_at": NOW - timedelta(days=1),
            "task_id": 5,
            "user_answer": "答案本身有错",
            "omission": True,
        },
        {
            "event_id": "e6",
            "attempt_id": "a6",
            "occurred_at": NOW - timedelta(days=1),
            "task_id": 6,
            "user_answer": "原题争议中",
            "omission": True,
            "dispute_state": "disputed",
        },
        {
            "event_id": "e7",
            "attempt_id": "a7",
            "occurred_at": NOW - timedelta(days=1),
            "task_id": 7,
            "user_answer": "刚读完这一节",
            "omission": True,
            "reading_stage_only": True,
        },
        {
            "event_id": "e8",
            "event_type": "material.viewed",
            "occurred_at": NOW - timedelta(days=1),
            "task_id": 8,
            "omission": True,
        },
        {
            "event_id": "e9",
            "attempt_id": "a9",
            "occurred_at": NOW - timedelta(days=15),
            "task_id": 9,
            "user_answer": "15天前的记录",
            "omission": True,
        },
        {
            "event_id": "e10",
            "kind": "summary",
            "derived_without_root": True,
            "occurred_at": NOW - timedelta(days=1),
            "task_id": 10,
            "omission": True,
        },
    ]

    result = evaluate_behavior_candidates(
        events,
        disputed_source_ids=[777],
        now_utc=NOW,
    )

    assert result["eligible"] is False
    assert result["user_initiated_practice_blocked"] is False
    assert result["assessable_opportunities"] == 0
    assert result["verified_omissions"] == 0
    assert result["verified_root_count"] == 0
    counts = result["exclusion_counts"]
    assert counts["missing_stem_or_visual"] == 2
    assert counts["accidental_misclick"] == 1
    assert counts["valid_alternative_solution"] == 1
    assert counts["question_disputed"] == 2
    assert counts["reading_stage_only"] == 2
    assert counts["outside_14d_window"] == 1
    assert counts["derived_without_root"] == 1
    assert len(result["excluded_events"]) == 10


def test_b02_single_note_derived_chain_collapses_to_one_root_and_clamps_model_claim():
    # Single note spawns a note record, wrong question, AI summary, and option log
    # across different days and tasks -> MUST still count as 1 canonical root!
    events = [
        {
            "event_id": "ev-note",
            "note_id": 101,
            "kind": "note",
            "occurred_at": NOW - timedelta(days=5),
            "task_id": 1,
            "user_answer": "没先检查是否放回就直接按独立算",
            "omission": True,
        },
        {
            "event_id": "ev-wq",
            "note_id": 101,
            "wrong_question_id": 501,
            "kind": "wrong_question_derived",
            "occurred_at": NOW - timedelta(days=4),
            "task_id": 2,
            "user_answer": "没先检查是否放回就直接按独立算",
            "omission": True,
        },
        {
            "event_id": "ev-summary",
            "note_id": 101,
            "kind": "summary",
            "occurred_at": NOW - timedelta(days=3),
            "task_id": 3,
            "ai_summary": "学生再次遗漏关键条件",
            "omission": True,
        },
        {
            "event_id": "ev-opt",
            "note_id": 101,
            "kind": "option_log",
            "occurred_at": NOW - timedelta(days=2),
            "task_id": 4,
            "omission": True,
        },
    ]

    result = evaluate_behavior_candidates(
        events,
        now_utc=NOW,
        model_claimed_count=9,
    )

    assert result["verified_root_count"] == 1
    assert result["assessable_opportunities"] == 1
    assert result["verified_omissions"] == 1
    assert result["distinct_utc_days"] == 1
    assert result["distinct_tasks"] == 1
    assert result["displayed_count"] == 1
    assert result["displayed_count"] != 9
    assert result["count_clamped"] is True
    assert result["eligible"] is False
    assert result["suggestion"] is None
    assert result["canonical_evidence"][0]["root_id"] == "note:101"
    assert result["canonical_evidence"][0]["derived_event_count"] == 4


def test_b02_two_cross_day_omissions_plus_one_correct_produces_grounded_suggestion():
    events = [
        {
            "event_id": "ev-1",
            "attempt_id": "att-1",
            "occurred_at": NOW - timedelta(days=4),
            "task_id": 11,
            "chapter_id": 101,
            "user_answer": "因为不放回，所以第二次抽红球概率变成 (r-1)/(r+b-1)",
            "omission": True,
        },
        # Derived copy of att-1 must deduplicate and never inflate counts
        {
            "event_id": "ev-1-wq",
            "attempt_id": "att-1",
            "wrong_question_id": 9001,
            "kind": "wrong_question_derived",
            "occurred_at": NOW - timedelta(days=3),
            "task_id": 99,
            "chapter_id": 101,
            "omission": True,
        },
        {
            "event_id": "ev-2",
            "attempt_id": "att-2",
            "occurred_at": NOW - timedelta(days=2),
            "task_id": 12,
            "chapter_id": 102,
            "user_answer": "直接套了大数定律，没检查方差是否有限",
            "omission": True,
        },
        {
            "event_id": "ev-3",
            "attempt_id": "att-3",
            "occurred_at": NOW - timedelta(days=1),
            "task_id": 12,
            "chapter_id": 102,
            "user_answer": "先确认了题干未公布首次颜色，按对称性得 r/(r+b)",
            "omission": False,
            "passed": True,
            "hint_exposure": "none",
        },
    ]

    result = evaluate_behavior_candidates(
        events,
        now_utc=NOW,
        model_claimed_count=9,
        proposed_explanation="在看到不放回或收敛字眼时，容易在未核对附加前提条件前直接套用常见结论",
        next_observable_counterexample="下次遇到不放回抽样且未公布前次结果时，先核对观察者已知信息再列式",
    )

    assert result["eligible"] is True
    assert result["paused"] is False
    assert result["distinct_utc_days"] == 3
    assert result["distinct_tasks"] == 2
    assert result["assessable_opportunities"] == 3
    assert result["verified_omissions"] == 2
    assert result["verified_root_count"] == 3
    # Anti-inflation clamping also caps suggestion evidence_count from 9 -> 3
    assert result["displayed_count"] == 3
    assert result["count_clamped"] is True
    assert result["suggestion"] is not None
    assert result["suggestion"]["evidence_count"] == 3
    quotes = [item["user_answer"] for item in result["suggestion"]["evidence_items"]]
    assert "因为不放回，所以第二次抽红球概率变成 (r-1)/(r+b-1)" in quotes
    assert "直接套了大数定律，没检查方差是否有限" in quotes
    assert result["proposed_explanation"] is not None
    assert result["next_observable_counterexample"] is not None


def test_b02_ai_summaries_never_count_as_verified_omissions_and_thresholds_hold():
    ai_only = [
        {
            "event_id": f"sum-{i}",
            "root_id": f"sum-root-{i}",
            "kind": "summary",
            "is_ai_summary": True,
            "occurred_at": NOW - timedelta(days=i + 1),
            "task_id": i + 1,
            "ai_summary": "学生经常漏条件",
            "omission": True,
        }
        for i in range(4)
    ]
    res_ai = evaluate_behavior_candidates(ai_only, now_utc=NOW)
    assert res_ai["eligible"] is False
    assert res_ai["verified_omissions"] == 0
    assert res_ai["assessable_opportunities"] == 0
    assert res_ai["exclusion_counts"]["ai_summary_not_original_answer"] == 4

    # Same UTC day fails distinct_utc_days >= 2
    same_day = [
        {
            "attempt_id": f"sd-{i}",
            "occurred_at": NOW - timedelta(hours=i + 1),
            "task_id": i + 1,
            "user_answer": f"原答 {i}",
            "omission": i < 2,
            "passed": i == 2,
        }
        for i in range(3)
    ]
    res_same_day = evaluate_behavior_candidates(same_day, now_utc=NOW)
    assert res_same_day["distinct_utc_days"] == 1
    assert res_same_day["eligible"] is False

    # Same task fails distinct_tasks >= 2
    same_task = [
        {
            "attempt_id": f"st-{i}",
            "occurred_at": NOW - timedelta(days=i + 1),
            "task_id": 50,
            "user_answer": f"原答 {i}",
            "omission": i < 2,
            "passed": i == 2,
        }
        for i in range(3)
    ]
    res_same_task = evaluate_behavior_candidates(same_task, now_utc=NOW)
    assert res_same_task["distinct_tasks"] == 1
    assert res_same_task["eligible"] is False


def test_b02_personality_labels_strictly_banned_and_sanitized():
    for banned in ("马虎", "粗心", "记性差", "懒惰", "坏习惯"):
        assert contains_banned_personality_label(f"你总是{banned}") is True
        res = evaluate_behavior_candidates(
            [],
            now_utc=NOW,
            proposed_explanation=f"用户很{banned}",
        )
        assert res["proposed_explanation"] is None
        assert any(banned in lbl for lbl in res["rejected_personality_labels"])

    mixed = evaluate_behavior_candidates(
        [],
        now_utc=NOW,
        proposed_explanation="因为马虎粗心，总是在题干边界条件未核对时直接套公式",
    )
    assert mixed["proposed_explanation"] is not None
    assert not contains_banned_personality_label(mixed["proposed_explanation"])
    assert "边界条件" in mixed["proposed_explanation"]


def test_b02_dismiss_and_counter_evidence_pause_immediately():
    base_events = [
        {
            "attempt_id": "p-1",
            "occurred_at": NOW - timedelta(days=5),
            "task_id": 1,
            "user_answer": "原答1漏条件",
            "omission": True,
        },
        {
            "attempt_id": "p-2",
            "occurred_at": NOW - timedelta(days=4),
            "task_id": 2,
            "user_answer": "原答2漏条件",
            "omission": True,
        },
        {
            "attempt_id": "p-3",
            "occurred_at": NOW - timedelta(days=3),
            "task_id": 2,
            "user_answer": "原答3做对了",
            "omission": False,
            "passed": True,
            "hint_exposure": "none",
        },
    ]

    assert evaluate_behavior_candidates(base_events, now_utc=NOW)["eligible"] is True

    dismissed = evaluate_behavior_candidates(
        base_events,
        user_feedback_events=[
            {"action": "dismiss", "skill_key": DEFAULT_SKILL_KEY, "occurred_at": NOW - timedelta(days=2)}
        ],
        now_utc=NOW,
    )
    assert dismissed["eligible"] is False
    assert dismissed["paused"] is True
    assert dismissed["pause_reason"] == "user_dismissed"

    countered = evaluate_behavior_candidates(
        base_events,
        user_feedback_events=[
            {"action": "counter_evidence", "skill_key": DEFAULT_SKILL_KEY, "occurred_at": NOW - timedelta(days=2)}
        ],
        now_utc=NOW,
    )
    assert countered["eligible"] is False
    assert countered["paused"] is True
    assert countered["pause_reason"] == "counter_evidence"

    # Two consecutive unassisted clean passes after the latest omission also count as counter-evidence
    with_two_passes = [
        *base_events,
        {
            "attempt_id": "p-4",
            "occurred_at": NOW - timedelta(days=2),
            "task_id": 3,
            "user_answer": "原答4再次独立核对条件并通过",
            "omission": False,
            "passed": True,
            "hint_exposure": "none",
        },
    ]
    res_counter_passes = evaluate_behavior_candidates(with_two_passes, now_utc=NOW)
    assert res_counter_passes["eligible"] is False
    assert res_counter_passes["paused"] is True
    assert res_counter_passes["pause_reason"] == "counter_evidence"


@pytest.mark.asyncio
async def test_b02_db_record_behavior_feedback_reflects_immediately(db_session):
    # Seed 3 qualifying LearningEvent observations for user 1 across chapters 10 and 20
    rows = [
        LearningEvent(
            user_id=1,
            event_type="practice.answered",
            event_category="practice",
            source="test",
            task_id=1,
            chapter_id=10,
            timestamp=(NOW - timedelta(days=5)).replace(tzinfo=None),
            event_data={
                "skill_key": DEFAULT_SKILL_KEY,
                "evidence_root_id": "root-ch10-1",
                "user_answer": "第10章漏条件答法1",
                "omission": True,
            },
        ),
        LearningEvent(
            user_id=1,
            event_type="practice.answered",
            event_category="practice",
            source="test",
            task_id=2,
            chapter_id=20,
            timestamp=(NOW - timedelta(days=3)).replace(tzinfo=None),
            event_data={
                "skill_key": DEFAULT_SKILL_KEY,
                "evidence_root_id": "root-ch20-1",
                "user_answer": "第20章漏条件答法2",
                "omission": True,
            },
        ),
        LearningEvent(
            user_id=1,
            event_type="practice.answered",
            event_category="practice",
            source="test",
            task_id=2,
            chapter_id=10,
            timestamp=(NOW - timedelta(days=2)).replace(tzinfo=None),
            event_data={
                "skill_key": DEFAULT_SKILL_KEY,
                "evidence_root_id": "root-ch10-2",
                "user_answer": "第10章正确答法",
                "omission": False,
                "passed": True,
                "hint_exposure": "none",
            },
        ),
    ]
    db_session.add_all(rows)
    await db_session.flush()

    initial = await load_and_evaluate_behavior_summary(db_session, 1, now_utc=NOW)
    assert initial["eligible"] is True
    assert initial["verified_root_count"] == 3

    # 1) Narrow scope to chapter 10 -> chapter 20 event immediately excluded!
    await record_behavior_feedback(
        db_session,
        1,
        action="narrow_scope",
        skill_key=DEFAULT_SKILL_KEY,
        allowed_chapter_ids=[10],
        note="只关注第10章",
        now_utc=NOW - timedelta(hours=3),
    )
    narrowed = await load_and_evaluate_behavior_summary(db_session, 1, now_utc=NOW)
    assert narrowed["verified_root_count"] == 2
    assert narrowed["exclusion_counts"]["out_of_scope_chapter"] == 1
    assert narrowed["eligible"] is False
    assert narrowed["active_constraints"]["allowed_chapter_ids"] == ["10"]

    # 2) Widen scope back to [10, 20], then exclude root-ch10-1 -> immediate drop to 2 roots!
    await record_behavior_feedback(
        db_session,
        1,
        action="narrow_scope",
        skill_key=DEFAULT_SKILL_KEY,
        allowed_chapter_ids=[10, 20],
        now_utc=NOW - timedelta(hours=2),
    )
    assert (await load_and_evaluate_behavior_summary(db_session, 1, now_utc=NOW))["eligible"] is True

    await record_behavior_feedback(
        db_session,
        1,
        action="exclude_evidence",
        skill_key=DEFAULT_SKILL_KEY,
        evidence_root_id="root-ch10-1",
        now_utc=NOW - timedelta(hours=1),
    )
    excluded_eval = await load_and_evaluate_behavior_summary(db_session, 1, now_utc=NOW)
    assert excluded_eval["verified_root_count"] == 2
    assert excluded_eval["exclusion_counts"]["user_excluded_evidence"] == 1
    assert excluded_eval["eligible"] is False

    # 3) User correction note appears immediately in next-turn constraints
    await record_behavior_feedback(
        db_session,
        1,
        action="correct",
        skill_key=DEFAULT_SKILL_KEY,
        note="那次只是草稿抄错了，不是忽略条件",
        now_utc=NOW - timedelta(minutes=30),
    )
    corrected = await load_and_evaluate_behavior_summary(db_session, 1, now_utc=NOW)
    assert corrected["active_constraints"]["user_correction"]["note"] == "那次只是草稿抄错了，不是忽略条件"

    # 4) User dismissal persists and pauses immediately
    fb = await record_behavior_feedback(
        db_session,
        1,
        action="dismiss",
        skill_key=DEFAULT_SKILL_KEY,
        now_utc=NOW - timedelta(minutes=5),
    )
    assert fb["event_type"] == "p1.behavior.feedback"
    dismissed = await load_and_evaluate_behavior_summary(db_session, 1, now_utc=NOW)
    assert dismissed["eligible"] is False
    assert dismissed["paused"] is True
    assert dismissed["pause_reason"] == "user_dismissed"

    # Owner isolation: user 2 sees zero events from user 1
    user2_eval = await load_and_evaluate_behavior_summary(db_session, 2, now_utc=NOW)
    assert user2_eval["verified_root_count"] == 0
    assert user2_eval["eligible"] is False


# ===========================================================================
# B03: P1-03 Five-Level Fading Scaffold State Machine
# ===========================================================================


def test_b03_full_five_level_progression_and_zero_jargon_ui_projection():
    assert SCAFFOLD_LEVELS == ("demo", "explicit_prompt", "light_cue", "independent_try", "delayed_verify")

    # Stage 0: demo
    s0 = resolve_scaffold_state([], discipline_scope="math")
    assert s0["level"] == "demo"
    assert s0["ui_hint_mode"] == "line"
    assert s0["hint_text"] != ""
    assert not _JARGON_RE.search(s0["hint_text"])

    # Stage 1: demo -> explicit_prompt (NO independent_passed!)
    attempts = [
        {"attempt_id": "s1", "discipline_scope": "math", "passed": True, "occurred_at": NOW - timedelta(hours=10)},
    ]
    s1 = resolve_scaffold_state(attempts, discipline_scope="math")
    assert s1["level"] == "explicit_prompt"
    assert s1["ui_hint_mode"] == "line"
    assert s1["independent_pass_count"] == 0
    assert s1["trace"][-1]["independent_passed"] is False
    assert not _JARGON_RE.search(s1["hint_text"])

    # Stage 2: explicit_prompt -> light_cue (chip, 3-5 chars, NO independent_passed!)
    attempts.append(
        {"attempt_id": "s2", "discipline_scope": "math", "passed": True, "occurred_at": NOW - timedelta(hours=9)}
    )
    s2 = resolve_scaffold_state(attempts, discipline_scope="math")
    assert s2["level"] == "light_cue"
    assert s2["ui_hint_mode"] == "chip"
    assert s2["hint_text"] == "先核对条件"
    assert 3 <= len(s2["hint_text"]) <= 5
    assert s2["independent_pass_count"] == 0
    assert s2["trace"][-1]["independent_passed"] is False

    # Stage 3: light_cue -> independent_try (on_demand_only, empty hint_text, NO independent_passed yet!)
    attempts.append(
        {"attempt_id": "s3", "discipline_scope": "math", "passed": True, "occurred_at": NOW - timedelta(hours=8)}
    )
    s3 = resolve_scaffold_state(attempts, discipline_scope="math")
    assert s3["level"] == "independent_try"
    assert s3["ui_hint_mode"] == "on_demand_only"
    assert s3["hint_text"] == ""
    assert len(s3["on_demand_hints"]) >= 1
    assert s3["help_button_label"] == "需要提示"
    assert all(not _JARGON_RE.search(h) for h in s3["on_demand_hints"])
    assert s3["independent_pass_count"] == 0
    assert s3["trace"][-1]["independent_passed"] is False

    # Stage 4: independent_try -> delayed_verify (FIRST independent_passed!)
    attempts.append(
        {"attempt_id": "s4", "discipline_scope": "math", "passed": True, "occurred_at": NOW - timedelta(hours=7)}
    )
    s4 = resolve_scaffold_state(attempts, discipline_scope="math")
    assert s4["level"] == "delayed_verify"
    assert s4["ui_hint_mode"] == "on_demand_only"
    assert s4["hint_text"] == ""
    assert s4["independent_pass_count"] == 1
    assert s4["trace"][-1]["independent_passed"] is True
    assert s4["routine_reminders_paused"] is False

    # Stage 4b: 2 delayed passes on the SAME task (task_id=10) do NOT pause routine reminders
    attempts.extend(
        [
            {
                "attempt_id": "s5",
                "discipline_scope": "math",
                "passed": True,
                "task_id": 10,
                "occurred_at": NOW - timedelta(hours=4),
            },
            {
                "attempt_id": "s6",
                "discipline_scope": "math",
                "passed": True,
                "task_id": 10,
                "occurred_at": NOW - timedelta(hours=3),
            },
        ]
    )
    s4_same_task = resolve_scaffold_state(attempts, discipline_scope="math")
    assert s4_same_task["routine_reminders_paused"] is False
    assert s4_same_task["delayed_pass_distinct_tasks"] == 1

    # Stage 4c: delayed pass on a 2nd distinct task (task_id=20) pauses routine reminders!
    attempts.append(
        {
            "attempt_id": "s7",
            "discipline_scope": "math",
            "passed": True,
            "task_id": 20,
            "occurred_at": NOW - timedelta(hours=1),
        }
    )
    s4_cross_task = resolve_scaffold_state(attempts, discipline_scope="math")
    assert s4_cross_task["level"] == "delayed_verify"
    assert s4_cross_task["routine_reminders_paused"] is True
    assert s4_cross_task["pause_reason"] == "mastered_delayed_cross_task"
    assert s4_cross_task["delayed_pass_distinct_tasks"] == 2
    assert s4_cross_task["independent_pass_count"] == 4


def test_b03_skilled_learner_fast_start_without_forced_linear_progression():
    s_light = resolve_scaffold_state([], discipline_scope="cs408", initial_level="light_cue")
    assert s_light["level"] == "light_cue"
    assert s_light["ui_hint_mode"] == "chip"
    assert s_light["hint_text"] == "先核对条件"

    s_indep = resolve_scaffold_state(
        [{"attempt_id": "fast-1", "discipline_scope": "cs408", "passed": True, "occurred_at": NOW}],
        discipline_scope="cs408",
        initial_level="independent_try",
    )
    assert s_indep["level"] == "delayed_verify"
    assert s_indep["independent_pass_count"] == 1


def test_b03_two_consecutive_comparable_failures_regress_and_clamp_at_demo():
    # Start at independent_try: 1 failure stays, 2nd failure regresses -> light_cue
    one_fail = resolve_scaffold_state(
        [{"attempt_id": "f1", "passed": False, "occurred_at": NOW - timedelta(hours=2)}],
        initial_level="independent_try",
    )
    assert one_fail["level"] == "independent_try"
    assert one_fail["regressed"] is False
    assert one_fail["consecutive_independent_failures"] == 1

    two_fails = resolve_scaffold_state(
        [
            {"attempt_id": "f1", "passed": False, "occurred_at": NOW - timedelta(hours=2)},
            {"attempt_id": "f2", "passed": False, "occurred_at": NOW - timedelta(hours=1)},
        ],
        initial_level="independent_try",
    )
    assert two_fails["level"] == "light_cue"
    assert two_fails["regressed"] is True
    assert two_fails["regressed_count"] == 1
    assert two_fails["trace"][-1]["regressed"] is True
    assert two_fails["ui_hint_mode"] == "chip"
    assert two_fails["hint_text"] == "先核对条件"

    # Non-comparable failure does NOT regress
    non_comp = resolve_scaffold_state(
        [
            {"attempt_id": "f1", "passed": False, "comparable": True, "occurred_at": NOW - timedelta(hours=2)},
            {"attempt_id": "f2", "passed": False, "comparable": False, "occurred_at": NOW - timedelta(hours=1)},
        ],
        initial_level="independent_try",
    )
    assert non_comp["level"] == "independent_try"
    assert non_comp["regressed"] is False

    # Clamped at demo: 2 failures at demo stay at demo
    clamped = resolve_scaffold_state(
        [
            {"attempt_id": "d1", "passed": False, "occurred_at": NOW - timedelta(hours=2)},
            {"attempt_id": "d2", "passed": False, "occurred_at": NOW - timedelta(hours=1)},
        ],
        initial_level="demo",
    )
    assert clamped["level"] == "demo"
    assert clamped["regressed"] is False


def test_b03_cross_discipline_undelivered_readonly_help_priority_and_refusal():
    attempts = [
        # Cross-discipline ("law") MUST be completely ignored when evaluating "math"
        {"attempt_id": "law-1", "discipline_scope": "law", "passed": True, "occurred_at": NOW - timedelta(hours=6)},
        {"attempt_id": "law-2", "discipline_scope": "law", "passed": False, "occurred_at": NOW - timedelta(hours=5)},
        # Undelivered suggestion NEVER affects stage/pass/fail
        {
            "attempt_id": "undeliv-1",
            "discipline_scope": "math",
            "delivered": False,
            "passed": True,
            "occurred_at": NOW - timedelta(hours=4),
        },
        # Read-only / displayed-no-attempt -> unknown, never changes stage
        {
            "attempt_id": "ro-1",
            "discipline_scope": "math",
            "read_only": True,
            "passed": False,
            "occurred_at": NOW - timedelta(hours=3),
        },
        {
            "attempt_id": "noatt-1",
            "discipline_scope": "math",
            "attempted": False,
            "occurred_at": NOW - timedelta(hours=2),
        },
        # Help priority: even if user passed after requesting help, NEVER independent_passed!
        {
            "attempt_id": "help-1",
            "discipline_scope": "math",
            "help_requested": True,
            "passed": True,
            "occurred_at": NOW - timedelta(hours=1),
        },
    ]

    state = resolve_scaffold_state(attempts, discipline_scope="math", initial_level="independent_try")
    assert state["level"] == "independent_try"
    assert state["independent_pass_count"] == 0
    assert state["ignored_cross_scope_count"] == 2
    assert state["undelivered_count"] == 1
    assert state["unknown_count"] == 2
    assert state["assisted_count"] == 1
    assert state["help_requests_count"] == 1
    assert state["last_help_honored"] is True
    outcomes = [step["outcome"] for step in state["trace"]]
    assert outcomes == ["undelivered", "unknown", "unknown", "assisted_pass"]
    assert all(step["independent_passed"] is False for step in state["trace"])

    # User refusal immediately pauses routine reminders
    refused = resolve_scaffold_state(
        [
            {"attempt_id": "ref-1", "discipline_scope": "math", "declined": True, "occurred_at": NOW},
        ],
        discipline_scope="math",
        initial_level="light_cue",
    )
    assert refused["routine_reminders_paused"] is True
    assert refused["pause_reason"] == "user_declined"
    assert refused["ui_hint_mode"] == "on_demand_only"
    assert refused["hint_text"] == ""


@pytest.mark.asyncio
async def test_b03_db_record_scaffold_event_and_summary_replay(db_session):
    await record_scaffold_event(
        db_session,
        1,
        discipline_scope="math",
        skill_key=DEFAULT_SKILL_KEY,
        passed=True,
        now_utc=NOW - timedelta(hours=3),
    )
    await record_scaffold_event(
        db_session,
        1,
        discipline_scope="math",
        skill_key=DEFAULT_SKILL_KEY,
        passed=True,
        now_utc=NOW - timedelta(hours=2),
    )
    # Cross-discipline failure must not affect math
    await record_scaffold_event(
        db_session,
        1,
        discipline_scope="history",
        skill_key=DEFAULT_SKILL_KEY,
        passed=False,
        now_utc=NOW - timedelta(hours=1),
    )

    summary = await build_p1_behavior_summary(
        db_session,
        1,
        skill_key=DEFAULT_SKILL_KEY,
        discipline_scope="math",
        now_utc=NOW,
    )
    assert summary["scaffold_hint"]["level"] == "light_cue"
    assert summary["scaffold_hint"]["ui_hint_mode"] == "chip"
    assert summary["scaffold_hint"]["hint_text"] == "先核对条件"
    assert summary["scaffold_hint"]["ignored_cross_scope_count"] == 1


# ===========================================================================
# B04: P1-04 Exact UTC 48h Retest, Joint 7-Day x Novel Transfer & Dispute Sync
# ===========================================================================


def test_b04_exact_utc_48h_calendar_day_trap_and_exact_second_boundaries():
    # Acceptance B04 calendar trap: 20日 23:55 -> 22日 00:05 is ONLY 24h 10m!
    trap = evaluate_exact_utc_retest(
        remediation_completed_at=datetime(2026, 12, 20, 23, 55, 0, tzinfo=TZ_SHANGHAI),
        now_utc=datetime(2026, 12, 22, 0, 5, 0, tzinfo=TZ_SHANGHAI),
    )
    assert trap["meets_48h_no_help"] is False
    assert trap["status"] == "cooling_down"
    assert trap["elapsed_utc_seconds"] == pytest.approx(24 * 3600 + 10 * 60)
    assert trap["badge_label"] == "距上次提示 24 小时"
    assert "48" not in trap["badge_label"]
    assert trap["badge_label"] != "独立复测"

    # 47:59:59 -> False
    just_short = evaluate_exact_utc_retest(
        remediation_completed_at="2026-12-20T00:00:00Z",
        now_utc="2026-12-21T23:59:59Z",
    )
    assert just_short["meets_48h_no_help"] is False
    assert just_short["elapsed_utc_seconds"] == 48 * 3600 - 1
    assert just_short["badge_label"] == "距上次提示 47 小时"

    # 48:00:00 -> True
    exact_48h = evaluate_exact_utc_retest(
        remediation_completed_at="2026-12-20T00:00:00Z",
        now_utc="2026-12-22T00:00:00Z",
    )
    assert exact_48h["meets_48h_no_help"] is True
    assert exact_48h["status"] == "ready_48h_independent"
    assert exact_48h["elapsed_utc_seconds"] == 48 * 3600
    assert exact_48h["badge_label"] == "独立复测"

    # Missing all anchors -> unknown
    missing = evaluate_exact_utc_retest(now_utc=NOW)
    assert missing["status"] == "unknown"
    assert missing["meets_48h_no_help"] is False
    assert missing["elapsed_utc_hours"] is None
    assert missing["badge_label"] == "间隔待确认"


def test_b04_exact_utc_cross_timezone_and_last_minute_help_reset():
    # +08:00 anchor (2026-12-20T08:00:00+08:00 == 2026-12-20T00:00:00Z) vs UTC
    tz_short = evaluate_exact_utc_retest(
        original_assessment_at="2026-12-20T08:00:00+08:00",
        now_utc="2026-12-21T23:59:59Z",
    )
    assert tz_short["meets_48h_no_help"] is False

    tz_exact = evaluate_exact_utc_retest(
        original_assessment_at="2026-12-20T08:00:00+08:00",
        now_utc="2026-12-22T00:00:00Z",
    )
    assert tz_exact["meets_48h_no_help"] is True
    assert tz_exact["badge_label"] == "独立复测"

    # -05:00 anchor (2026-12-20T10:00:00-05:00 == 2026-12-20T15:00:00Z) vs naive UTC
    ny_exact = evaluate_exact_utc_retest(
        remediation_completed_at=datetime(2026, 12, 20, 10, 0, 0, tzinfo=TZ_NEW_YORK),
        now_utc=datetime(2026, 12, 22, 15, 0, 0),  # naive -> assumed UTC
    )
    assert ny_exact["meets_48h_no_help"] is True

    # Last-minute help resets the 48h clock even when assessment & remediation are >48h old!
    base = datetime(2026, 12, 20, 0, 0, 0, tzinfo=UTC)
    last_minute_help = evaluate_exact_utc_retest(
        original_assessment_at=base,
        remediation_completed_at=base + timedelta(hours=2),
        latest_relevant_help_at=base + timedelta(hours=47, minutes=59),
        now_utc=base + timedelta(hours=48, minutes=5),
    )
    assert last_minute_help["meets_48h_no_help"] is False
    assert last_minute_help["anchor_source"] == "latest_relevant_help"
    assert last_minute_help["elapsed_utc_seconds"] == 6 * 60
    assert last_minute_help["badge_label"] == "距上次提示不足 1 小时"


def test_b04_joint_seven_day_novel_transfer_rejects_split_attempts_and_verifies_joint():
    prior = datetime(2026, 12, 10, 0, 0, 0, tzinfo=UTC)

    # Two separate attempts: #1 satisfies 7-day different-item (non-novel),
    # #2 satisfies strict novel (only 2 days elapsed) -> joint_pass_count MUST be 0!
    split_attempts = [
        {
            "attempt_id": "split-7d-only",
            "source_id": 10,
            "passed": True,
            "hint_exposure": "none",
            "is_different_item": True,
            "prior_anchor_at": prior,
            "attempted_at": prior + timedelta(days=8),
            "scenario_level": "numeric_variant",
        },
        {
            "attempt_id": "split-novel-only",
            "source_id": 11,
            "passed": True,
            "hint_exposure": "none",
            "is_different_item": True,
            "prior_anchor_at": prior,
            "attempted_at": prior + timedelta(days=2),
            "scenario_level": "novel_scenario",
        },
    ]
    split_res = evaluate_joint_seven_day_novel_transfer(split_attempts)
    assert split_res["joint_pass_count"] == 0
    assert split_res["seven_day_different_item_only_count"] == 1
    assert split_res["strict_novel_only_count"] == 1

    # Boundary: 6d 23h 59m 59s is NOT 7 days; assisted/same-item/disputed fail;
    # exact 7d 0s unassisted different-item strict-novel passes!
    boundary_attempts = [
        {
            "attempt_id": "short-by-1s",
            "source_id": 20,
            "passed": True,
            "hint_exposure": "none",
            "is_different_item": True,
            "prior_anchor_at": prior,
            "attempted_at": prior + timedelta(days=7) - timedelta(seconds=1),
            "scenario_level": "novel_scenario",
        },
        {
            "attempt_id": "assisted-7d-novel",
            "source_id": 21,
            "passed": True,
            "hint_exposure": "minimal",
            "is_different_item": True,
            "prior_anchor_at": prior,
            "attempted_at": prior + timedelta(days=9),
            "scenario_level": "strict_novel_scenario",
        },
        {
            "attempt_id": "disputed-7d-novel",
            "source_id": 999,
            "passed": True,
            "hint_exposure": "none",
            "is_different_item": True,
            "prior_anchor_at": prior,
            "attempted_at": prior + timedelta(days=9),
            "scenario_level": "far_transfer",
        },
        {
            "attempt_id": "same-item-7d-novel",
            "source_id": 22,
            "passed": True,
            "hint_exposure": "none",
            "is_different_item": False,
            "prior_anchor_at": prior,
            "attempted_at": prior + timedelta(days=9),
            "scenario_level": "synthesis",
        },
        {
            "attempt_id": "true-joint-pass",
            "source_id": 23,
            "passed": True,
            "hint_exposure": "none",
            "is_different_item": True,
            "prior_anchor_at": prior,
            "attempted_at": prior + timedelta(days=7),
            "scenario_level": "real_artifact_novel",
        },
    ]
    res = evaluate_joint_seven_day_novel_transfer(boundary_attempts, disputed_source_ids=[999])
    assert res["joint_pass_count"] == 1
    assert res["qualifying_attempt_ids"] == ["true-joint-pass"]
    assert res["disputed_or_revoked_count"] == 1
    assert res["assisted_or_failed_count"] == 1


@pytest.mark.asyncio
async def test_b04_build_p1_behavior_summary_syncs_dispute_without_deleting_raw_history(db_session):
    # Create owned Material, Chapter, Questions, QuestionSources, WrongQuestions,
    # Goal, Task, OutputEvaluation, OutcomeRetest, and LearningEvents.
    mat = Material(id=1, user_id=1, title="概率论真题", file_type="md")
    ch = Chapter(id=1, material_id=1, title="条件概率", order_index=1)
    q_target = Question(id=100, user_id=1, chapter_id=1, question_type="short_answer", content="题目A", answer="r/(r+b)")
    q_other = Question(id=1, user_id=1, chapter_id=1, question_type="short_answer", content="题目B", answer="1/2")
    qs_target = QuestionSource(
        id=1,
        user_id=1,
        source_kind="exam",
        source_id=1,
        chapter_id=1,
        source_revision="rev1",
        locator="item:1",
        part_path="",
        item_no="1",
        item_revision="irev1",
        stem="不放回抽球题",
        official_answer="r/(r+b)",
        answer_origin="official_key",
        question_id=100,
        usability_level="verifiable",
        dispute_state="none",
    )
    # Deliberately give qs_other question_id=1 == qs_target.id to prove zero namespace collision!
    qs_other = QuestionSource(
        id=2,
        user_id=1,
        source_kind="exam",
        source_id=1,
        chapter_id=1,
        source_revision="rev1",
        locator="item:2",
        part_path="",
        item_no="2",
        item_revision="irev2",
        stem="另一道独立题",
        official_answer="1/2",
        answer_origin="official_key",
        question_id=1,
        usability_level="verifiable",
        dispute_state="none",
    )
    wq_target = WrongQuestion(id=1, user_id=1, question_id=100, wrong_count=1, error_type="边界遗漏")
    wq_other = WrongQuestion(id=2, user_id=1, question_id=1, wrong_count=1, error_type="边界遗漏")
    goal = Goal(id=1, user_id=1, title="掌握概率论")
    task = Task(id=1, goal_id=1, title="刷真题")
    ev_eval = OutputEvaluation(
        id=1,
        user_id=1,
        task_id=1,
        material_id=1,
        chapter_id=1,
        attempt_id="eval-att-1",
        passed=False,
        score=0,
        created_at=(NOW - timedelta(days=10)).replace(tzinfo=None),
    )
    retest = OutcomeRetest(
        id=1,
        user_id=1,
        goal_id=1,
        task_id=1,
        evaluation_id=1,
        due_date=date(2026, 12, 22),
        mode="goal_based",
        question_id=100,
        status="passed",
        response_score=100,
        answer_without_hints=True,
        evidence_quality="answer_key",
        completed_at=(NOW - timedelta(days=1)).replace(tzinfo=None),
        created_at=(NOW - timedelta(days=10)).replace(tzinfo=None),
        source_ref={
            "question_source_id": 1,
            "is_different_item": True,
            "scenario_level": "novel_scenario",
            "prior_anchor_at": (NOW - timedelta(days=10)).isoformat().replace("+00:00", "Z"),
            "remediation_completed_at": (NOW - timedelta(hours=50)).isoformat().replace("+00:00", "Z"),
        },
    )
    behavior_events = [
        LearningEvent(
            user_id=1,
            event_type="practice.answered",
            event_category="practice",
            source="test",
            task_id=1,
            chapter_id=1,
            timestamp=(NOW - timedelta(days=5)).replace(tzinfo=None),
            event_data={
                "skill_key": DEFAULT_SKILL_KEY,
                "attempt_id": "b-att-1",
                "question_source_id": 1,
                "user_answer": "原答1：直接按剩余球算",
                "omission": True,
            },
        ),
        LearningEvent(
            user_id=1,
            event_type="practice.answered",
            event_category="practice",
            source="test",
            task_id=2,
            chapter_id=1,
            timestamp=(NOW - timedelta(days=4)).replace(tzinfo=None),
            event_data={
                "skill_key": DEFAULT_SKILL_KEY,
                "attempt_id": "b-att-2",
                "question_source_id": 2,
                "user_answer": "原答2：未核对前提",
                "omission": True,
            },
        ),
        LearningEvent(
            user_id=1,
            event_type="practice.answered",
            event_category="practice",
            source="test",
            task_id=2,
            chapter_id=1,
            timestamp=(NOW - timedelta(days=3)).replace(tzinfo=None),
            event_data={
                "skill_key": DEFAULT_SKILL_KEY,
                "attempt_id": "b-att-3",
                "question_source_id": 2,
                "user_answer": "原答3：先核对前提再算",
                "omission": False,
                "passed": True,
                "hint_exposure": "none",
            },
        ),
    ]
    db_session.add_all(
        [mat, ch, q_target, q_other, qs_target, qs_other, wq_target, wq_other, goal, task, ev_eval, retest, *behavior_events]
    )
    await db_session.flush()

    before_dispute = await build_p1_behavior_summary(db_session, 1, now_utc=NOW)
    assert set(before_dispute.keys()) >= {"proactive_suggestion", "scaffold_hint", "retest_status", "report_signals"}
    assert before_dispute["proactive_suggestion"]["eligible"] is True
    assert before_dispute["proactive_suggestion"]["verified_root_count"] == 3
    assert before_dispute["retest_status"]["meets_48h_no_help"] is True
    assert before_dispute["retest_status"]["badge_label"] == "独立复测"
    assert before_dispute["retest_status"]["joint_seven_day_novel_transfer"]["joint_pass_count"] == 1
    assert before_dispute["report_signals"]["active_wrong_question_count"] == 2
    assert before_dispute["report_signals"]["verified_independent_retest_count"] == 1
    assert before_dispute["report_signals"]["disputed_count"] == 0

    # Mark qs_target (id=1, question_id=100) as disputed -> immediate refresh!
    qs_target.dispute_state = "disputed"
    await db_session.flush()

    during_dispute = await build_p1_behavior_summary(db_session, 1, now_utc=NOW)
    # qs_target excluded from behavior attribution, transfer, wrong questions & retests
    assert during_dispute["proactive_suggestion"]["verified_root_count"] == 2
    assert during_dispute["proactive_suggestion"]["exclusion_counts"]["question_disputed"] == 1
    assert during_dispute["proactive_suggestion"]["eligible"] is False
    assert during_dispute["retest_status"]["joint_seven_day_novel_transfer"]["joint_pass_count"] == 0
    assert during_dispute["report_signals"]["disputed_source_ids"] == [1]
    assert during_dispute["report_signals"]["disputed_count"] == 1
    # Zero namespace collision: wq_other (question_id=1) stays active!
    assert during_dispute["report_signals"]["active_wrong_question_count"] == 1
    assert during_dispute["report_signals"]["excluded_disputed_wrong_question_count"] == 1
    assert during_dispute["report_signals"]["verified_independent_retest_count"] == 0
    assert during_dispute["report_signals"]["excluded_disputed_retest_count"] == 1
    assert during_dispute["report_signals"]["raw_history_preserved"] is True

    # Raw DB history MUST remain completely intact (zero deletions!)
    raw_event_count = await db_session.scalar(select(func.count(LearningEvent.id)).where(LearningEvent.user_id == 1))
    raw_wq_count = await db_session.scalar(select(func.count(WrongQuestion.id)).where(WrongQuestion.user_id == 1))
    raw_rt_count = await db_session.scalar(select(func.count(OutcomeRetest.id)).where(OutcomeRetest.user_id == 1))
    assert raw_event_count == 3
    assert raw_wq_count == 2
    assert raw_rt_count == 1

    # Resolving dispute immediately restores valid counts!
    qs_target.dispute_state = "resolved_valid"
    await db_session.flush()

    after_resolve = await build_p1_behavior_summary(db_session, 1, now_utc=NOW)
    assert after_resolve["proactive_suggestion"]["eligible"] is True
    assert after_resolve["proactive_suggestion"]["verified_root_count"] == 3
    assert after_resolve["retest_status"]["joint_seven_day_novel_transfer"]["joint_pass_count"] == 1
    assert after_resolve["report_signals"]["active_wrong_question_count"] == 2
    assert after_resolve["report_signals"]["verified_independent_retest_count"] == 1


def test_b02_none_root_field_falls_through_to_attempt_and_bare_attempt_exclude():
    events = [
        {
            "evidence_root_id": None,
            "attempt_id": "att-fallthrough-1",
            "occurred_at": NOW - timedelta(days=3),
            "task_id": 1,
            "user_answer": "原答1",
            "omission": True,
        },
        {
            "evidence_root_id": None,
            "attempt_id": "att-fallthrough-2",
            "occurred_at": NOW - timedelta(days=2),
            "task_id": 2,
            "user_answer": "原答2",
            "omission": True,
        },
        {
            "evidence_root_id": None,
            "attempt_id": "att-fallthrough-3",
            "occurred_at": NOW - timedelta(days=1),
            "task_id": 2,
            "user_answer": "原答3",
            "omission": False,
            "passed": True,
            "hint_exposure": "none",
        },
    ]
    res = evaluate_behavior_candidates(events, now_utc=NOW)
    assert res["verified_root_count"] == 3
    assert res["eligible"] is True

    # Excluding by bare attempt_id immediately removes that root
    res_excl = evaluate_behavior_candidates(
        events,
        user_feedback_events=[
            {
                "action": "exclude_evidence",
                "skill_key": DEFAULT_SKILL_KEY,
                "evidence_root_id": "att-fallthrough-1",
                "occurred_at": NOW - timedelta(hours=1),
            }
        ],
        now_utc=NOW,
    )
    assert res_excl["verified_root_count"] == 2
    assert res_excl["eligible"] is False


def test_b03_mastery_pause_recovers_on_regression_while_user_refusal_stays_paused():
    # Mastery pause -> 2 consecutive independent failures -> regresses & resumes support
    mastery_then_fail = resolve_scaffold_state(
        [
            {"attempt_id": "d1", "passed": True, "task_id": 1, "occurred_at": NOW - timedelta(hours=6)},
            {"attempt_id": "d2", "passed": True, "task_id": 2, "occurred_at": NOW - timedelta(hours=5)},
            {"attempt_id": "f1", "passed": False, "task_id": 3, "occurred_at": NOW - timedelta(hours=2)},
            {"attempt_id": "f2", "passed": False, "task_id": 4, "occurred_at": NOW - timedelta(hours=1)},
        ],
        initial_level="delayed_verify",
    )
    assert mastery_then_fail["level"] == "independent_try"
    assert mastery_then_fail["regressed"] is True
    assert mastery_then_fail["routine_reminders_paused"] is False

    # User refusal stays paused even if 2 failures occur afterward
    refused_then_fail = resolve_scaffold_state(
        [
            {"attempt_id": "r1", "declined": True, "occurred_at": NOW - timedelta(hours=4)},
            {"attempt_id": "f1", "passed": False, "occurred_at": NOW - timedelta(hours=2)},
            {"attempt_id": "f2", "passed": False, "occurred_at": NOW - timedelta(hours=1)},
        ],
        initial_level="independent_try",
    )
    assert refused_then_fail["level"] == "light_cue"
    assert refused_then_fail["regressed"] is True
    assert refused_then_fail["routine_reminders_paused"] is True
    assert refused_then_fail["pause_reason"] == "user_declined"


@pytest.mark.asyncio
async def test_b04_cold_start_facts_only_and_db_last_minute_help_resets_retest_badge(db_session):
    # Cold start for brand-new user 2 -> strictly factual, unknown retest interval
    cold = await build_p1_behavior_summary(db_session, 2, now_utc=NOW)
    assert cold["proactive_suggestion"]["eligible"] is False
    assert cold["proactive_suggestion"]["user_initiated_practice_blocked"] is False
    assert cold["scaffold_hint"]["level"] == "demo"
    assert cold["retest_status"]["status"] == "unknown"
    assert cold["retest_status"]["meets_48h_no_help"] is False
    assert cold["retest_status"]["badge_label"] == "间隔待确认"
    assert cold["report_signals"]["before_after_facts"]["has_comparable_before_after"] is False

    # Remediation 50h ago -> ready_48h_independent, then last-minute help 10m ago resets badge!
    db_session.add(
        LearningEvent(
            user_id=2,
            event_type="remediation.completed",
            event_category="review",
            source="test",
            timestamp=(NOW - timedelta(hours=50)).replace(tzinfo=None),
            event_data={},
        )
    )
    await db_session.flush()

    ready = await build_p1_behavior_summary(db_session, 2, now_utc=NOW)
    assert ready["retest_status"]["meets_48h_no_help"] is True
    assert ready["retest_status"]["badge_label"] == "独立复测"

    db_session.add(
        LearningEvent(
            user_id=2,
            event_type="ai.question.asked",
            event_category="interaction",
            source="test",
            timestamp=(NOW - timedelta(minutes=10)).replace(tzinfo=None),
            event_data={},
        )
    )
    await db_session.flush()

    after_help = await build_p1_behavior_summary(db_session, 2, now_utc=NOW)
    assert after_help["retest_status"]["meets_48h_no_help"] is False
    assert after_help["retest_status"]["anchor_source"] == "latest_relevant_help"
    assert after_help["retest_status"]["badge_label"] == "距上次提示不足 1 小时"
