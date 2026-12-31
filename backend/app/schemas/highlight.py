"""Request/response schemas for material highlights."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.utils.utc import UtcDateTime


class HighlightCreate(BaseModel):
    quote: str = Field(min_length=1, description="选中文字，超过 2000 字符会截断")
    start_offset: int = -1
    end_offset: int = -1
    color: str = Field(default="amber", max_length=16)
    note: Optional[str] = None
    chapter_id: Optional[int] = None
    locator: Optional[str] = Field(default=None, max_length=2048, description="跨视图定位（JSON）")


class HighlightUpdate(BaseModel):
    color: Optional[str] = Field(default=None, max_length=16)
    note: Optional[str] = None


class HighlightItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    quote: str
    start_offset: int
    end_offset: int
    color: str
    note: Optional[str] = None
    chapter_id: Optional[int] = None
    locator: Optional[str] = None
    created_at: UtcDateTime


class HighlightList(BaseModel):
    items: list[HighlightItem]
