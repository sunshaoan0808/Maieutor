"""A durable task output and its optional, version-bound coaching feedback."""
from __future__ import annotations

import hashlib
import json
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, null, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.learning_roadmap import LearningRoadmapVersion
from app.models.outcome import GoalOutcomePolicy, OutcomeRetest
from app.models.progress import OutputEvaluation
from app.services.chapter_mastery_service import get_chapter_mastery
from app.services.evaluation_service import (
    evaluation_item, matched_concepts, output_context, owned_live_session, owned_task,
)
from app.services.feedback_continuity import evaluation_comparison, evaluation_next_step, reference_signature
from app.services.outcome_question_service import FIRST_PARTY_OUTCOME
from app.services.review_attempts import reserve_review_attempt
from app.services.study_session_service import close_active_session
from app.services.task_completion import complete_task
from app.utils.sync import _canonical_json, complete_idempotent_operation, require_matching_version

SUMMARY_ORIGIN = "user_summary_v1"
OUTPUT_FLOW = "task_output_v1"
SUBMISSION_PATH = "/api/learning/output-submissions"
OutputPolicy = Literal["submit", "manual", "verification"]


class OutputSubmission(BaseModel):
    task_id: int = Field(ge=1, strict=True)
    task_version: int = Field(ge=1, strict=True)
    attempt_id: UUID
    output_text: str = Field(max_length=5000)
    rubric: str | None = Field(default=None, max_length=1000)
    study_session_id: int | None = Field(default=None, ge=1, strict=True)
    # A precondition for the button the learner saw, never an authorization.
    expected_policy: OutputPolicy | None = None


async def output_policy(db: AsyncSession, task: Task, goal: Goal) -> OutputPolicy:
    """Allowlist only newly declared, standalone summaries without a verification context."""
    if (task.roadmap_node_key is not None or task.roadmap_version_id is not None
            or task.planner_origin in {"roadmap", "remediation", "starter_practice"}):
        return "verification"
    policy = await db.scalar(select(GoalOutcomePolicy).where(
        GoalOutcomePolicy.goal_id == goal.id, GoalOutcomePolicy.user_id == goal.user_id,
    ))
    if policy and (policy.mode != "goal_based" or policy.source_material_id is not None):
        return "verification"
    verification = await db.scalar(select(
        select(OutcomeRetest.id).where(
            OutcomeRetest.user_id == goal.user_id, OutcomeRetest.task_id == task.id,
        ).exists() | select(LearningEvent.id).where(
            LearningEvent.user_id == goal.user_id, LearningEvent.task_id == task.id,
            LearningEvent.event_type.in_(("artifact.submitted", "artifact.verified")),
        ).exists() | select(OutputEvaluation.id).where(
            OutputEvaluation.user_id == goal.user_id, OutputEvaluation.task_id == task.id,
            OutputEvaluation.assessment_meta["flow"].as_string() == FIRST_PARTY_OUTCOME,
        ).exists()
    ))
    if verification:
        return "verification"
    if (task.planner_origin != SUMMARY_ORIGIN or task.task_type != "summarize"
            or task.status not in {"pending", "in_progress", "completed"}
            or task.parent_task_id is not None or task.planning_idempotency_key is not None
            or goal.status != "active" or goal.target_level or policy is not None):
        return "manual"
    scoped = await db.scalar(select(
        select(LearningRoadmapVersion.id).where(
            LearningRoadmapVersion.user_id == goal.user_id, LearningRoadmapVersion.goal_id == goal.id,
            LearningRoadmapVersion.status == "active",
        ).exists() | select(Task.id).where(Task.parent_task_id == task.id).exists()
    ))
    return "manual" if scoped else "submit"


def _basis(snapshot: dict) -> str:
    # A manual completion or a date change need not invalidate coaching. Bind
    # the exact answer, task, source and concepts without duplicating source text.
    context = {key: value for key, value in snapshot.items() if key != "task_version"}
    return hashlib.sha256(_canonical_json(context).encode()).hexdigest()


async def submission_item(db, row, task, goal, *, policy=None):
    from app.routers.goals import _task_item
    return {
        **evaluation_item(row), "task": _task_item(task),
        "output_policy": policy or await output_policy(db, task, goal),
        "next_step": await evaluation_next_step(db, goal.user_id, row),
        "day_progress": row.assessment_meta.get("day_progress") if task.status == "completed" else None,
    }


async def submit_output(db: AsyncSession, uid: int, body: OutputSubmission):
    """One caller-owned transaction for answer, completion, session and receipt."""
    if not body.output_text.strip() or "\x00" in body.output_text or "\x00" in (body.rubric or ""):
        raise HTTPException(422, "请填写有效的学习产出")
    operation = await reserve_review_attempt(db, uid, SUBMISSION_PATH, body)
    task, goal = await owned_task(db, uid, body.task_id, for_update=True)
    policy = await output_policy(db, task, goal)
    fingerprint = hashlib.sha256(_canonical_json(body.model_dump(mode="json")).encode()).hexdigest()
    row = await db.scalar(select(OutputEvaluation).where(
        OutputEvaluation.user_id == uid, OutputEvaluation.attempt_id == str(body.attempt_id),
    ))
    if row is not None:
        if (row.task_id != task.id or (row.assessment_meta or {}).get("flow") != OUTPUT_FLOW
                or row.request_fingerprint != fingerprint):
            raise HTTPException(409, "作答编号已用于另一份评价")
    elif operation.replay is not None:
        raise HTTPException(409, "原提交记录已不可用")
    else:
        require_matching_version(task.sync_version, str(body.task_version))
        session = await owned_live_session(db, uid, task.id, body.study_session_id)
        if session is not None and session.chapter_id != task.chapter_id:
            raise HTTPException(409, "学习时段与任务章节不一致，请重新开始学习")
        if body.expected_policy is not None and body.expected_policy != policy:
            raise HTTPException(409, "任务完成条件已变化，请重新打开后提交")
        snapshot = await output_context(db, uid, task, goal, body.output_text, body.rubric)
        oral = snapshot["rubric"].startswith("[面试式知识检测 v1]")
        row = OutputEvaluation(
            user_id=uid, attempt_id=str(body.attempt_id), request_fingerprint=fingerprint,
            task_id=task.id, study_session_id=body.study_session_id, chapter_id=task.chapter_id,
            material_id=snapshot["material_id"], output_text=body.output_text, rubric=snapshot["rubric"],
            grounding=snapshot["grounding"], source_ref=snapshot["source_ref"],
            score=null(), passed=None, completed_task=False,
            assessment_meta={
                "flow": OUTPUT_FLOW, "feedback_status": "unscored", "basis": _basis(snapshot),
                "policy_at_submission": policy, "task_version": body.task_version,
                "task_title": task.title, "chapter_title": snapshot["chapter_title"],
            },
        )
        db.add(row)
        await db.flush()
        if policy == "submit" and not oral and task.status in ("pending", "in_progress"):
            completion = await complete_task(db, uid, task, source="output_submission")
            row.completed_task = completion.newly_completed
            row.assessment_meta = {**row.assessment_meta, "day_progress": {
                "done": completion.day_done, "total": completion.day_total,
                "all_done_now": completion.day_all_done_now,
            }}
        if session is not None:
            await close_active_session(db, uid, session, "evaluated")
        await db.flush()
        await db.refresh(task)
        await db.refresh(row)
    # Store only a pointer in the sync receipt; retries read the owned answer
    # and current task state even if a manual undo happened in the meantime.
    await complete_idempotent_operation(db, operation, {"evaluation_id": row.id})
    return await submission_item(db, row, task, goal, policy=policy)


async def feedback_context(db: AsyncSession, uid: int, attempt_id: UUID):
    row = await db.scalar(select(OutputEvaluation).where(
        OutputEvaluation.user_id == uid, OutputEvaluation.attempt_id == str(attempt_id),
        OutputEvaluation.assessment_meta["flow"].as_string() == OUTPUT_FLOW,
    ).execution_options(populate_existing=True))
    if row is None or row.task_id is None:
        raise HTTPException(404, "未找到本次提交")
    task, goal = await owned_task(db, uid, row.task_id, for_update=True)
    if row.score is not None:
        return row, task, goal, None
    newer = await db.scalar(select(OutputEvaluation.id).where(
        OutputEvaluation.user_id == uid, OutputEvaluation.task_id == task.id, OutputEvaluation.id > row.id,
        # A separately graded exercise does not revise the learner's own text.
        func.coalesce(OutputEvaluation.assessment_meta["flow"].as_string(), "") != FIRST_PARTY_OUTCOME,
    ).limit(1))
    if newer:
        raise HTTPException(409, "已有更新的作答，请查看最新提交")
    # The original study session ended at submission. Never reopen or end it here.
    snapshot = await output_context(db, uid, task, goal, row.output_text, row.rubric)
    if row.assessment_meta["basis"] != _basis(snapshot):
        raise HTTPException(409, "评估依据已更新，请重新提交")
    return row, task, goal, snapshot


async def save_feedback(db, uid, row, snapshot, assessment, evaluator):
    """Advisory only. Do not emit ability evidence, pass/fail or scheduling commands."""
    row.score = assessment["score"]
    row.verdict = assessment["verdict"]
    row.evaluator = evaluator
    for field in ("strengths", "gaps", "next_actions"):
        setattr(row, field, json.dumps(assessment[field], ensure_ascii=False))
    row.concept_results = matched_concepts(assessment["concepts"], snapshot["concepts"])
    projection = await get_chapter_mastery(db, uid, row.chapter_id) if row.chapter_id else None
    row.assessment_meta = {
        **row.assessment_meta, "feedback_status": "reviewed", "lease_until": 0,
        "comparison": await evaluation_comparison(db, uid, row, snapshot),
        "reference_signature": reference_signature(snapshot),
        "chapter_content_hash": snapshot["chapter_content_hash"],
        "mastery_reason": projection["reason"] if projection else "no_chapter",
        "mastery_model_version": projection["model_version"] if projection else None,
        "projection": projection,
    }
    await db.flush()
