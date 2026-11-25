"""Stage B execution APIs: availability, reliable time, and adaptive plan."""
from datetime import date, datetime
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.adaptive_schedule_service import (
    AdaptivePlanConflict,
    auto_shift_existing_tasks,
    build_adaptive_plan,
    confirm_adaptive_plan,
)
from app.services.learning_availability_service import (
    AvailabilityConflict,
    get_availability,
    list_overrides,
    set_day_override,
    update_availability,
)
from app.services.learning_time_aggregation_service import (
    StudyTimeConflict,
    aggregate_goal_time,
    create_manual_time,
    void_manual_time,
)
from app.utils.sync import begin_idempotent_operation, complete_idempotent_operation

router = APIRouter()
logger = logging.getLogger(__name__)


class AvailabilityUpdateRequest(BaseModel):
    time_zone: str | None = Field(default=None, max_length=64)
    default_minutes: int | None = Field(default=None, ge=0, le=1440)
    weekday_minutes: dict[str, int | None] | None = None
    auto_shift_unlocked: bool | None = None
    expected_revision: int | None = Field(default=None, ge=0)


class DayOverrideRequest(BaseModel):
    available_minutes: int | None = Field(default=None, ge=0, le=1440)
    expected_revision: int | None = Field(default=None, ge=0)


class AdaptivePlanConfirmRequest(BaseModel):
    from_date: date = Field(alias="from")
    days: int = Field(default=7, ge=1, le=14)
    preview_hash: str = Field(min_length=64, max_length=64)
    auto_shift_unlocked: bool = False

    model_config = {"populate_by_name": True}


class ManualTimeRequest(BaseModel):
    goal_id: int = Field(ge=1)
    task_id: int | None = Field(default=None, ge=1)
    roadmap_node_key: str | None = Field(default=None, min_length=1, max_length=100)
    local_date: date | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    minutes: int | None = Field(default=None, ge=1, le=1440)
    note: str | None = Field(default=None, max_length=2000)
    client_record_id: UUID


def _conflict(exc: AvailabilityConflict | StudyTimeConflict | AdaptivePlanConflict) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"code": exc.code, "message": exc.message},
    )


@router.get("/goals/{goal_id}/availability")
async def read_availability(
    goal_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await get_availability(db, int(user.id), goal_id)
    overrides = await list_overrides(db, int(user.id), goal_id)
    return {
        **result,
        "date_overrides": [
            {
                "id": int(row.id),
                "local_date": row.local_date.isoformat(),
                "available_minutes": int(row.available_minutes),
                "revision": int(row.revision),
            }
            for row in overrides
        ],
    }


@router.put("/goals/{goal_id}/availability")
async def write_availability(
    goal_id: int,
    body: AvailabilityUpdateRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        return await update_availability(
            db,
            int(user.id),
            goal_id,
            time_zone=body.time_zone,
            default_minutes=body.default_minutes,
            weekday_minutes=body.weekday_minutes,
            auto_shift_unlocked=body.auto_shift_unlocked,
            expected_revision=body.expected_revision,
        )
    except AvailabilityConflict as exc:
        raise _conflict(exc) from exc


@router.put("/goals/{goal_id}/availability/dates/{local_date}")
async def write_day_override(
    goal_id: int,
    local_date: date,
    body: DayOverrideRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        return await set_day_override(
            db,
            int(user.id),
            goal_id,
            local_date,
            available_minutes=body.available_minutes,
            expected_revision=body.expected_revision,
        )
    except AvailabilityConflict as exc:
        raise _conflict(exc) from exc


@router.get("/goals/{goal_id}/adaptive-plan")
async def read_adaptive_plan(
    goal_id: int,
    from_date: date | None = Query(default=None, alias="from"),
    days: int = Query(default=7, ge=1, le=14),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        return await build_adaptive_plan(
            db,
            int(user.id),
            goal_id,
            from_date=from_date,
            days=days,
        )
    except AdaptivePlanConflict as exc:
        raise _conflict(exc) from exc


@router.post("/goals/{goal_id}/adaptive-plan/confirm")
async def confirm_plan(
    goal_id: int,
    body: AdaptivePlanConfirmRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="确认自适应计划需要 Idempotency-Key")
    operation = await begin_idempotent_operation(
        db,
        user_id=int(user.id),
        idempotency_key=idempotency_key,
        method="POST",
        path=f"/api/goals/{goal_id}/adaptive-plan/confirm",
        body=body.model_dump(mode="json", by_alias=True),
    )
    if operation.replay is not None:
        return operation.replay
    try:
        result = await confirm_adaptive_plan(
            db,
            int(user.id),
            goal_id,
            from_date=body.from_date,
            days=body.days,
            preview_hash=body.preview_hash,
            auto_shift_unlocked=body.auto_shift_unlocked,
        )
    except AdaptivePlanConflict as exc:
        raise _conflict(exc) from exc
    await complete_idempotent_operation(db, operation, result)
    return result


@router.get("/goals/{goal_id}/study-time")
async def read_goal_study_time(
    goal_id: int,
    start: date = Query(alias="from"),
    end: date = Query(alias="to"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    availability = await get_availability(db, int(user.id), goal_id)
    return await aggregate_goal_time(
        db,
        int(user.id),
        goal_id,
        start=start,
        end=end,
        time_zone=availability["time_zone"],
    )


@router.post("/study-time/manual")
async def add_manual_study_time(
    body: ManualTimeRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        result = await create_manual_time(
            db,
            int(user.id),
            goal_id=body.goal_id,
            task_id=body.task_id,
            roadmap_node_key=body.roadmap_node_key,
            local_date=body.local_date,
            started_at=body.started_at,
            ended_at=body.ended_at,
            minutes=body.minutes,
            note=body.note,
            client_record_id=str(body.client_record_id),
        )
        try:
            await auto_shift_existing_tasks(db, int(user.id), body.goal_id)
        except Exception:
            logger.exception("manual study time auto-shift failed user=%s goal=%s", user.id, body.goal_id)
        return result
    except StudyTimeConflict as exc:
        raise _conflict(exc) from exc


@router.delete("/study-time/manual/{entry_id}")
async def remove_manual_study_time(
    entry_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await void_manual_time(db, int(user.id), entry_id)
    try:
        await auto_shift_existing_tasks(db, int(user.id), int(result["goal_id"]))
    except Exception:
        logger.exception("manual study time void auto-shift failed user=%s goal=%s", user.id, result.get("goal_id"))
    return result
