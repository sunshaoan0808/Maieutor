"""Reader-facing search inside one material's own text."""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.material import Material
from app.models.user import User
from app.services.material_search_service import search_material_content
from app.utils.ownership import get_owned_row

router = APIRouter()


class ContentSearchItem(BaseModel):
    index: int
    offset: int
    snippet: str
    page_no: Optional[int] = None


class ContentSearchResponse(BaseModel):
    query: str
    total: int
    items: List[ContentSearchItem] = []
    truncated: bool = False


@router.get("/{material_id}/search", response_model=ContentSearchResponse)
async def search_inside_material(
    material_id: int,
    q: str = "",
    limit: int = 20,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Search this owned material's extracted text literally (case-insensitive)."""
    material = await get_owned_row(
        db,
        Material,
        material_id,
        int(current_user.id),
        not_found_detail="资料不存在",
    )
    return search_material_content(
        material.content,
        q,
        limit=limit,
        offset=offset,
    )
