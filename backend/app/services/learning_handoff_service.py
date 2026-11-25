"""Owned handoffs. Writes are isolated from grades, learner state and review scheduling."""
from collections import defaultdict
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.anki import AnkiCard
from app.models.concept import Concept
from app.models.goal import Goal, Task
from app.models.learning_handoff import LearningHandoff
from app.models.learning_roadmap import LearningRoadmapVersion
from app.models.note import Note
from app.models.progress import OutputEvaluation
from app.models.session import StudySession
from app.schemas.learning_handoff import HandoffSave
from app.services.behavior_evidence_service import resolve_analysis_time_zone
from app.services.coach_time_service import local_day_utc_bounds, normalize_coach_time_zone
from app.utils.error_safety import redact_sensitive_text
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db


class HandoffError(ValueError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


async def _goal(db, uid, goal_id):
    goal = await db.scalar(select(Goal.id).where(Goal.id == goal_id, Goal.user_id == uid))
    if goal is None:
        raise HandoffError(404, "Goal not found")
    return goal


async def day_bounds(db, uid, timezone, now):
    if timezone:
        try:
            zone = normalize_coach_time_zone(timezone)
        except ValueError as exc:
            raise HandoffError(422, "Unknown time zone") from exc
    else:
        zone, _ = await resolve_analysis_time_zone(db, uid)
    return local_day_utc_bounds(now, time_zone=zone)


def _view(row):
    return {"id": row.id, "goal_id": row.goal_id, "study_date": row.study_date.isoformat(),
            "version": row.version, "updated_at": to_utc_iso(row.updated_at), **row.content}


async def read_handoff(db: AsyncSession, uid: int, goal_id: int | None = None, study_date: date | None = None):
    stmt = select(LearningHandoff).join(Goal).where(Goal.user_id == uid)
    if study_date is not None:
        stmt = stmt.where(LearningHandoff.study_date == study_date)
    if goal_id is None:
        # Several active goals with cards mean the caller must choose a goal.
        choices = (await db.execute(stmt.with_only_columns(Goal.id, Goal.title, func.max(LearningHandoff.study_date))
            .where(Goal.status == "active").group_by(Goal.id, Goal.title)
            .order_by(func.max(LearningHandoff.study_date).desc(), Goal.id).limit(11))).all()
        if len(choices) > 1:
            return {"status": "choose_goal", "handoff": None, "goal_candidates": [
                {"goal_id": gid, "title": title, "study_date": day.isoformat()} for gid, title, day in choices[:10]],
                "more_goals": len(choices) > 10}
        if not choices:
            return {"status": "empty", "handoff": None}
        goal_id = choices[0][0]
    else:
        await _goal(db, uid, goal_id)
    row = await db.scalar(stmt.where(LearningHandoff.goal_id == goal_id)
                          .order_by(LearningHandoff.study_date.desc()).limit(1))
    return {"status": "found" if row else "empty", "handoff": _view(row) if row else None}


async def _check_refs(db, uid, goal_id, refs):
    grouped = defaultdict(set)
    for ref in refs:
        grouped[ref.kind].add(ref.id)
    owned = {"note": Note, "anki_card": AnkiCard, "concept": Concept}
    for kind, ids in grouped.items():
        if kind in owned:
            model = owned[kind]
            query = select(model.id).where(model.user_id == uid)
        elif kind == "task":
            query = select(Task.id).where(Task.goal_id == goal_id)
        elif kind == "roadmap":
            query = select(LearningRoadmapVersion.id).where(
                LearningRoadmapVersion.user_id == uid, LearningRoadmapVersion.goal_id == goal_id)
        else:
            model = OutputEvaluation if kind == "evaluation" else StudySession
            query = select(model.id).join(Task, Task.id == model.task_id).where(
                model.user_id == uid, Task.goal_id == goal_id)
        if set(await db.scalars(query.where(query.selected_columns[0].in_(ids)))) != ids:
            raise HandoffError(422, "An evidence reference is missing or outside the selected learning scope")


async def save_handoff(db: AsyncSession, uid: int, data: HandoffSave, *, now=None):
    await lock_user_mutation(db, uid)
    await _goal(db, uid, data.goal_id)
    moment = now or utc_now_db()
    today, _, _ = await day_bounds(db, uid, data.time_zone, moment)
    day = data.study_date or today
    if day > today:
        raise HandoffError(422, "A handoff cannot be dated in the future")
    row = await db.scalar(select(LearningHandoff).where(
        LearningHandoff.goal_id == data.goal_id, LearningHandoff.study_date == day))
    payload = data.card.model_dump(mode="json")
    if row is not None and row.content == payload:
        return {"status": "unchanged", "handoff": _view(row)}
    if (row and data.expected_version != row.version) or (row is None and data.expected_version not in (None, 0)):
        raise HandoffError(409, "Handoff changed. Read the card for this goal and day before saving again")
    await _check_refs(db, uid, data.goal_id, data.card.evidence_refs)
    if row is None:
        row = LearningHandoff(goal_id=data.goal_id, study_date=day, version=1)
        db.add(row)
    else:
        row.version += 1
    row.content, row.updated_at = payload, moment
    await db.flush()
    return {"status": "saved", "handoff": _view(row)}


async def draft_handoff(db: AsyncSession, uid: int, goal_id: int, timezone: str | None, *, now=None):
    today, start, end = await day_bounds(db, uid, timezone, now or utc_now_db())
    recent = (await read_handoff(db, uid, goal_id))["handoff"]
    today_card = (await read_handoff(db, uid, goal_id, today))["handoff"]
    if today_card:
        return {"study_date": str(today), "expected_version": today_card["version"], "draft": today_card}
    # Carry the teaching position; each day's completed list comes from that day alone.
    previous = recent or {}
    completed, refs, pending = [], [], list(previous.get("pending_verification", []))
    sessions = (await db.execute(select(StudySession.id, Task.title, StudySession.summary).join(Task).where(
        StudySession.user_id == uid, Task.goal_id == goal_id, StudySession.ended_at >= start,
        StudySession.ended_at < end).order_by(StudySession.ended_at.desc()).limit(4))).all()
    for sid, title, summary in sessions:
        completed.append(((summary or "").strip() or title)[:400])
        refs.append({"kind": "session", "id": sid})
    evaluations = (await db.execute(select(OutputEvaluation, Task.title).join(Task, Task.id == OutputEvaluation.task_id)
        .where(OutputEvaluation.user_id == uid, Task.goal_id == goal_id, OutputEvaluation.created_at >= start,
               OutputEvaluation.created_at < end).order_by(OutputEvaluation.id.desc()).limit(4))).all()
    for evaluation, title in evaluations:
        refs.append({"kind": "evaluation", "id": evaluation.id})
        if evaluation.passed is not True and title not in pending:
            pending.append(title[:400])
    return {"study_date": str(today), "expected_version": 0, "draft": {
        "stage": previous.get("stage", ""), "teaching_round": previous.get("teaching_round"),
        "next_lesson": previous.get("next_lesson", ""), "completed": completed,
        "pending_verification": pending[:12], "next_step": previous.get("next_step", ""), "evidence_refs": refs}}


def resume_pointer(card: dict) -> dict:
    return {"goal_id": card["goal_id"], "study_date": card["study_date"], "version": card["version"],
            "stage": redact_sensitive_text(card["stage"], max_chars=80), "teaching_round": card["teaching_round"],
            "next_lesson": redact_sensitive_text(card["next_lesson"], max_chars=100),
            "next_step": redact_sensitive_text(card["next_step"], max_chars=180),
            "pending_verification": [redact_sensitive_text(item, max_chars=80) for item in card["pending_verification"][:3]]}
