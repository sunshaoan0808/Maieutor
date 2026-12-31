"""知识 Wiki 增量回写 Obsidian Vault 路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.middleware.security import is_local_request
from app.models.user import User
from app.services.knowledge_wiki_vault import (
    KnowledgeWikiVaultError,
    sync_wiki_vault,
)
from app.utils.error_safety import redact_sensitive_text

router = APIRouter()


class WikiVaultSyncRequest(BaseModel):
    vault_path: str = Field(min_length=1, max_length=512)
    subdir: str = "Maieutor-Wiki"
    dry_run: bool = False


@router.post("/vault-sync")
async def sync_knowledge_wiki_vault(
    body: WikiVaultSyncRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """把当前用户的知识 Wiki 增量回写到 Vault 的指定子目录。"""
    try:
        return await sync_wiki_vault(
            db,
            int(current_user.id),
            body.vault_path,
            local_request=is_local_request(request),
            subdir=body.subdir,
            dry_run=body.dry_run,
        )
    except KnowledgeWikiVaultError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(exc)) from exc
