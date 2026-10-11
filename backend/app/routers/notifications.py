"""The bell: list the user's notifications of the last 30 days and mark them read."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import notification_service

router = APIRouter()


@router.get("")
async def list_notifications(
    limit: int = Query(20, ge=1, le=notification_service.MAX_PAGE),
    offset: int = Query(0, ge=0, le=1000),
    unread_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await notification_service.list_notifications(
        db, int(current_user.id), limit=limit, offset=offset, unread_only=unread_only,
    )


@router.get("/unread-count")
async def unread_count(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    return {"unread_count": await notification_service.unread_count(db, int(current_user.id))}


@router.post("/read-all")
async def mark_all_read(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    marked = await notification_service.mark_all_read(db, int(current_user.id))
    return {"ok": True, "marked": marked, "unread_count": 0}


@router.post("/{notification_id}/read")
async def mark_read(
    notification_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    if not await notification_service.mark_read(db, int(current_user.id), notification_id):
        raise HTTPException(status_code=404, detail="这条通知不存在或已过期")
    return {"ok": True, "unread_count": await notification_service.unread_count(db, int(current_user.id))}
