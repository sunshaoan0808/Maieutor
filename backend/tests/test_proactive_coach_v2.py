"""Proactive coach v2: SQL evidence, quiet preparation, and soft cooling."""
import json
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.models
from app.database import Base
from app.models.user import User
from app.models.coach import CoachPreference, CoachNudge, CoachSkillStats
from app.models.concept import Concept, ConceptEdge, ConceptLink
from app.models.material import Material, Chapter
from app.models.goal import Goal
from app.models.session import StudySession
from app.models.chat import ChatConversation
from app.models.memory import ConversationSummary, UserMemory
from app.models.progress import OutputEvaluation
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.question import ReviewSchedule
from app.models.learner_model import UserConceptState
from app.models.learning_event import LearningEvent
from app.models.notification import UserNotification
from app.models.agent import AgentJob
from app.services.coach_proactive_judgement import (
    additional_rule_candidates, rule_candidates, _enrich_proactive_context,
    validate_proactive_judgement,
)
from app.services.learning_recommendation_service import compute_active_focus, list_learning_recommendations
from app.services.coach_action_service import create_coach_nudge, silent_prep_context, _coach_prompt_route
from app.services.coach_action_attempt_service import expire_due_coach_nudges
from app.services.coach_skills.base import CoachSkillResult
from app.services.coach_policy_engine import evaluate_coach_policy
from app.services.coach_proactivity_service import proactive_policy_context, preference_status
from app.services.coach_runtime_service import run_proactive_learning_cycle
from app.services.learning_event_service import CanonicalEventType

NOW = datetime(2026, 11, 13, 12, 55)
PREFS = {"enabled": True, "proactive_enabled": True, "proactivity_level": "medium",
         "ai_judgement_enabled": True, "min_minutes_between_nudges": 0, "time_zone": "UTC"}
CANDIDATE = {"candidate_id": "probe", "evidence_ids": ["concept:1"], "supports_plan": False}
OUTPUT = {"decision": "suggest", "candidate_id": "probe", "message": "递归的终止条件能去掉吗？",
          "evidence_ids": ["concept:1"], "reason": "有明确的错因"}


@pytest_asyncio.fixture
async def factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'v2.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        for uid in (1, 2):
            db.add(User(id=uid, username=f"v2-{uid}", email=f"v2-{uid}@test.invalid", hashed_password="x"))
            db.add(CoachPreference(user_id=uid, **PREFS))
        await db.commit()
    yield sessions
    await engine.dispose()


def concept(cid, uid=1, name=None):
    return Concept(id=cid, user_id=uid, name=name or f"概念{cid}",
                   name_normalized=f"concept-{cid}", review_status="confirmed")


def evaluation(cid, *, uid=1, score=30, passed=False, age=1, gaps="边界条件遗漏"):
    return OutputEvaluation(user_id=uid, passed=passed, score=score, gaps=json.dumps([gaps]),
        concept_results=[{"concept_id": cid, "verdict": "covered" if passed else "wrong"}],
        created_at=NOW - timedelta(hours=age))


def policy(coach=None, payload=None, skill="learning_priority", severity="info"):
    return evaluate_coach_policy(
        {"source": "agent_runtime", "_automated": True, "severity": severity,
         "event_type": "plan.collapsed" if skill == "planning_rescue" else "learning.priority_detected",
         "payload": {"concept_id": 1, "candidate_kind": "stuck_micro_probe", **(payload or {})}},
        {"generated_at": NOW.isoformat(), "coach": coach or {}}, PREFS, [])


@pytest.mark.parametrize("decision", ["suggest", "prepare_silently", "propose_plan"])
def test_four_state_optional_fields_and_legacy_shape(decision):
    value = {**OUTPUT, "decision": decision}
    candidate = {**CANDIDATE, "supports_plan": decision == "propose_plan"}
    assert validate_proactive_judgement(value, [candidate], "zh-CN") == value
    extended = {**value, "title": "一个新角度", "starter_prompt": "我想试试这个边界条件。", "action_label": "直接答一句"}
    assert validate_proactive_judgement(extended, [candidate], "zh-CN") == extended


@pytest.mark.parametrize("change", [
    {"unknown": "x"}, {"title": ""}, {"title": "x" * 81},
    {"starter_prompt": "x" * 301}, {"action_label": "x" * 33},
    {"starter_prompt": "你不学我就不理你了。"}, {"title": "你不学我就不理你了。"},
    {"action_label": "你不学我就不理你了。"}, {"starter_prompt": None},
])
def test_new_protocol_fails_closed(change):
    with pytest.raises(ValueError):
        validate_proactive_judgement({**OUTPUT, **change}, [CANDIDATE], "zh-CN")


def test_none_cannot_smuggle_optional_copy():
    value = {**OUTPUT, "decision": "none", "candidate_id": "", "message": "", "evidence_ids": []}
    assert validate_proactive_judgement(value, [CANDIDATE], "zh-CN") == value
    for copy in ("hello", None, 0):
        with pytest.raises(ValueError):
            validate_proactive_judgement({**value, "starter_prompt": copy}, [CANDIDATE], "zh-CN")


@pytest.mark.asyncio
async def test_unseen_risk_zero_but_real_review_still_due(factory):
    async with factory() as db:
        db.add_all([concept(1), concept(2), concept(3)])
        db.add(UserConceptState(user_id=1, concept_id=2, attempt_count=0, forgetting_risk=.99,
                                model_version="test", last_evidence_at=None))
        await db.flush()
        result = await list_learning_recommendations(db, 1, as_of=NOW)
        assert not any(i["task_type"] == "review_due" for i in result["items"])
        db.add(ReviewSchedule(user_id=1, item_type="concept", item_id=3,
            scheduled_date=NOW-timedelta(hours=1), status="pending", is_archived=False))
        await db.flush()
        result = await list_learning_recommendations(db, 1, as_of=NOW)
        due = [i for i in result["items"] if i["task_type"] == "review_due"]
        assert len(due) == 1 and due[0]["concept_id"] == 3 and due[0]["forgetting_risk"] == 0


@pytest.mark.asyncio
async def test_active_focus_72_hours_boost_and_tenant_boundary(factory):
    async with factory() as db:
        db.add_all([concept(1), concept(2), concept(3, 2)])
        db.add_all([Material(id=1, user_id=1, title="教材"), Material(id=2, user_id=2, title="私密")])
        await db.flush()
        db.add_all([Chapter(id=1, material_id=1, title="递归", order_index=1),
                    Chapter(id=2, material_id=2, title="私密", order_index=1)])
        db.add(Goal(id=1, user_id=1, material_id=1, title="学递归", status="active"))
        await db.flush()
        db.add_all([ConceptLink(user_id=1, concept_id=1, target_type="chapter", target_id=1),
                    ConceptLink(user_id=2, concept_id=3, target_type="chapter", target_id=2)])
        for cid, uid in ((1, 1), (2, 1), (3, 2)):
            db.add(UserConceptState(user_id=uid, concept_id=cid, attempt_count=2,
                forgetting_risk=.9, mastery_estimate=40, confidence=.8,
                last_evidence_at=NOW-timedelta(days=5), model_version="test"))
        db.add_all([StudySession(user_id=1, chapter_id=1, started_at=NOW-timedelta(hours=71)),
                    StudySession(user_id=2, chapter_id=2, started_at=NOW-timedelta(hours=1))])
        await db.flush()
        focus = await compute_active_focus(db, 1, NOW)
        assert focus == {"concept_ids": {1}, "goal_ids": {1}, "material_ids": {1}}
        result = await list_learning_recommendations(db, 1, as_of=NOW)
        focused = next(i for i in result["items"] if i["concept_id"] == 1 and i["task_type"] == "review_due")
        assert focused["score_components"]["active_focus"] == .18
        other = next(i for i in result["items"] if i["concept_id"] == 2)
        assert not other["score_components"].get("active_focus")
        assert all(0 <= i["score"] <= 1 for i in result["items"])
        assert (await compute_active_focus(db, 1, NOW+timedelta(hours=2)))["concept_ids"] == set()


@pytest.mark.asyncio
async def test_inspiring_candidates_names_gaps_and_isolation(factory):
    async with factory() as db:
        db.add_all([concept(1, name="递归"), concept(2, name="归纳法"), concept(3, 2, "秘密概念")])
        await db.flush()
        db.add_all([evaluation(1), evaluation(1, age=2),
                    evaluation(2, passed=True, score=95),
                    evaluation(3, uid=2, passed=True, score=98)])
        db.add_all([ConceptEdge(user_id=1, from_concept_id=1, to_concept_id=2,
                               edge_type="related_to", review_status="confirmed"),
                    ConceptEdge(user_id=2, from_concept_id=1, to_concept_id=3,
                                edge_type="related_to", review_status="confirmed")])
        db.add(UserMemory(user_id=1, memory_key="weak", memory_value="归纳法容易忘",
                          category="weakness", status="active", review_status="confirmed", updated_at=NOW))
        await db.flush()
        choices = await additional_rule_candidates(db, 1, NOW, "UTC")
        by_kind = {c["kind"]: c for c in choices}
        assert {"knowledge_bridge", "stuck_micro_probe", "momentum_spark", "repeated_stuck"} <= set(by_kind)
        assert "递归" in by_kind["repeated_stuck"]["summary"]
        assert "边界条件遗漏" in by_kind["repeated_stuck"]["summary"]
        assert by_kind["repeated_stuck"]["payload"]["concept_name"] == "递归"
        assert any(e.startswith("memory:") for e in by_kind["knowledge_bridge"]["evidence_ids"])
        assert "秘密概念" not in json.dumps(choices, ensure_ascii=False)
        assert all(c["source_items"] and c["focus_match"] for c in choices)
        ranked = await rule_candidates(db, 1, NOW, "UTC")
        assert len(ranked) <= 8 and ranked[0]["kind"] in by_kind


@pytest.mark.asyncio
async def test_quiz_probe_and_momentum_from_real_grade(factory):
    async with factory() as db:
        db.add_all([concept(1), concept(2)])
        db.add(Material(id=1, user_id=1, title="教材"))
        await db.flush()
        db.add(Chapter(id=1, material_id=1, title="章节", order_index=1))
        await db.flush()
        db.add_all([ChapterQuizAttempt(user_id=1, chapter_id=1, attempt_id="quiz1",
            status="completed", submitted_at=NOW, score=40,
            grade_json={"items": [{"concept_id": 1, "verdict": "wrong", "feedback": "忽略基例"}]}),
            ChapterQuizAttempt(user_id=1, chapter_id=1, attempt_id="quiz2",
            status="completed", submitted_at=NOW, score=90,
            grade_json={"items": [{"concept_id": 2, "verdict": "correct"}]})])
        await db.flush()
        choices = await additional_rule_candidates(db, 1, NOW, "UTC")
        assert any(c["kind"] == "stuck_micro_probe" and c["payload"]["gap_excerpt"] == "忽略基例" for c in choices)
        assert any(c["kind"] == "momentum_spark" and c["payload"]["score_achieved"] == 90 for c in choices)


@pytest.mark.asyncio
async def test_conversation_focus_and_bridge_use_distinct_72h_48h_bounds(factory):
    async with factory() as db:
        db.add_all([concept(1), concept(2)])
        db.add(ChatConversation(id=1, user_id=1, title="前天的讨论", updated_at=NOW-timedelta(hours=60)))
        await db.flush()
        db.add(ConceptLink(user_id=1, concept_id=1, target_type="conversation", target_id=1))
        db.add(ConceptEdge(user_id=1, from_concept_id=1, to_concept_id=2,
                           edge_type="related_to", review_status="confirmed"))
        await db.flush()
        assert (await compute_active_focus(db, 1, NOW))["concept_ids"] == {1}
        assert not any(c["kind"] == "knowledge_bridge" for c in await additional_rule_candidates(db, 1, NOW, "UTC"))
        conversation = await db.scalar(select(ChatConversation).where(ChatConversation.user_id == 1))
        conversation.updated_at = NOW-timedelta(hours=2)
        await db.flush()
        assert any(c["kind"] == "knowledge_bridge" for c in await additional_rule_candidates(db, 1, NOW, "UTC"))


@pytest.mark.asyncio
async def test_top_five_context_is_bounded_private_and_confirmed(factory):
    async with factory() as db:
        db.add_all([concept(1), evaluation(1)])
        for uid in (1, 2):
            db.add(ChatConversation(id=uid, user_id=uid, title="对话", updated_at=NOW))
        await db.flush()
        db.add_all([ConversationSummary(user_id=1, conversation_id=1, summary="近期递归讨论",
                     confusions="终止条件", open_questions="怎么验证", updated_at=NOW),
                    ConversationSummary(user_id=2, conversation_id=2, summary="OTHER-SECRET", updated_at=NOW)])
        db.add_all([UserMemory(user_id=1, memory_key="a", memory_value="递归边界薄弱", category="weakness",
                              status="active", review_status="confirmed", updated_at=NOW),
                    UserMemory(user_id=1, memory_key="b", memory_value="UNCONFIRMED", status="active",
                               review_status="staged", updated_at=NOW),
                    UserMemory(user_id=2, memory_key="c", memory_value="OTHER-SECRET", status="active",
                               review_status="confirmed", updated_at=NOW)])
        db.add(LearningEvent(user_id=1, source="coach", event_type="coach.nudge.feedback",
            event_data={"skill_id": "learning_priority", "outcome": "dismissed", "notes": "PRIVATE-NOTES"}, timestamp=NOW))
        await db.flush()
        choices = [{"candidate_id": str(i), "payload": {"concept_id": 1}} for i in range(8)]
        context = await _enrich_proactive_context(db, 1, choices, NOW, "UTC")
        assert len(context["candidate_details"]) == 5
        assert context["candidate_details"][0]["gap_excerpt"] == "边界条件遗漏"
        assert context["conversation_summaries"][0]["summary"] == "近期递归讨论"
        assert context["memories"] == [{"category": "weakness", "memory_value": "递归边界薄弱"}]
        assert context["engagement_summary"]["learning_priority"]["dismissed"] == 1
        serialized = json.dumps(context, ensure_ascii=False)
        assert all(secret not in serialized for secret in ("OTHER-SECRET", "UNCONFIRMED", "PRIVATE-NOTES"))


@pytest.mark.asyncio
async def test_silent_preparation_no_notification_budget_and_chat_context(factory):
    async with factory() as db:
        result = CoachSkillResult(title="递归线索", body="想想基例为何必要。",
            suggested_action={"type": "open_route", "route": "/mastery"}, route="/mastery")
        silent_policy = {"channel": "silent_prep", "proactive": {
            "source": "automatic", "now": NOW.isoformat(), "window_key": "w1", "recent_nudges": []}}
        row = await create_coach_nudge(db, 1, event_id=None, skill_id="learning_priority",
                                      policy=silent_policy, result=result)
        assert row["channel"] == row["explainability"]["delivery_mode"] == "silent_prep"
        assert row["explainability"]["proactive"]["delivery_mode"] == "silent_prep"
        assert await db.scalar(select(func.count(UserNotification.id)).where(UserNotification.user_id == 1)) == 0
        assert (await preference_status(db, 1, PREFS, NOW))["today_nudges_sent"] == 0
        assert "基例" in await silent_prep_context(db, 1, now=NOW)
        assert not await silent_prep_context(db, 2, now=NOW)
        assert not await silent_prep_context(db, 1, now=NOW+timedelta(days=3))
        context = await proactive_policy_context(db, 1, NOW)
        assert policy(coach=context, payload={"concept_id": 2, "window_key": "w1"})["should_intervene"]
        # Same skill/concept remains cooled even for an internal channel.
        stored = await db.scalar(select(CoachNudge).where(CoachNudge.user_id == 1))
        stored.explainability = {**stored.explainability, "proactive": {
            **stored.explainability["proactive"], "concept_id": 1}}
        await db.flush()
        context = await proactive_policy_context(db, 1, NOW)
        assert policy(coach=context)["reason"] == "skill_concept_cooldown"


@pytest.mark.asyncio
async def test_suggest_opens_encoded_coach_prompt_and_readable_sources(factory):
    async with factory() as db:
        starter = "我想试试递归 & 基例？"
        result = CoachSkillResult(title="旧标题", body="旧正文", route="/mastery", suggested_action={},
            explainability={"sources": [{"type": "concept", "id": 1, "title": "递归", "route": "/mastery"}],
                "p2_verified_copy": {**OUTPUT, "locale": "zh-CN", "title": "基例的小问题",
                    "starter_prompt": starter, "action_label": "展开聊聊", "concept_name": "递归"}})
        row = await create_coach_nudge(db, 1, event_id=None, skill_id="learning_priority",
            policy={"channel": "agent_panel", "proactive": {
                "source": "automatic", "now": NOW.isoformat(), "recent_nudges": []}}, result=result)
        from urllib.parse import urlsplit, parse_qs
        assert row["title"] == "基例的小问题"
        assert row["suggested_action"]["type"] == "open_coach_prompt"
        assert row["suggested_action"]["starter_prompt"] == starter
        assert row["suggested_action"]["context"] == "递归"
        assert row["route"].startswith("/?ask=")
        assert parse_qs(urlsplit(row["route"]).query) == {"ask": [starter], "context": ["递归"]}
        notice = await db.scalar(select(UserNotification).where(UserNotification.user_id == 1))
        assert notice.body == "依据：递归" and "#1" not in notice.body


@pytest.mark.asyncio
async def test_unseen_silent_prep_does_not_suppress_user_facing_l3_by_duplicate_copy(factory):
    async with factory() as db:
        body = "你昨晚理清的回表和 B+ 树叶子节点有什么联系？"
        silent_result = CoachSkillResult(title="线索", body=body, suggested_action={}, route="/mastery")
        silent = await create_coach_nudge(
            db, 1, event_id=None, skill_id="learning_priority",
            policy={"channel": "silent_prep", "proactive": {
                "source": "automatic", "now": NOW.isoformat(), "recent_nudges": []}},
            result=silent_result,
        )
        assert silent is not None
        l3_policy = {"channel": "agent_panel", "proactive": {
            "source": "automatic", "now": NOW.isoformat(),
            "recent_nudges": [{"channel": "silent_prep", "body": body, "created_at": NOW.isoformat()}]}}
        visible = await create_coach_nudge(
            db, 1, event_id=None, skill_id="learning_priority",
            policy=l3_policy, result=silent_result,
        )
        assert visible is not None and visible["channel"] == "agent_panel"


@pytest.mark.asyncio
async def test_failed_ai_job_suppresses_template_but_unconfigured_fallback_survives(factory):
    async with factory() as db:
        db.add_all([concept(1), evaluation(1), evaluation(1, age=2)])
        db.add(AgentJob(id="failed", user_id=1, agent="proactive_ai", task="judge", status="failed",
            scenario="coach_proactive_judgement_v1", run_key=f"coach-p2:{NOW.date()}:{NOW.date()}:750",
            started_at=NOW, scheduled_for=NOW))
        await db.commit()
        cycle = await run_proactive_learning_cycle(db, 1, now=NOW)
        assert cycle["reason"] == "ai_judgement_failed" and cycle["nudge"] is None
        job = await db.scalar(select(AgentJob).where(AgentJob.user_id == 1))
        await db.delete(job)
        await db.flush()
        cycle = await run_proactive_learning_cycle(db, 1, now=NOW)
        assert cycle["nudge"] is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["prepare_silently", "suggest"])
async def test_prepared_runtime_persists_delivery_and_copy(factory, decision):
    async with factory() as db:
        db.add_all([concept(1), evaluation(1)])
        await db.commit()
        candidates = await rule_candidates(db, 1, NOW, "UTC")
        candidate = next(c for c in candidates if c["kind"] == "stuck_micro_probe")
        prepared = {"user_id": 1, "locale": "zh-CN", "window": f"{NOW.date()}:750",
            "candidate": candidate, "output": {"decision": decision,
                "candidate_id": candidate["candidate_id"], "message": "可以用基例检查递归。",
                "title": "检查基例", "starter_prompt": "我想试一个基例。", "action_label": "直接答一句",
                "evidence_ids": candidate["evidence_ids"], "reason": "先备课"}}
        cycle = await run_proactive_learning_cycle(db, 1, now=NOW, p2_prepared=prepared)
        silent = decision == "prepare_silently"
        assert (cycle["nudge"]["channel"] == "silent_prep") == silent
        assert cycle["nudge"]["explainability"]["sources"][0]["title"] == "概念1"
        assert cycle["nudge"]["explainability"]["proactive"]["candidate_kind"] == "stuck_micro_probe"
        assert await db.scalar(select(func.count(UserNotification.id)).where(UserNotification.user_id == 1)) == int(not silent)
        assert (await preference_status(db, 1, PREFS, NOW))["today_nudges_sent"] == int(not silent)
        if not silent:
            assert cycle["nudge"]["suggested_action"]["type"] == "open_coach_prompt"
            assert cycle["nudge"]["title"] == "检查基例"


@pytest.mark.asyncio
async def test_only_shown_expiry_soft_cools_without_negative_counters(factory):
    async with factory() as db:
        for i, (status, channel) in enumerate([
            ("shown", "agent_panel"), ("pending", "agent_panel"), ("started", "agent_panel"),
            ("shown", "silent_prep"), ("shown", "agent_panel"),
        ]):
            db.add(CoachNudge(id=f"n{i}", user_id=1, skill_id="learning_priority", channel=channel,
                priority="low", title="线索", body="正文", status=status, created_at=NOW-timedelta(days=1),
                expires_at=NOW-timedelta(hours=1), explainability={
                    "proactive": {"candidate_kind": "stuck_micro_probe", "concept_id": i+10}}))
        await db.flush()
        assert await expire_due_coach_nudges(db, 1, now=NOW) == 5
        assert await expire_due_coach_nudges(db, 1, now=NOW) == 0
        events = (await db.scalars(select(LearningEvent).where(LearningEvent.user_id == 1,
            LearningEvent.event_type == CanonicalEventType.COACH_NUDGE_EXPIRED))).all()
        assert sum(e.event_data["outcome"] == "ignored_after_shown" for e in events) == 2
        for event in events:
            ignored = event.event_data["outcome"] == "ignored_after_shown"
            assert event.event_data["attribution"]["method"] == (
                "shown_window_expired" if ignored else "time_window_expired")
        stat = await db.scalar(select(CoachSkillStats).where(CoachSkillStats.user_id == 1))
        assert stat.lifetime_score == pytest.approx(-.7)
        assert stat.dismissed_count == stat.too_disruptive_count == 0
        assert stat.last_negative_at is not None
        context = await proactive_policy_context(db, 1, NOW)
        assert context["ignored_after_shown_by_kind"] == {"stuck_micro_probe": 2}
        assert context["ignored_after_shown_by_skill"] == {"learning_priority": 2}
        decision = policy(coach=context)
        assert decision["should_intervene"] and decision["channel"] == "silent_prep"
        assert "auto_downgraded_to_silent_prep" in decision["evidence"]
        assert (await proactive_policy_context(db, 2, NOW))["ignored_after_shown_by_kind"] == {}


def test_downgrade_is_gradual_internal_and_not_plan_or_urgent():
    coach = {"ignored_after_shown_by_kind": {"stuck_micro_probe": 1}}
    assert policy(coach=coach)["channel"] != "silent_prep"
    coach["ignored_after_shown_by_kind"]["stuck_micro_probe"] = 2
    coach.update(today_proactive_count=3, last_nudge_at=NOW.isoformat())
    assert policy(coach=coach)["channel"] == "silent_prep"
    assert policy(coach=coach)["should_intervene"]
    assert policy(coach=coach, severity="critical")["channel"] != "silent_prep"
    assert policy(coach=coach, skill="planning_rescue")["channel"] != "silent_prep"
    assert policy(payload={"delivery_mode": "silent_prep"})["channel"] == "silent_prep"


def test_long_prompt_link_fits_existing_schema_without_broken_encoding():
    from urllib.parse import urlsplit, parse_qs
    route, excerpt = _coach_prompt_route("我想了解递归的边界条件。" * 20, "递归与归纳法的对应关系")
    assert len(route) <= 200
    query = parse_qs(urlsplit(route).query)
    assert query["ask"] == [excerpt]
    assert "\ufffd" not in query["ask"][0]


@pytest.mark.asyncio
async def test_worker_silent_job_completed_but_not_counted_as_interruption(factory, monkeypatch):
    from app.services import coach_proactive_judgement as judgement
    from app.services import agent_runtime_worker as runtime

    async def no_model(*args, **kwargs):
        return None

    async def silent_cycle(*args, **kwargs):
        return {"nudge": {"id": "silent", "channel": "silent_prep", "skill_id": "learning_priority"},
                "reason": "high_value_learning_candidate"}

    monkeypatch.setattr(judgement, "prepare_proactive_judgement", no_model)
    monkeypatch.setattr(runtime, "run_proactive_learning_cycle", silent_cycle)
    worker = runtime.AgentRuntimeWorker(factory, poll_interval_seconds=30)
    totals = await worker.run_once(now=NOW)
    assert totals["nudges_created"] == 0
    async with factory() as db:
        job = await db.scalar(select(AgentJob).where(AgentJob.user_id == 1))
        assert job.status == "completed"
        assert job.summary == "已在后台静默备课，不主动打扰"
        assert job.result["delivery_mode"] == "silent_prep"
