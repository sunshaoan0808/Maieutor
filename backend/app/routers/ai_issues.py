"""Authenticated controls for background AI failures."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services.ai_issue_service import change_issue_notice, list_ai_issues, recover_issue_after_check

router = APIRouter()


@router.get("")
async def list_issues(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    return await list_ai_issues(db, current_user.id)


@router.post("/{issue_id}/retry")
async def retry_issue(
    issue_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    if not await change_issue_notice(db, current_user.id, issue_id, retry=True):
        raise HTTPException(status_code=404, detail="这条 AI 问题记录不存在")
    return {"ok": True}


@router.post("/{issue_id}/recover")
async def recover_issue(
    issue_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    if not await recover_issue_after_check(db, current_user.id, issue_id):
        raise HTTPException(status_code=404, detail="这条 AI 问题记录不存在")
    return {"ok": True}


@router.delete("/{issue_id}")
async def dismiss_issue(
    issue_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    if not await change_issue_notice(db, current_user.id, issue_id, retry=False):
        raise HTTPException(status_code=404, detail="这条 AI 问题记录不存在")
    return {"ok": True}
