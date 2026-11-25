"""D1: authenticated and replay-safe boundaries for learner-approved study plans.

Only confirm can create Goal/Task. GET/preview never write domain entities.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services.study_plan_proposals import (
    _owned_proposal, proposal_dict, preview_plan, confirm_plan, dismiss_plan,
)
from app.utils.sync import begin_idempotent_operation, complete_idempotent_operation

router = APIRouter()


class PreviewRequest(BaseModel):
    option_key: str = Field(min_length=1, max_length=60)
    revision: int = Field(ge=1)
    adjustments: dict[str, Any] = Field(default_factory=dict)


class ConfirmRequest(BaseModel):
    revision: int = Field(ge=1)
    preview_hash: str = Field(pattern=r'^[0-9a-f]{64}$')


@router.get('/{proposal_id}')
async def get_proposal(
    proposal_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return proposal_dict(await _owned_proposal(db, int(user.id), proposal_id))


@router.post('/{proposal_id}/preview')
async def preview_proposal(
    proposal_id: int,
    body: PreviewRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await preview_plan(db, int(user.id), proposal_id,
                              body.option_key, body.adjustments, body.revision)


@router.post('/{proposal_id}/confirm')
async def confirm_proposal(
    proposal_id: int,
    body: ConfirmRequest,
    idempotency_key: str | None = Header(None, alias='Idempotency-Key'),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not idempotency_key:
        raise HTTPException(400, '需要明确确认操作的 Idempotency-Key（UUID）')
    operation = await begin_idempotent_operation(
        db, user_id=int(user.id), idempotency_key=idempotency_key,
        method='POST', path=f'/api/plan-proposals/{proposal_id}/confirm',
        body=body.model_dump(),
    )
    if operation.replay is not None:
        return operation.replay
    payload = await confirm_plan(db, int(user.id), proposal_id,
                                 body.revision, body.preview_hash)
    await complete_idempotent_operation(db, operation, payload)
    return payload


@router.post('/{proposal_id}/dismiss')
async def dismiss_proposal(
    proposal_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await dismiss_plan(db, int(user.id), proposal_id)
