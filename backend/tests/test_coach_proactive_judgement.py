"""Step 10: bounded proactive judgement, tenant-scoped rules and budgets.

No external model is contacted: model outputs are deterministic scripted stubs.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models
from app.database import Base
from app.models.agent import AgentJob
from app.models.coach import CoachPreference, CoachNudge
from app.models.notification import UserNotification
from app.services.coach_action_service import create_coach_nudge
from app.services.coach_skills.base import CoachSkillResult
from app.models.goal import Goal, Task
from app.models.material import Material, Chapter
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.concept import Concept, ConceptSourceEvidence
from app.models.learner_model import UserConceptState
from app.models.learning_event import LearningEvent
from app.models.understanding import BehavioralHypothesis
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.services.coach_proactive_judgement import (
    additional_rule_candidates, prepare_proactive_judgement,
    validate_proactive_judgement,
)
from app.services.agent_budget_service import get_agent_kernel_daily_budget

NOW = datetime(2026, 11, 13, 12, 45)
ONE = {
    "candidate_id": "review_debt", "kind": "review_debt", "event_type": "review.debt_high",
    "summary": "六项复习到期", "evidence_ids": ["review_due_count:6"],
    "payload": {"due_review_count": 6}, "supports_plan": False,
}


@pytest.fixture
def output():
    return {
        "decision": "suggest", "candidate_id": "review_debt",
        "message": "今天有六项到期复习，要先回忆一遍吗？",
        "evidence_ids": ["review_due_count:6"], "reason": "有确切的待复习记录",
    }


def test_strict_json_accepts_verified_copy(output):
    assert validate_proactive_judgement(json.dumps(output), [ONE], "zh-CN") == output
    assert validate_proactive_judgement(
        {"decision": "none", "candidate_id": "", "message": "",
         "evidence_ids": [], "reason": "今天不打扰"}, [ONE], "zh-CN"
    )["decision"] == "none"


@pytest.mark.parametrize("change", [
    {"decision": "write_plan"},
    {"candidate_id": "made-up"},
    {"evidence_ids": ["evaluation:999"]},
    {"message": "字" * 121},
    {"message": "你不学我就不理你了。"},
    {"decision": "propose_plan"},
    {"reason": ""},
    {"extra": "untrusted"},
    {"evidence_ids": []},
])
def test_strict_json_fails_closed(output, change):
    with pytest.raises((ValueError, TypeError)):
        validate_proactive_judgement({**output, **change}, [ONE], "zh-CN")


def test_english_length_boundary(output):
    value = {**output, "message": "x" * 240}
    assert validate_proactive_judgement(value, [ONE], "en-US")
    with pytest.raises(ValueError):
        validate_proactive_judgement({**value, "message": "x" * 241}, [ONE], "en-US")


@pytest_asyncio.fixture
async def factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'p2.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as db:
        db.add_all([
            User(id=i, username=f"p2-{i}", email=f"p2-{i}@example.test",
                 hashed_password="hash") for i in (1, 2)
        ])
        db.add(CoachPreference(user_id=1, enabled=True, proactivity_level="medium",
                               proactive_enabled=True, ai_judgement_enabled=True,
                               time_zone="UTC"))
        db.add(CoachPreference(user_id=2, enabled=True, proactivity_level="medium",
                               proactive_enabled=True, ai_judgement_enabled=True,
                               time_zone="UTC"))
        await db.commit()
    yield session_factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_rule_plan_lag_and_user_isolation(factory):
    async with factory() as db:
        db.add_all([
            Goal(id=1, user_id=1, title="Agent", status="active"),
            Goal(id=2, user_id=2, title="Other", status="active"),
        ])
        await db.flush()
        db.add_all([
            Task(goal_id=1, title=f"task-{i}", planned_date=NOW.date(),
                 status="completed" if i == 0 else "pending")
            for i in range(4)
        ])
        db.add(Task(goal_id=2, title="private", planned_date=NOW.date(), status="pending"))
        await db.commit()
        own = await additional_rule_candidates(db, 1, NOW, "UTC")
        other = await additional_rule_candidates(db, 2, NOW, "UTC")
    assert any(c["kind"] == "plan_lag" and c["candidate_id"] == "plan_lag:1" for c in own)
    assert all(not any(str(e) == "task:5" for e in c["evidence_ids"]) for c in own)
    assert any(c["candidate_id"] == "plan_lag:2" for c in other)


@pytest.mark.asyncio
async def test_new_rule_requires_prospective_test_and_real_owner_evidence(factory):
    verified = {
        "experience_rule": {"core": {"id": "quote-1", "version": "v1", "quote": "先画图"}},
        "prospective_test": {"scope": [{"field": "task_type", "op": "eq", "value": "practice"}],
                             "outcome": {"field": "actual_minutes", "op": "le", "value": 20}},
    }
    async with factory() as db:
        # The learner may have learned a useful rule without setting a Goal.
        db.add_all([
            BehavioralHypothesis(id="no_test", user_id=1, fingerprint="no_test",
                                 statement="未验证观察", details={"experience_rule": verified["experience_rule"]},
                                 discovery_cutoff=NOW, created_at=NOW),
            BehavioralHypothesis(id="real_rule", user_id=1, fingerprint="real_rule",
                                 statement="先画图后练习", details=verified,
                                 discovery_cutoff=NOW, created_at=NOW),
            BehavioralHypothesis(id="foreign_rule", user_id=2, fingerprint="foreign_rule",
                                 statement="别人规则", details=verified,
                                 discovery_cutoff=NOW, created_at=NOW),
        ])
        await db.commit()
        results = await additional_rule_candidates(db, 1, NOW, "UTC")
    assert len([r for r in results if r["kind"] == "new_rule"]) == 1
    assert "new_rule:real_rule" in [r["candidate_id"] for r in results]
    assert "别人规则" not in str(results)


@pytest.mark.asyncio
async def test_same_concept_failed_twice_requires_confirmed_owner_concept(factory):
    async with factory() as db:
        db.add(Goal(id=1, user_id=1, title='Agent', status='active'))
        db.add_all([
            Concept(id=101, user_id=1, name='Tool Calling', name_normalized='tool calling', review_status='confirmed'),
            Concept(id=102, user_id=2, name='Private', name_normalized='private', review_status='confirmed'),
            Concept(id=103, user_id=1, name='Mastered', name_normalized='mastered', review_status='confirmed'),
        ])
        await db.flush()
        db.add_all([
            OutputEvaluation(user_id=1, attempt_id=f'at-{i}', passed=False,
                concept_results=[{'concept_id': 101, 'verdict': 'wrong'},
                                 {'concept_id': 102, 'verdict': 'missing'},
                                 {'concept_id': 103, 'verdict': 'covered'}], created_at=NOW)
            for i in (1, 2)
        ])
        await db.commit()
        results = await additional_rule_candidates(db, 1, NOW, 'UTC')
    assert 'repeated_stuck:101' in [c['candidate_id'] for c in results]
    assert 'repeated_stuck:102' not in [c['candidate_id'] for c in results]
    # A covered concept must not be mislabeled as repeatedly failed just
    # because the evaluation's overall passed flag is False.
    assert 'repeated_stuck:103' not in [c['candidate_id'] for c in results]


@pytest.mark.asyncio
async def test_two_real_chapter_quiz_attempts_count_weak_concepts_once(factory):
    async with factory() as db:
        db.add(Material(id=55, user_id=1, title='Quiz material'))
        db.add(Chapter(id=66, material_id=55, title='Questions'))
        db.add(Goal(id=1, user_id=1, title='Learn', status='active'))
        db.add_all([
            Concept(id=121, user_id=1, name='Weak', name_normalized='weak', review_status='confirmed'),
            Concept(id=122, user_id=1, name='Covered', name_normalized='covered', review_status='confirmed'),
        ])
        await db.flush()
        for index in (1, 2):
            db.add(ChapterQuizAttempt(
                user_id=1, chapter_id=66, attempt_id=f'quiz-{index}', status='completed',
                submitted_at=NOW - timedelta(days=index), grade_json={'items': [
                    {'concept_id': 121, 'verdict': 'partial', 'score': 55},
                    {'concept_id': 121, 'verdict': 'wrong', 'score': 0},
                    {'concept_id': 122, 'verdict': 'correct', 'score': 100},
                ]},
            ))
        await db.commit()
        result = await additional_rule_candidates(db, 1, NOW, 'UTC')
    assert any(item['candidate_id'] == 'repeated_stuck:121'
               and len(item['evidence_ids']) == 2
               and all(x.startswith('chapter_quiz:') for x in item['evidence_ids']) for item in result)
    assert not any(item['candidate_id'] == 'repeated_stuck:122' for item in result)


@pytest.mark.asyncio
async def test_inactivity_requires_real_prior_study_and_active_goal(factory):
    async with factory() as db:
        db.add(Goal(id=1, user_id=1, title='Agent', status='active'))
        db.add(LearningEvent(user_id=1, event_type='study_end', event_category='study',
                             timestamp=NOW - timedelta(days=4)))
        await db.commit()
        results = await additional_rule_candidates(db, 1, NOW, 'UTC')
        other = await additional_rule_candidates(db, 2, NOW, 'UTC')
    assert any(c['candidate_id'] == 'learning_return' for c in results)
    assert not any(c['candidate_id'] == 'learning_return' for c in other)


@pytest.mark.asyncio
async def test_near_deadline_requires_confirmed_source_and_low_mastery(factory):
    async with factory() as db:
        db.add(Material(id=42, user_id=1, title='Agent notes'))
        db.add(Goal(id=1, user_id=1, title='Agent', material_id=42,
                    status='active', target_level='熟练', deadline=NOW.date() + timedelta(days=3)))
        db.add(Concept(id=111, user_id=1, name='RAG', name_normalized='rag', review_status='confirmed'))
        await db.flush()
        db.add(UserConceptState(user_id=1, concept_id=111, mastery_estimate=28,
                                confidence=.7, model_version='v1'))
        db.add(ConceptSourceEvidence(user_id=1, concept_id=111, source_type='material',
            source_id=42, excerpt='RAG检索', review_status='confirmed'))
        await db.commit()
        results = await additional_rule_candidates(db, 1, NOW, 'UTC')
        assert 'goal_near:1' in [c['candidate_id'] for c in results]
        state = await db.get(UserConceptState, (1, 111))
        state.mastery_estimate = 95
        await db.flush()
        after = await additional_rule_candidates(db, 1, NOW, 'UTC')
    assert 'goal_near:1' not in [c['candidate_id'] for c in after]


@pytest.mark.asyncio
async def test_verified_copy_and_notification_are_one_transaction(factory):
    """P4 must never create an orphan notification or write a plan."""
    copied = '今天有六项到期复习，先做两道回忆题吗？'
    result = CoachSkillResult(
        title='review', body='deterministic fallback',
        suggested_action={'type': 'navigate', 'label': '去复习', 'route': '/review'},
        route='/review', explainability={
            'p2_verified_copy': {'message': copied, 'locale': 'zh-CN',
                                 'decision': 'suggest', 'evidence_ids': ['review_due_count:6']},
        },
    )
    policy = {'should_intervene': True, 'channel': 'agent_panel', 'priority': 'medium',
              'proactive': {'source': 'agent_runtime', 'window_key': 'midday',
                            'now': NOW.isoformat(), 'recent_nudges': []}}
    async with factory() as db:
        created = await create_coach_nudge(db, 1, event_id=None,
                                           skill_id='learning_priority', policy=policy, result=result)
        assert created is not None and created['body'] == copied
        assert created['route'] == '/review'
        await db.commit()
        nudge = await db.scalar(sa.select(CoachNudge).where(CoachNudge.user_id == 1))
        notice = await db.scalar(sa.select(UserNotification).where(UserNotification.user_id == 1))
        assert notice is not None and nudge is not None
        assert notice.source_type == 'coach_nudge' and notice.source_id == nudge.id
        assert notice.dedupe_key == f'coach:{nudge.id}'
        assert '6 条到期复习' in notice.body
        assert (await db.scalars(sa.select(UserNotification).where(UserNotification.user_id == 2))).all() == []
    async with factory() as db:
        result2 = CoachSkillResult(title='rollback', body='fallback',
            suggested_action={'type': 'navigate', 'route': '/today'}, route='/today')
        await create_coach_nudge(db, 1, event_id=None, skill_id='review_debt',
                                 policy={'should_intervene': True}, result=result2)
        await db.rollback()
        assert [row.id for row in (await db.scalars(sa.select(CoachNudge))).all()] == [nudge.id]
        assert [row.id for row in (await db.scalars(sa.select(UserNotification))).all()] == [notice.id]


@pytest.mark.asyncio
async def test_no_candidates_does_not_reserve_or_create_provider(factory, monkeypatch):
    from app.services import coach_proactive_judgement as p2
    from app.ai.factory import AIProviderFactory

    async def schedule(*_args):
        return {"current": {"id": "w1", "kinds": ["midday"]}, "next": NOW + timedelta(hours=1)}
    async def false(*_args):
        return False
    async def empty(*_args):
        return []
    async def forbidden(**_kwargs):
        raise AssertionError("no candidate may call a model")

    monkeypatch.setattr(p2, "schedule_context", schedule)
    monkeypatch.setattr(p2, "window_already_evaluated", false)
    monkeypatch.setattr(p2, "rule_candidates", empty)
    monkeypatch.setattr(AIProviderFactory, "create_provider", forbidden)
    assert await prepare_proactive_judgement(factory, 1, NOW) is None
    async with factory() as db:
        assert (await db.scalars(sa.select(AgentJob))).all() == []


@pytest.mark.asyncio
async def test_quiet_and_zero_model_do_not_reserve(factory, monkeypatch):
    from app.services import coach_proactive_judgement as p2
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("quiet or no-AI should not reach pre-screen")
    monkeypatch.setattr(p2, "rule_candidates", forbidden)
    async with factory() as db:
        pref = await db.scalar(sa.select(CoachPreference).where(CoachPreference.user_id == 1))
        pref.ai_judgement_enabled = False
        await db.commit()
    assert await prepare_proactive_judgement(factory, 1, NOW) is None
    async with factory() as db:
        pref = await db.scalar(sa.select(CoachPreference).where(CoachPreference.user_id == 1))
        pref.proactive_enabled = False
        pref.ai_judgement_enabled = True
        pref.proactivity_level = "quiet"
        await db.commit()
    assert await prepare_proactive_judgement(factory, 1, NOW) is None


@pytest.mark.asyncio
async def test_scripted_model_calls_are_bounded_and_persistently_counted(factory, monkeypatch, output):
    from app.services import coach_proactive_judgement as p2
    from app.ai.factory import AIProviderFactory
    from app.services import coach_persona_service as persona
    from app import i18n

    calls: list[str] = []

    async def schedule(_db, _user, _prefs, now):
        return {"current": {"id": f"slot-{now.minute}", "kinds": ["midday"]},
                "next": now + timedelta(minutes=30)}
    async def false(*_args):
        return False
    async def candidates(*_args):
        return [ONE]
    async def provide(**_kwargs):
        class Provider:
            max_output_tokens = 2048
            async def chat(self, messages, **_kwargs):
                calls.append(messages[0]["content"])
                return json.dumps(output, ensure_ascii=False)
        return Provider()
    async def persona_prompt(*_args, **_kwargs):
        return "style"
    async def locale(*_args):
        return "zh-CN"

    monkeypatch.setattr(p2, "schedule_context", schedule)
    monkeypatch.setattr(p2, "window_already_evaluated", false)
    monkeypatch.setattr(p2, "rule_candidates", candidates)
    monkeypatch.setattr(AIProviderFactory, "create_provider", provide)
    monkeypatch.setattr(persona, "build_coach_persona_prompt", persona_prompt)
    monkeypatch.setattr(i18n, "user_locale", locale)

    async with factory() as db:
        db.add(LearningEvent(user_id=1, source='coach', event_type='coach.nudge.feedback',
            event_data={'outcome': 'irrelevant', 'notes': 'private details must not be sent'},
            timestamp=NOW))
        await db.commit()
    for minute in range(5):
        decision = await prepare_proactive_judgement(factory, 1, NOW.replace(minute=minute))
        if minute < 4:
            assert decision is not None
            assert decision["output"]["candidate_id"] == "review_debt"
        else:
            assert decision is None
    assert len(calls) == 4
    assert all('"outcome": "irrelevant"' in call for call in calls)
    assert all('private details must not be sent' not in call for call in calls)
    async with factory() as db:
        owned = (await db.scalars(sa.select(AgentJob).where(AgentJob.user_id == 1))).all()
        assert len(owned) == 4
        assert all(row.status == "completed" for row in owned)
        budget = await get_agent_kernel_daily_budget(
            db, 1, model_call_limit=7, estimated_token_limit=32000, now=NOW,
        )
        assert budget["model_calls"] == 4 and budget["remaining_model_calls"] == 3
        assert (await db.scalars(sa.select(AgentJob).where(AgentJob.user_id == 2))).all() == []


@pytest.mark.asyncio
async def test_bad_model_json_falls_back_and_still_spends_one_call(factory, monkeypatch):
    from app.services import coach_proactive_judgement as p2
    from app.ai.factory import AIProviderFactory
    from app.services import coach_persona_service as persona
    from app import i18n

    async def schedule(_db, _user, _prefs, _now):
        return {"current": {"id": "fixed", "kinds": ["midday"]}, "next": NOW + timedelta(hours=1)}
    async def false(*_args):
        return False
    async def candidates(*_args):
        return [ONE]
    async def provide(**_kwargs):
        class Provider:
            max_output_tokens = 400
            async def chat(self, *_args, **_kwargs):
                return '{"decision":"invent_a_plan"}'
        return Provider()
    async def text(*_args, **_kwargs):
        return "style"

    monkeypatch.setattr(p2, "schedule_context", schedule)
    monkeypatch.setattr(p2, "window_already_evaluated", false)
    monkeypatch.setattr(p2, "rule_candidates", candidates)
    monkeypatch.setattr(AIProviderFactory, "create_provider", provide)
    monkeypatch.setattr(persona, "build_coach_persona_prompt", text)
    monkeypatch.setattr(i18n, "user_locale", text)
    assert await prepare_proactive_judgement(factory, 1, NOW) is None
    assert await prepare_proactive_judgement(factory, 1, NOW) is None
    async with factory() as db:
        jobs = (await db.scalars(sa.select(AgentJob).where(AgentJob.user_id == 1))).all()
    assert len(jobs) == 1 and jobs[0].status == "failed"


@pytest.mark.asyncio
async def test_seven_local_days_scripted_model_cap_and_no_candidate_days(factory, monkeypatch, output):
    """Seven-day prescreen simulation: no candidates means zero paid attempts.

    This checks P2's model attempts, not the independent P3 nudge count/cooldown,
    which are covered by the established coach proactivity regression suite.
    """
    from app.services import coach_proactive_judgement as p2
    from app.ai.factory import AIProviderFactory
    from app.services import coach_persona_service as persona
    from app import i18n

    calls = []
    async def schedule(_db, _uid, _prefs, now):
        return {'current': {'id': f'window-{now.minute}', 'kinds': ['midday']},
                'next': now + timedelta(minutes=30)}
    async def no_prior(*_args):
        return False
    async def prescreen(_db, _uid, now, _zone):
        return [] if (now.date() - NOW.date()).days in {1, 4} else [ONE]
    async def provider(**_kwargs):
        class Scripted:
            max_output_tokens = 400
            async def chat(self, messages, **_kwargs):
                calls.append(messages[0]['content'])
                return json.dumps(output, ensure_ascii=False)
        return Scripted()
    async def short_persona(*_args, **_kwargs):
        return 'coach persona'
    async def locale(*_args):
        return 'zh-CN'

    monkeypatch.setattr(p2, 'schedule_context', schedule)
    monkeypatch.setattr(p2, 'window_already_evaluated', no_prior)
    monkeypatch.setattr(p2, 'rule_candidates', prescreen)
    monkeypatch.setattr(AIProviderFactory, 'create_provider', provider)
    monkeypatch.setattr(persona, 'build_coach_persona_prompt', short_persona)
    monkeypatch.setattr(i18n, 'user_locale', locale)

    for day_offset in range(7):
        before = len(calls)
        for minute in range(5):
            day_now = (NOW + timedelta(days=day_offset)).replace(minute=minute)
            decision = await prepare_proactive_judgement(factory, 1, day_now)
            if day_offset in {1, 4} or minute == 4:
                assert decision is None
            else:
                assert decision is not None
        assert len(calls) - before == (0 if day_offset in {1, 4} else 4)
    async with factory() as db:
        jobs = (await db.scalars(sa.select(AgentJob).where(AgentJob.user_id == 1))).all()
    assert len(jobs) == 20 and len(calls) == 20
