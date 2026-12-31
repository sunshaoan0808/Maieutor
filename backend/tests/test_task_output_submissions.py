"""Submission contracts use A02's real SQLite routes, fake model and transaction checks."""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import func, null, select

import test_a02_evaluation_attempts as a02
from app.models.goal import Task
from app.models.learner_model import LearnerEvidence
from app.models.learning_event import LearningEvent
from app.models.material import Material
from app.models.outcome import GoalOutcomePolicy, OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.question import ReviewSchedule
from app.models.session import StudySession
from app.models.sync import SyncReceipt
from app.routers import goals, learning_outcomes, study_sessions

pytestmark = pytest.mark.asyncio
BASE = "/api/learning/output-submissions"


@pytest_asyncio.fixture
async def site():
    ctx = a02.EvaluationAttemptTests()
    await ctx.asyncSetUp()
    try:
        ctx.app.include_router(goals.router, prefix="/api/goals")
        ctx.app.include_router(learning_outcomes.router, prefix="/api/learning")
        ctx.app.include_router(study_sessions.router, prefix="/api/study-sessions")
        yield ctx
    finally:
        await ctx.asyncTearDown()


async def summary(site):
    created = await site.client.post(f"/api/goals/{site.goal}/tasks", json={
        "title": "Vector", "task_type": "summarize", "chapter_id": site.chapter,
    })
    assert created.status_code == 200, created.text
    tid = created.json()["id"]
    task = (await site.client.get(f"/api/goals/tasks/{tid}")).json()
    assert task["output_policy"] == "submit"
    return {"task_id": tid, "output_text": "  magnitude\nand direction.  ", "task_version": task["sync_version"],
            "attempt_id": str(uuid4()), "expected_policy": "submit"}


async def with_session(site):
    body = await summary(site)
    started = (await site.client.post("/api/study-sessions/start", json={"task_id": body["task_id"]})).json()
    return {**body, "study_session_id": started["id"], "task_version": started["task"]["sync_version"]}


def feedback(body):
    return f"{BASE}/{body['attempt_id']}/feedback"


async def latest(site, body):
    response = await site.client.get("/api/learning/evaluations", params={"task_id": body["task_id"], "output_only": True})
    assert response.status_code == 200
    return response.json()["evaluations"][0]


@pytest.mark.parametrize("score", [0, 79, 80, 100])
async def test_durable_submission_and_advisory_feedback_are_separate(site, score):
    body = await with_session(site)
    first, replay = await asyncio.gather(*(site.client.post(BASE, json=body) for _ in range(2)))
    assert first.status_code == replay.status_code == 200, first.text
    assert first.json() == replay.json() and site.calls == 0
    saved = first.json()
    assert saved["task_completed_now"] and saved["task"]["status"] == "completed"
    assert saved["score"] is saved["passed"] is saved["verdict"] is None
    assert saved["feedback_status"] == "unscored" and saved["next_step"]["review_at"]
    assert (await latest(site, body))["output_text"] == body["output_text"]
    async with site.factory() as db:
        session = await db.get(StudySession, body["study_session_id"])
        assert session.end_reason == "evaluated" and session.ended_at
        ended = session.ended_at
        assert (await db.scalar(select(OutputEvaluation))).score is None
        assert body["output_text"] not in (await db.scalar(select(SyncReceipt))).response_body
    assert (await site.client.post(BASE, json={**body, "output_text": "changed"})).status_code == 409
    site.response["score"] = score
    result = await site.client.post(feedback(body))
    assert result.status_code == 200, result.text
    assert result.json()["score"] == score and result.json()["passed"] is None
    assert result.json()["concepts"][0]["name"] == "Vector"
    assert (await site.client.post(feedback(body))).json() == result.json()
    assert (await site.client.post(BASE, json=body)).json() == result.json()
    assert site.calls == 1
    progress = (await site.client.get("/api/learning/progress-engine?include_non_textbook=true")).json()
    assert progress["materials"][0]["output_quality"] is None
    assert await site.count(Task) == 2 and await site.count(OutcomeRetest) == 0
    assert await site.count(OutputEvaluation) == await site.count(ReviewSchedule) == await site.count(SyncReceipt) == 1
    assert await site.count(LearnerEvidence) == 0
    async with site.factory() as db:
        assert (await db.get(StudySession, body["study_session_id"])).ended_at == ended
        assert await db.scalar(select(func.count(LearningEvent.id)).where(LearningEvent.event_type == "task.completed")) == 1
        assert (await db.get(Task, body["task_id"])).sync_version == saved["task"]["sync_version"]


async def test_invalid_submission_and_receipt_failure_roll_back_every_write(site):
    body = await with_session(site)
    for change, status in [({"output_text": " \t"}, 422), ({"output_text": "a" * 5001}, 422),
                           ({"rubric": "a" * 1001}, 422), ({"task_version": 1}, 409),
                           ({"attempt_id": None}, 422), ({"task_version": None}, 422),
                           ({"study_session_id": 1000}, 404), ({"expected_policy": "manual"}, 409)]:
        response = await site.client.post(BASE, json={**body, **change})
        assert response.status_code == status, response.text
    with patch("app.services.output_submission.complete_idempotent_operation", side_effect=RuntimeError("receipt")):
        with pytest.raises(RuntimeError, match="receipt"):
            await site.client.post(BASE, json=body)
    for model in (OutputEvaluation, SyncReceipt, ReviewSchedule):
        assert await site.count(model) == 0
    async with site.factory() as db:
        assert (await db.get(StudySession, body["study_session_id"])).ended_at is None
        assert (await db.get(Task, body["task_id"])).status == "in_progress"
    assert site.calls == 0
    assert (await site.client.post(BASE, json=body)).status_code == 200
    assert (await site.client.post(BASE, json={**body, "task_version": 3, "attempt_id": str(uuid4())})).status_code == 409


async def test_unavailable_model_timeout_and_invalid_grade_can_retry_only_feedback(site):
    body = await with_session(site)
    saved = (await site.client.post(BASE, json=body)).json()
    with patch("app.routers.learning.AIProviderFactory.create_provider", side_effect=ValueError("no provider")):
        assert (await site.client.post(feedback(body))).status_code == 503
    async def timeout():
        raise TimeoutError()
    site.model_hook = timeout
    assert (await site.client.post(feedback(body))).status_code == 503
    site.model_hook = None
    site.response["score"] = "80"
    assert (await site.client.post(feedback(body))).status_code == 503
    restored = await latest(site, body)
    assert restored["feedback_status"] == "unavailable" and restored["score"] is None
    assert restored["output_text"] == body["output_text"] and restored["task"] == saved["task"]
    site.response["score"] = 79
    result = (await site.client.post(feedback(body))).json()
    assert result["score"] == 79 and result["task"] == saved["task"]
    assert await site.count(ReviewSchedule) == await site.count(OutputEvaluation) == 1
    assert await site.count(OutcomeRetest) == 0
    # The optional action works without a configured policy, and only after explicit confirmation.
    url = f"/api/learning/outcomes/evaluations/{result['evaluation_id']}/remediate"
    chosen = {"actions": ["Practice"]}
    assert len((await site.client.post(url, json=chosen)).json()["created"]) == 1
    assert len((await site.client.post(url, json=chosen)).json()["existing"]) == 1
    assert await site.count(OutcomeRetest) == 1


async def test_ambiguous_and_truncated_grades_never_replace_a_saved_answer(site):
    body = await summary(site)
    saved = (await site.client.post(BASE, json=body)).json()
    grade = json.dumps(site.response)
    provider = SimpleNamespace(chat=AsyncMock(return_value=grade), last_response_truncated=True)
    with patch('app.routers.learning.AIProviderFactory.create_provider', new=AsyncMock(return_value=provider)):
        assert (await site.client.post(feedback(body))).status_code == 503
        provider.last_response_truncated = False
        provider.chat.return_value = '{"score": 0, ' + grade[1:]
        assert (await site.client.post(feedback(body))).status_code == 503
        restored = await latest(site, body)
        assert restored['score'] is None and restored['output_text'] == body['output_text']
        assert restored['task'] == saved['task']
        provider.chat.return_value = f'```json\n{grade}\n```'
        assert (await site.client.post(feedback(body))).json()['score'] == site.response['score']
    assert await site.count(ReviewSchedule) == await site.count(OutputEvaluation) == 1


async def test_no_inference_from_title_legacy_type_client_intent_or_verification_tasks(site):
    async with site.factory.begin() as db:
        old = await db.get(Task, site.task)
        old.title = "提交复述后就可完成"
        old.task_type = "summarize"
    for origin, kind, expected in [(None, "summarize", "manual"), (None, "learn", "manual"),
                                   (None, "practice", "manual"), ("other", "summarize", "manual"),
                                   ("roadmap", "summarize", "verification")]:
        async with site.factory.begin() as db:
            task = await db.get(Task, site.task)
            task.task_type, task.planner_origin = kind, origin
        actual = (await site.client.get(f"/api/goals/tasks/{site.task}")).json()
        assert actual["output_policy"] == expected
        body = site.body(task_version=actual["sync_version"], planner_origin="user_summary_v1", task_type="summarize")
        result = (await site.client.post(BASE, json=body)).json()
        assert result["task"]["status"] == "pending" and not result["task_completed_now"]
        assert (await site.client.post(feedback(body))).json()["task"]["status"] == "pending"
    body = await summary(site)
    oral = {**body, "rubric": "[面试式知识检测 v1]"}
    assert (await site.client.post(BASE, json=oral)).json()["task"]["status"] == "pending"
    async with site.factory.begin() as db:
        db.add(GoalOutcomePolicy(user_id=site.uid, goal_id=site.goal, mode="past_exam", auto_schedule=True))
    body["attempt_id"] = str(uuid4())
    assert (await site.client.post(BASE, json=body)).status_code == 409
    body["expected_policy"] = "verification"
    assert (await site.client.post(BASE, json=body)).json()["task"]["status"] == "pending"
    assert await site.count(ReviewSchedule) == 0


async def test_standalone_summary_without_a_chapter_is_the_normal_goal_dialog_path(site):
    task = (await site.client.post(f"/api/goals/{site.goal}/tasks", json={
        "title": "Recap", "task_type": "summarize", "parent_task_id": None,
    })).json()
    request = {"attempt_id": str(uuid4()), "task_id": task["id"], "task_version": task["sync_version"],
               "output_text": "A" * 5000}
    saved = (await site.client.post(BASE, json=request)).json()
    assert saved["task_completed_now"] and saved["output_text"] == request["output_text"]
    assert saved["grounding"] == "task_only" and saved["next_step"]["review_at"] is None
    assert site.calls == 0
    assert await site.count(ReviewSchedule) == 0


async def test_duplicate_in_flight_feedback_and_late_result_cannot_replace_revision(site):
    body = await summary(site)
    first = (await site.client.post(BASE, json=body)).json()
    revised = {**body, "task_version": first["task"]["sync_version"], "attempt_id": str(uuid4()), "output_text": "Revised"}
    async def revise():
        assert (await site.client.post(feedback(body))).status_code == 409
        assert (await site.client.post(BASE, json=revised)).status_code == 200
    site.model_hook = revise
    assert (await site.client.post(feedback(body))).status_code == 409
    assert site.calls == 1
    assert (await latest(site, body))["output_text"] == "Revised"
    async with site.factory() as db:
        assert list(await db.scalars(select(OutputEvaluation.score))) == [None, None]
    site.model_hook = None
    assert (await site.client.post(feedback(revised))).json()["output_text"] == "Revised"
    assert await site.count(ReviewSchedule) == 1


async def test_ungraded_practice_is_not_a_text_revision_or_a_completion_contract(site):
    body = await summary(site)
    assert (await site.client.post(BASE, json=body)).status_code == 200
    async with site.factory.begin() as db:
        from app.services.outcome_question_service import FIRST_PARTY_OUTCOME
        db.add(OutputEvaluation(user_id=site.uid, task_id=body["task_id"], attempt_id=str(uuid4()),
                                score=null(), output_text="practice", assessment_meta={"flow": FIRST_PARTY_OUTCOME}))
    reviewed = await site.client.post(feedback(body))
    assert reviewed.status_code == 200
    assert (await latest(site, body))["attempt_id"] == body["attempt_id"]
    assert reviewed.json()["output_policy"] == "verification"
    assert reviewed.json()["score"] == 85


async def test_undo_and_pinned_artifact_cannot_be_overridden_by_late_coaching(site):
    body = await summary(site)
    first = (await site.client.post(BASE, json=body)).json()
    async def undo():
        async with site.factory.begin() as db:
            task = await db.get(Task, body["task_id"])
            task.status = "pending"
            task.completed_at = None
            db.add(LearningEvent(user_id=site.uid, task_id=task.id, event_type="artifact.submitted"))
    site.model_hook = undo
    reviewed = (await site.client.post(feedback(body))).json()
    assert reviewed["task"]["status"] == "pending" and reviewed["output_policy"] == "verification"
    assert (await site.client.post(BASE, json=body)).json()["task"]["status"] == "pending"
    revised = {**body, "task_version": reviewed["task"]["sync_version"], "attempt_id": str(uuid4())}
    assert revised["task_version"] > first["task"]["sync_version"]
    assert (await site.client.post(BASE, json=revised)).status_code == 409
    assert await site.count(OutputEvaluation) == await site.count(ReviewSchedule) == 1


async def test_owned_submission_source_and_legacy_flow_gates(site):
    body = await summary(site)
    legacy = site.body()
    assert (await site.post(legacy)).status_code == 200
    assert (await site.client.post(feedback(legacy))).status_code == 404
    assert (await site.client.post(BASE, json=body)).status_code == 200
    original = site.uid
    site.uid = site.other
    assert (await site.client.post(BASE, json=body)).status_code == 404
    assert (await site.client.post(feedback(body))).status_code == 404
    site.uid = original
    async def edit_source():
        async with site.factory.begin() as db:
            (await db.get(Material, site.material)).content = "Changed"
    site.model_hook = edit_source
    assert (await site.client.post(feedback(body))).status_code == 409
    assert (await latest(site, body))["score"] is None
