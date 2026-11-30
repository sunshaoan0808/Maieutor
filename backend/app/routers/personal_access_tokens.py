"""Connected apps: static-header MCP tokens for the signed-in account."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import personal_access_token_service as tokens
from app.services.oauth_service import SCOPE_READ, SCOPE_SYNC
from app.utils.demo_guard import ensure_not_locked_demo_account

router = APIRouter(prefix="/personal-tokens")
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class CreatePersonalToken(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[Literal["mnemox.read", "mnemox.sync", "mnemox.write"]] = Field(default_factory=lambda: [SCOPE_READ, SCOPE_SYNC], min_length=1)
    lifetime_days: Literal[0, 30, 90] = 90


@router.get("")
async def list_tokens(
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    return JSONResponse({"tokens": await tokens.list_personal_tokens(db, user_id=int(current_user.id))}, headers=_NO_STORE)


@router.post("", status_code=201)
async def create_token(
    payload: CreatePersonalToken,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "创建个人访问令牌")
    try:
        record, secret = await tokens.create_personal_token(
            db, user_id=int(current_user.id), name=payload.name,
            scopes=tuple(payload.scopes), lifetime_days=payload.lifetime_days,
        )
    except ValueError:
        raise HTTPException(status_code=422, detail="无效的连接令牌设置") from None
    return JSONResponse({**tokens.token_view(record), "token": secret}, status_code=201, headers=_NO_STORE)


@router.delete("/{token_id}")
async def revoke_token(
    token_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "管理个人访问令牌")
    if not await tokens.revoke_personal_token(db, user_id=int(current_user.id), token_id=token_id):
        raise HTTPException(status_code=404, detail="连接令牌不存在或已撤销")
    return JSONResponse({"ok": True}, headers=_NO_STORE)
