"""Regression tests for Report C: recent_missed_concepts and strict concept-aligned retests."""
from __future__ import annotations

from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from test_external_connector_migration import (  # noqa: F401
    isolated_database_url,
    migrated_database,
    migrated_database_url,
)
from test_first_party_outcome_loop import BASE, Site, clock, submission  # noqa: F401

from app.database import get_db
from app.main import app
from app.models.concept import Concept, ConceptLink
from app.models.goal import Goal, Task
from app.models.learner_model import LearnerEvidence, UserConceptState
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.outcome import OutcomeRetest
from app.models.user import User
from app.services.chapter_mastery_service import get_chapter_masteries
from app.services.outcome_service import batch_live_retest_question_ids
from app.utils.utc import utc_now_db

import httpx

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def local_site(migrated_database, monkeypatch):
    sessions = async_sessionmaker(migrated_database, expire_on_commit=False)

    async def isolated_db():
        async with sessions() as db:
            try:
                yield db
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    monkeypatch.setitem(app.dependency_overrides, get_db, isolated_db)
    async with sessions.begin() as db:
        db.add(
            User(
                id=1,
                username="report-c-user",
                email="report-c@example.test",
                hashed_password="synthetic-hash",
                is_active=True,
            )
        )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://maieutor.test",
    ) as client:
        yield Site(client, sessions)


async def test_recent_missed_concepts_tracks_fail_pass_and_retract_without_due_pollution(local_site):
    now = utc_now_db()
    async with local_site.sessions.begin() as db:
        mat = Material(user_id=1, title="RAG 入门样题", content="样题正文")
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title="召回与排序", content="正文", order_index=1)
        db.add(ch)
        await db.flush()
        concept = Concept(
            user_id=1,
            name="召回与重排边界",
            name_normalized="召回与重排边界",
            review_status="confirmed",
        )
        db.add(concept)
        await db.flush()
        db.add(ConceptLink(user_id=1, concept_id=concept.id, target_type="chapter", target_id=ch.id))

        fail_event = LearningEvent(
            user_id=1,
            event_type="outcome.objective_assessed",
            source="outcome_attempt_service",
            event_data={"score": 0},
            timestamp=now - timedelta(days=3),
        )
        db.add(fail_event)
        await db.flush()
        db.add(
            LearnerEvidence(
                user_id=1,
                concept_id=concept.id,
                source_event_id=fail_event.id,
                evidence_category="direct",
                evidence_type="answer",
                score=0.0,
                reliability=0.8,
                source_type="outcome",
                observed_at=now - timedelta(days=3),
                model_version="learner-v1",
            )
        )
        # Even if a concept state is overdue (attention="due"), recent_missed_concepts
        # must reflect the latest active direct evidence score, not due status.
        db.add(
            UserConceptState(
                user_id=1,
                concept_id=concept.id,
                mastery_estimate=25.0,
                confidence=0.6,
                forgetting_risk=0.85,
                next_review_at=now - timedelta(days=1),
                model_version="learner-v1",
            )
        )
        chapter_id = ch.id
        concept_id = concept.id

    # Step 1: initial wrong answer -> estimate is None, observed=1/1, recent_missed_concepts=1
    async with local_site.sessions() as db:
        proj = (await get_chapter_masteries(db, 1, [chapter_id]))[chapter_id]
        assert proj["estimate"] is None
        assert proj["observed_concepts"] == 1
        assert proj["total_concepts"] == 1
        assert proj["recent_missed_concepts"] == 1

    # Step 2: later passing answer on a different question -> recent_missed_concepts drops to 0
    async with local_site.sessions.begin() as db:
        pass_event = LearningEvent(
            user_id=1,
            event_type="outcome.objective_assessed",
            source="outcome_attempt_service",
            event_data={"score": 100},
            timestamp=now - timedelta(days=1),
        )
        db.add(pass_event)
        await db.flush()
        pass_event_id = pass_event.id
        db.add(
            LearnerEvidence(
                user_id=1,
                concept_id=concept_id,
                source_event_id=pass_event_id,
                evidence_category="direct",
                evidence_type="answer",
                score=1.0,
                reliability=0.8,
                source_type="outcome",
                observed_at=now - timedelta(days=1),
                model_version="learner-v1",
            )
        )

    async with local_site.sessions() as db:
        proj = (await get_chapter_masteries(db, 1, [chapter_id]))[chapter_id]
        assert proj["observed_concepts"] == 1
        assert proj["recent_missed_concepts"] == 0

    # Step 3: retract the passing event -> reverts cleanly to recent_missed_concepts=1
    async with local_site.sessions.begin() as db:
        ev = await db.scalar(select(LearningEvent).where(LearningEvent.id == pass_event_id))
        ev.event_data = {"score": 100, "retracted": True}

    async with local_site.sessions() as db:
        proj = (await get_chapter_masteries(db, 1, [chapter_id]))[chapter_id]
        assert proj["observed_concepts"] == 1
        assert proj["recent_missed_concepts"] == 1


async def test_unmapped_csv_questions_do_not_auto_bind_unrelated_retest(local_site, clock):  # noqa: F811
    async with local_site.sessions.begin() as db:
        goal = Goal(user_id=1, title="RAG 实践", status="active")
        db.add(goal)
        await db.flush()
        task = Task(goal_id=goal.id, title="召回排查", task_type="practice", status="pending")
        db.add(task)
        await db.flush()
        task_id = task.id

    csv_text = (
        "题目,参考答案\n"
        "正确文档缺席，先查哪个环节,召回\n"
        "两个 768 维向量拼接有多少维,1536\n"
    )
    imported = await local_site.request("POST", f"{BASE}/tasks/{task_id}/question-bank", json={"csv_text": csv_text})
    assert imported.status_code == 200 and imported.json()["added"] == 2

    listing = await local_site.request("GET", f"{BASE}/tasks/{task_id}/questions")
    assert listing.status_code == 200
    questions = listing.json()["questions"]
    assert len(questions) == 2
    q1 = next(q for q in questions if "正确文档缺席" in q["question_text"])
    q2 = next(q for q in questions if "768" in q["question_text"])

    # Fail Q1 (no confirmed concepts mapped).
    first = await local_site.request("POST", f"{BASE}/tasks/{task_id}/attempts", json=submission(q1, answer="重排"))
    assert first.status_code == 200
    assert first.json()["passed"] is False
    eval_id = first.json()["evaluation_id"]

    # Schedule remediation: Q2 has no shared confirmed concept with Q1, so it must NOT
    # be auto-bound as Q1's concept-targeted retest.
    remediated = await local_site.request("POST", f"{BASE}/evaluations/{eval_id}/remediate", json={})
    assert remediated.status_code == 200
    retest = remediated.json()["retest"]
    assert retest["status"] == "needs_question"
    assert retest["question_id"] is None
    assert retest["source_ref"].get("concept_alignment") == "unmapped"

    async with local_site.sessions() as db:
        row = await db.scalar(select(OutcomeRetest).where(OutcomeRetest.id == retest["id"]))
        assert await batch_live_retest_question_ids(db, [row]) == set()

    # Q2 still works for regular answer-key practice without closing Q1's retest!
    second = await local_site.request("POST", f"{BASE}/tasks/{task_id}/attempts", json=submission(q2, answer="1536"))
    assert second.status_code == 200
    assert second.json()["passed"] is True and second.json()["score"] == 100

    retests = await local_site.request("GET", f"{BASE}/retests")
    current_retest = next(item for item in retests.json()["retests"] if item["id"] == retest["id"])
    assert current_retest["status"] == "needs_question"
