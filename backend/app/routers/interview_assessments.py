"""User-owned, non-destructive interview evaluation history and remediation decisions.

Reuses OutputEvaluation as the durable canonical attempt: no duplicate answers,
new migration or background model requests. Remediation confirmation records intent
only and never schedules, marks tasks complete or promotes mastery.
"""
from datetime import date, datetime, timedelta
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.goal import Goal, Task
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.utils.utc import to_utc_iso, utc_today, utc_now_iso

router = APIRouter()
_PREFIX = "[面试式知识检测 v1]"
_LABELS = (
    ("question_id", "【面试式学习检测】题号：", "\n"),
    ("primary_question", "【主问题】", "\n"),
    ("primary_answer", "【本人回答（主问题）】", "\n"),
    ("followup_question", "【情景追问】", "\n"),
    ("followup_answer", "【本人回答（追问）】", "\n"),
    ("hint_declaration", "【提示使用情况】", None),
)


def _json_list(raw):
    try:
        value = json.loads(raw or "[]")
        return [str(item)[:400] for item in value if isinstance(item, str)][:10] if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def _parse_answers(text):
    """Best-effort extraction from persisted V1 answers, not a source of truth for truthfulness."""
    result = {}
    for key, start, _ in _LABELS:
        match = re.search(re.escape(start) + r"(.*?)(?=\n【|\Z)", text or "", re.S)
        result[key] = match.group(1).strip()[:5000] if match else ""
    result["hint_used"] = "本人声明使用过提示" in result["hint_declaration"]
    return result


def _render(row):
    meta = row.assessment_meta if isinstance(row.assessment_meta, dict) else {}
    history = meta.get("interview_remediation") if isinstance(meta.get("interview_remediation"), dict) else None
    parsed = _parse_answers(row.output_text)
    return {
        "id": row.id, "task_id": row.task_id, "created_at": to_utc_iso(row.created_at) if row.created_at else None,
        "score": row.score, "verdict": row.verdict, "passed": row.passed,
        "rubric": row.rubric, **parsed,
        "strengths": _json_list(row.strengths), "gaps": _json_list(row.gaps),
        "next_actions": _json_list(row.next_actions),
        "remediation": history,
        "oral_only": True, "engineering_mastery_verified": False,
    }


@router.get("/interview-attempts")
async def get_interview_attempts(
    task_id: int = Query(ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    owner = await db.scalar(select(Task.id).join(Goal, Goal.id == Task.goal_id).where(Task.id == task_id, Goal.user_id == uid))
    if owner is None:
        raise HTTPException(404, "任务不存在")
    records = (await db.scalars(
        select(OutputEvaluation).where(
            OutputEvaluation.user_id == uid, OutputEvaluation.task_id == task_id,
            OutputEvaluation.rubric.startswith(_PREFIX),
        ).order_by(OutputEvaluation.id.desc()).limit(limit)
    )).all()
    return {"attempts": [_render(record) for record in records]}


class ConfirmRemediation(BaseModel):
    actions: list[str] = Field(min_length=1, max_length=2)
    due_date: date
    # Explicit acknowledgement: suggestions are not automatically scheduled tasks.
    confirm: bool


@router.post("/interview-attempts/{evaluation_id}/remediation")
async def confirm_interview_remediation(
    evaluation_id: int,
    body: ConfirmRemediation,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not body.confirm:
        raise HTTPException(400, "请明确确认补学计划")
    if not all(action.strip() and len(action) <= 400 for action in body.actions):
        raise HTTPException(422, "补学内容不合法")
    today = utc_today()
    if not today < body.due_date <= today + timedelta(days=60):
        raise HTTPException(422, "复测日期须在未来 1-60 天内")
    uid = int(current_user.id)
    row = await db.scalar(select(OutputEvaluation).where(
        OutputEvaluation.id == evaluation_id, OutputEvaluation.user_id == uid,
        OutputEvaluation.rubric.startswith(_PREFIX),
    ).with_for_update())
    if row is None:
        raise HTTPException(404, "检测记录不存在")
    if not await db.scalar(select(Task.id).join(Goal, Goal.id == Task.goal_id).where(Task.id == row.task_id, Goal.user_id == uid)):
        raise HTTPException(404, "关联任务不存在")
    allowed = _json_list(row.next_actions)
    if any(action.strip() not in allowed for action in body.actions):
        raise HTTPException(422, "只能确认本次评估中的补学建议")
    payload = {
        "actions": [action.strip() for action in body.actions],
        "due_date": body.due_date.isoformat(), "confirmed_at": utc_now_iso(),
        "status": "confirmed", "automatic_task_changes": False,
    }
    meta = dict(row.assessment_meta or {})
    existing = meta.get("interview_remediation")
    if existing is not None:
        if (existing.get("actions"), existing.get("due_date")) != (payload["actions"], payload["due_date"]):
            raise HTTPException(409, "补学方案已确认，请勿覆盖已有决定")
        return {"id": row.id, "remediation": existing}
    meta["interview_remediation"] = payload
    row.assessment_meta = meta
    await db.commit()
    return {"id": row.id, "remediation": payload}
