"""Per-user settings for ChatGPT chats synced through MCP."""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services.external_chat_settings_service import get_memory_source, set_memory_source

router = APIRouter()


class ExternalChatSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memory_source: Literal["internal", "mcp"]


@router.get("/settings")
async def get_external_chat_settings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    return {"memory_source": await get_memory_source(db, current_user.id)}


@router.put("/settings")
async def update_external_chat_settings(
    body: ExternalChatSettingsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    return {"memory_source": await set_memory_source(db, current_user.id, body.memory_source)}
