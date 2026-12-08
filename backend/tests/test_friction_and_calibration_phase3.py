"""Phase 3 persistence, stop-loss, two-layer calibration and tenant isolation."""
import json
from datetime import timedelta

import pytest
from sqlalchemy import event, select
from test_external_connector_migration import isolated_database_url, migrated_database, migrated_database_url  # noqa: F401
from test_first_party_outcome_loop import site, bank  # noqa: F401

from app.models.coach import CoachNudge
from app.models.concept import Concept, ConceptEdge
from app.models.goal import Task
from app.models.learning_event import LearningEvent
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.session import StudySession
from app.services.coach_learning_service import build_proactive_calibration_report
from app.services.learning_friction_service import record_friction_action
from app.services.learning_focus_service import resolve_learning_focus
from app.utils.utc import utc_now_db

pytestmark = pytest.mark.asyncio


async def seed_feedback(site, bank, now):
    async with site.sessions.begin() as db:
        db.add(CoachNudge(id="phase3-feedback", user_id=1, skill_id="learning_priority",
            channel="agent_panel", priority="low", title="probe", body="probe",
            explainability={"proactive": {"goal_id": bank.goal_id, "commitment_id": f"task:{bank.task_id}"}}))
        for i in range(2):
            db.add(LearningEvent(user_id=1, event_type="coach.nudge.feedback", source="coach",
                timestamp=now - timedelta(minutes=i + 1),
                event_data={"nudge_id": "phase3-feedback", "outcome": "too_hard"}))


async def focus(site, bank, now):
    async with site.sessions() as db:
        return await resolve_learning_focus(db, 1, task_id=bank.task_id, now=now)


async def test_escape_cooldown_exact_boundary_and_restore(site, bank):
    now = utc_now_db()
    await seed_feedback(site, bank, now)
    assert (await focus(site, bank, now))["friction"]["state"] == "suspected"
    async with site.sessions.begin() as db:
        result = await record_friction_action(db, 1, commitment_id=f"task:{bank.task_id}",
                                              action="escape_used", mode="1min", now=now)
    cooled = (await focus(site, bank, now + timedelta(hours=47, minutes=59)))["friction"]
    assert cooled["state"] == "none" and not cooled["allow_one_minute_escape"]
    assert cooled["cooldown_until"] == result["cooldown_until"]
    assert "one_minute_prompt" not in cooled and "alternate_prompt" not in cooled
    restored = (await focus(site, bank, now + timedelta(hours=48)))["friction"]
    assert restored["allow_one_minute_escape"] and restored["cooldown_until"] is None


async def test_opt_out_lifetime_title_independence_and_precedence(site, bank):
    now = utc_now_db()
    cid = f"task:{bank.task_id}"
    async with site.sessions.begin() as db:
        await record_friction_action(db, 1, commitment_id=cid, action="opt_out", now=now - timedelta(days=90))
        await record_friction_action(db, 1, commitment_id=cid, action="confirm_obstacle", now=now)
        await record_friction_action(db, 1, commitment_id=cid, action="escape_used", now=now)
        task = await db.scalar(select(Task).where(Task.id == bank.task_id))
        task.title = "完全不同的标题 v2"
    friction = (await focus(site, bank, now))["friction"]
    assert friction["state"] == "none" and friction["opted_out"]
    assert not friction["allow_one_minute_escape"] and friction["cooldown_until"] is None


async def test_confirmed_then_actual_progress_resets_all_old_evidence(site, bank):
    now = utc_now_db()
    await seed_feedback(site, bank, now)
    async with site.sessions.begin() as db:
        result = await record_friction_action(db, 1, commitment_id=f"task:{bank.task_id}",
            action="confirm_obstacle", reason="难" * 250, now=now)
    assert result["state"] == "confirmed"
    friction = (await focus(site, bank, now))["friction"]
    assert friction["state"] == "confirmed" and friction["allow_one_minute_escape"]
    async with site.sessions.begin() as db:
        saved = await db.scalar(select(LearningEvent).where(LearningEvent.user_id == 1,
            LearningEvent.event_type == "coach.friction.confirmed"))
        assert len(saved.event_data["reason"]) == 200
        assert saved.source == saved.event_category == "coach"
        db.add(StudySession(user_id=1, task_id=bank.task_id,
                            started_at=now + timedelta(minutes=1), ended_at=now + timedelta(minutes=2)))
    assert (await focus(site, bank, now + timedelta(minutes=3)))["friction"]["state"] == "none"


async def seed_retests(site, bank, statuses, now, *, probes=3):
    async with site.sessions.begin() as db:
        for i, status in enumerate(statuses):
            evaluation = OutputEvaluation(user_id=1, task_id=bank.task_id, score=20, passed=False,
                gaps=json.dumps(["Python conversion 边界错误"]), created_at=now,
                concept_results=[{"concept_id": bank.concept_id}])
            db.add(evaluation)
            await db.flush()
            db.add(OutcomeRetest(user_id=1, goal_id=bank.goal_id, task_id=bank.task_id,
                evaluation_id=evaluation.id, due_date=now.date(), mode="past_exam",
                status=status, answer_without_hints=(i != 1), completed_at=now,
                created_at=now - timedelta(days=3)))
        for i in range(probes):
            db.add(LearningEvent(user_id=1, event_type="coach.probe.answered", source="coach",
                timestamp=now, event_data={"role": "check" if i % 2 == 0 else "explore", "answer_chars": 20 + i}))
        linked = Concept(user_id=1, name="迁移关联", name_normalized="phase3-link", review_status="confirmed")
        db.add(linked)
        await db.flush()
        db.add(ConceptEdge(user_id=1, from_concept_id=bank.concept_id, to_concept_id=linked.id,
                           edge_type="related_to", review_status="confirmed"))


@pytest.mark.parametrize("statuses,expected,prefer", [
    (["failed", "failed"], "insufficient_sample", False),
    (["passed", "failed", "failed"], "false_prosperity_warning", True),
    (["passed", "passed", "failed"], "healthy", False),
    (["passed", "failed", "passed", "failed"], "healthy", False),
    (["passed", "failed"], "insufficient_sample", False),
])
async def test_calibration_sample_gate_and_hook_slots(site, bank, statuses, expected, prefer):
    now = utc_now_db()
    await seed_retests(site, bank, statuses, now, probes=8)
    async with site.sessions() as db:
        report = await build_proactive_calibration_report(db, 1, now=now)
        assert report["calibration"]["status"] == expected
        assert report["calibration"]["prefer_check_over_explore"] is prefer
        assert report["proximal_behavior"]["probe_answers_total"] == 8
        assert report["proximal_behavior"]["avg_answer_chars"] == 23.5
        assert report["delayed_transfer"]["retest_completed"] == len(statuses)
        assert report["delayed_transfer"]["delayed_pass_rate"] == statuses.count("passed") / len(statuses)
        assert report["delayed_transfer"]["independent_passed"] == sum(
            s == "passed" and i != 1 for i, s in enumerate(statuses))
    resolved = await focus(site, bank, now)
    assert resolved["primary_focus"]["priority_tier"] == "P1"
    assert resolved["calibration_status"] == expected
    assert [h["role"] for h in resolved["starter_hooks"]] == (["check"] if prefer else ["check", "explore"])


async def test_friction_api_ownership_validation_and_no_domain_mutations(site, bank):
    now = utc_now_db()
    await seed_retests(site, bank, ["failed"], now, probes=0)
    async with site.sessions() as db:
        retest = await db.scalar(select(OutcomeRetest).where(OutcomeRetest.user_id == 1))
        rid, status = retest.id, retest.status
        task = await db.scalar(select(Task).where(Task.id == bank.task_id))
        before = (task.status, task.completed_at, retest.answer_without_hints, retest.completed_at)
    for cid in (f"task:{bank.task_id}", f"retest:{rid}"):
        response = await site.request("POST", "/api/coach/friction/action", user_id=2,
                                     json={"commitment_id": cid, "action": "opt_out"})
        assert response.status_code == 400
        for action in ("escape_used", "confirm_obstacle", "opt_out"):
            response = await site.request("POST", "/api/coach/friction/action",
                json={"commitment_id": cid, "action": action, "goal_id": bank.goal_id})
            assert response.status_code == 200 and response.json()["ok"] is True, response.text
    for cid in ("abc", "task:0", "retest:999999", "task:1:extra"):
        assert (await site.request("POST", "/api/coach/friction/action",
            json={"commitment_id": cid, "action": "opt_out"})).status_code == 400
    assert (await site.request("POST", "/api/coach/friction/action",
        json={"commitment_id": f"task:{bank.task_id}", "action": "other"})).status_code == 422
    async with site.sessions() as db:
        retest = await db.scalar(select(OutcomeRetest).where(OutcomeRetest.user_id == 1, OutcomeRetest.id == rid))
        task = await db.scalar(select(Task).where(Task.id == bank.task_id))
        assert retest.status == status
        assert before == (task.status, task.completed_at, retest.answer_without_hints, retest.completed_at)


async def test_warning_filters_prepared_slots_but_not_p3(site, bank, monkeypatch):
    from app.services import study_brief_prep_service
    from test_first_party_outcome_loop import seed_bank
    now = utc_now_db()
    await seed_retests(site, bank, ["failed"] * 3, now)
    prepared = [{"hook_id": "chk:prepared", "role": "check"},
                {"hook_id": "exp:prepared", "role": "explore"}]
    async def load(*args, **kwargs):
        return prepared
    monkeypatch.setattr(study_brief_prep_service, "load_valid_prepared_hooks", load)
    resolved = await focus(site, bank, now)
    assert resolved["calibration_status"] == "false_prosperity_warning"
    assert resolved["starter_hooks"] == [prepared[0]]
    second = await seed_bank(site, title="并行无能力欠账目标")
    async with site.sessions() as db:
        resolved = await resolve_learning_focus(db, 1, task_id=second.task_id, now=now)
        assert resolved["primary_focus"]["priority_tier"] == "P3"
        assert resolved["starter_hooks"] == prepared


async def test_no_probes_does_not_trigger_warning_and_helper_clamps_window(site, bank):
    now = utc_now_db()
    await seed_retests(site, bank, ["failed"] * 3, now, probes=0)
    async with site.sessions() as db:
        report = await build_proactive_calibration_report(db, 1, days=1, now=now)
        assert report["window_days"] == 7
        assert report["calibration"]["status"] == "healthy"
        assert report["calibration"]["prefer_check_over_explore"] is False
        assert (await build_proactive_calibration_report(db, 1, days=365, now=now))["window_days"] == 90


async def test_calibration_api_tenant_window_empty_and_zero_writes(site, bank, migrated_database):
    now = utc_now_db() - timedelta(seconds=1)
    await seed_retests(site, bank, ["failed"] * 3, now)
    async with site.sessions.begin() as db:
        for kind, outcome in (("coach.friction.escape_used", None), ("coach.friction.opt_out", None),
                              ("coach.nudge.expired", "ignored_after_shown"), ("coach.nudge.dismissed", "too_disruptive")):
            db.add(LearningEvent(user_id=1, source="coach", event_type=kind, timestamp=now,
                                  event_data={"outcome": outcome}))
        db.add(LearningEvent(user_id=1, source="coach", event_type="coach.probe.answered",
            timestamp=now - timedelta(days=91), event_data={"answer_chars": 10000}))
    writes = []
    def capture(conn, cursor, statement, params, context, many):
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            writes.append(statement)
    event.listen(migrated_database.sync_engine, "before_cursor_execute", capture)
    try:
        own = await site.request("GET", "/api/coach/learning/calibration")
        foreign = await site.request("GET", "/api/coach/learning/calibration", user_id=2)
        assert own.status_code == foreign.status_code == 200
        a, b = own.json(), foreign.json()
        assert a["calibration"]["status"] == "false_prosperity_warning"
        assert a["proximal_behavior"]["probe_answers_total"] == 3
        assert all(a["proximal_behavior"][k] == 1 for k in (
            "friction_escapes_used", "friction_opt_outs", "shown_ignored", "too_disruptive"))
        assert b["proximal_behavior"]["probe_answers_total"] == b["delayed_transfer"]["retest_completed"] == 0
        assert b["proximal_behavior"]["avg_answer_chars"] is None
        assert b["delayed_transfer"]["delayed_pass_rate"] is None
        assert b["calibration"]["status"] == "insufficient_sample"
        assert (await site.request("GET", "/api/coach/learning/calibration?days=6")).status_code == 422
        assert (await site.request("GET", "/api/coach/learning/calibration?days=91")).status_code == 422
        assert writes == []
    finally:
        event.remove(migrated_database.sync_engine, "before_cursor_execute", capture)
