"""Authenticated self-service account portability (U3)."""
from __future__ import annotations

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.auth import verify_password
from app.routers.auth import _ensure_login_not_throttled, _record_account_login_failure
from app.services.account_deletion import (
    account_deletion_runner, resume_deletion, start_deletion,
)

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models.account_export import AccountExport
from app.models.user import User
from app.services.account_service import lock_account_writes
from app.services.account_export import (
    account_export_runner, export_archive_kind, export_file_path, run_export_job,
    validated_export_file,
)
from app.utils.utc import utc_now_db, to_utc_iso
from app.utils.demo_guard import ensure_not_locked_demo_account

router = APIRouter()


def _job(row: AccountExport, *, now=None) -> dict:
    status = row.status
    if status == "ready" and row.expires_at is not None:
        current = now if now is not None else utc_now_db()
        expires_at = row.expires_at.replace(tzinfo=None) if row.expires_at.tzinfo else row.expires_at
        if expires_at <= current:
            status = "expired"
    return {
        "id": int(row.id),
        "status": status,
        "size_bytes": row.size_bytes,
        "error": row.error,
        "created_at": to_utc_iso(row.created_at) if row.created_at else None,
        "finished_at": to_utc_iso(row.finished_at) if row.finished_at else None,
        "expires_at": to_utc_iso(row.expires_at) if row.expires_at else None,
    }


class CreateExportRequest(BaseModel):
    kind: Literal["account", "study_vault", "knowledge_wiki"] = "account"


@router.post("/export", status_code=202)
async def create_export(
    body: CreateExportRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    kind = body.kind if body else "account"
    ensure_not_locked_demo_account(current_user, "导出账号数据")
    await lock_account_writes(db)
    user = await db.get(User, current_user.id, populate_existing=True)
    if not user or not user.is_active:
        raise HTTPException(403, "账号已停用")
    active = await db.scalar(select(AccountExport.id).where(
        AccountExport.user_id == user.id,
        AccountExport.status.in_(("pending", "running")),
    ).limit(1))
    if active:
        raise HTTPException(409, "已有导出任务正在进行")
    now = utc_now_db()
    recent = await db.scalar(select(func.count()).select_from(AccountExport).where(
        AccountExport.user_id == user.id,
        AccountExport.created_at >= now - timedelta(hours=24),
    ))
    if (recent or 0) >= 3:
        raise HTTPException(429, "导出太频繁，请稍后再试")
    job = AccountExport(user_id=int(user.id), status="pending", created_at=now)
    db.add(job)
    await db.flush()
    response = _job(job)
    await db.commit()
    account_export_runner.submit(
        int(user.id), lambda: run_export_job(int(job.id), int(user.id), kind=kind)
    )
    return response


@router.get("/export")
async def list_exports(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    now = utc_now_db()
    rows = (await db.scalars(select(AccountExport).where(
        AccountExport.user_id == current_user.id
    ).order_by(AccountExport.id.desc()).limit(20))).all()
    return [_job(row, now=now) for row in rows]


@router.get("/export/{export_id}/download")
async def download_export(
    export_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = await db.scalar(select(AccountExport).where(
        AccountExport.id == export_id,
        AccountExport.user_id == current_user.id,
        AccountExport.status == "ready",
        AccountExport.expires_at > utc_now_db(),
    ))
    if not row:
        raise HTTPException(404, "导出文件不存在或已过期")
    path = validated_export_file(int(current_user.id), int(row.id))
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404, "导出文件不存在或已过期")
    archive_kind = export_archive_kind(path)
    if archive_kind == "study_vault":
        safe_time = utc_now_db().strftime("%Y%m%d-%H%M")
        filename = f"maieutor-study-vault-{safe_time}.zip"
    elif archive_kind == "knowledge_wiki":
        safe_time = utc_now_db().strftime("%Y%m%d-%H%M")
        filename = f"maieutor-knowledge-wiki-{safe_time}.zip"
    else:
        safe_date = utc_now_db().strftime("%Y%m%d")
        safe_name = "".join(c for c in current_user.username if c.isascii() and c.isalnum())[:35] or str(current_user.id)
        filename = f"maieutor-export-{safe_name}-{safe_date}.zip"
    return FileResponse(
        path, media_type="application/zip",
        filename=filename,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


class DeleteOwnAccountRequest(BaseModel):
    password: str
    confirm_username: str


@router.post("/delete", status_code=202)
async def delete_own_account(
    body: DeleteOwnAccountRequest, response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "注销账号")
    # A password and exact-case username are both required. Wrong passwords
    # count toward the durable login throttle.
    if body.confirm_username != current_user.username:
        raise HTTPException(400, "输入的用户名不一致")
    _ensure_login_not_throttled(current_user.username, current_user)
    if not await run_in_threadpool(verify_password, body.password, current_user.hashed_password):
        await _record_account_login_failure(db, current_user)
        await db.commit()
        raise HTTPException(400, "当前密码不正确")
    user_id = int(current_user.id)
    # Auth's request-scoped DB read transaction must not hold a SQLite lock
    # while the deletion service acquires its own writer transaction.
    await db.rollback()
    intent = await start_deletion(user_id)
    account_deletion_runner.submit(
        user_id, lambda: resume_deletion(intent["deletion_id"])
    )
    response.delete_cookie(key=settings.AUTH_COOKIE_NAME, path="/")
    response.headers["Cache-Control"] = "no-store"
    return intent
