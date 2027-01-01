"""阅读进度 / 书签 / 批注路由（自 materials.py 拆出，切片 2：纯搬移，行为零变更）。"""
from fastapi import Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from ..auth import get_current_user
from ..database import get_db
from ..models.material import Material
from ..models.reading_state import MaterialReadingProgress
from ..models.user import User
from ..services import reading_state_service
from ..utils.ownership import get_owned_row
from ..utils.utc import UtcDateTime

from fastapi import APIRouter

router = APIRouter()


# ---------------------------------------------------------------------------
# Reader state: 阅读进度 / 书签 / 批注（owner-scoped）
# ---------------------------------------------------------------------------


class ProgressUpdate(BaseModel):
    """PUT 阅读进度的请求体；锚点字段可选，用于正文变更后重新定位。"""

    offset: int = 0
    percent: float = 0
    chapter_title: Optional[str] = None
    quote: Optional[str] = Field(default=None, description="停驻处原文片段，超过 240 字符截断")
    quote_prefix: Optional[str] = Field(default=None, max_length=200, description="前文片段，超过 80 字符截断")
    quote_suffix: Optional[str] = Field(default=None, max_length=200, description="后文片段，超过 80 字符截断")
    content_hash: Optional[str] = Field(default=None, max_length=64, description="正文指纹，非十六进制字符会被丢弃")
    device_id: Optional[str] = Field(default=None, max_length=64)
    mode: Optional[str] = Field(default=None, description="阅读模式：text=字符偏移，pdf=页码存 offset，epub=章节序号")
    locator: Optional[str] = Field(default=None, max_length=2048, description="视图内精确位置（JSON）")


class ProgressItem(BaseModel):
    """阅读进度响应；没有记录时各项为零值、updated_at 为 null。"""

    material_id: int
    offset: int
    percent: float
    chapter_title: Optional[str] = None
    quote: Optional[str] = None
    quote_prefix: Optional[str] = None
    quote_suffix: Optional[str] = None
    content_hash: Optional[str] = None
    device_id: Optional[str] = None
    mode: Optional[str] = None
    locator: Optional[str] = None
    updated_at: Optional[UtcDateTime] = None


class BookmarkCreate(BaseModel):
    """新建书签的请求体；锚点字段可选。"""

    offset: int = 0
    percent: float = 0
    label: Optional[str] = None
    chapter_title: Optional[str] = Field(default=None, max_length=200)
    quote: Optional[str] = Field(default=None, description="书签处片段，超过 240 字符截断")
    quote_prefix: Optional[str] = Field(default=None, max_length=200, description="前文片段，超过 80 字符截断")
    quote_suffix: Optional[str] = Field(default=None, max_length=200, description="后文片段，超过 80 字符截断")
    content_hash: Optional[str] = Field(default=None, max_length=40)
    locator: Optional[str] = Field(default=None, max_length=2048, description="跨视图定位（JSON）")


class BookmarkItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    offset: int
    percent: float
    label: Optional[str] = None
    chapter_title: Optional[str] = None
    quote: Optional[str] = None
    quote_prefix: Optional[str] = None
    quote_suffix: Optional[str] = None
    content_hash: Optional[str] = None
    locator: Optional[str] = None
    created_at: UtcDateTime


class BookmarkList(BaseModel):
    items: list[BookmarkItem]


class AnnotationCreate(BaseModel):
    """新建批注的请求体。"""

    quote: str = Field(min_length=1, description="选中文字，超过 2000 字符会截断")
    start_offset: int = -1
    end_offset: int = -1
    body: str = Field(min_length=1, description="批注正文，超过 5000 字符会截断")
    color: Optional[str] = Field(default=None, max_length=16)
    chapter_title: Optional[str] = Field(default=None, max_length=200)
    quote_prefix: Optional[str] = Field(default=None, max_length=200, description="前文片段，超过 80 字符截断")
    quote_suffix: Optional[str] = Field(default=None, max_length=200, description="后文片段，超过 80 字符截断")
    content_hash: Optional[str] = Field(default=None, max_length=40)
    locator: Optional[str] = Field(default=None, max_length=2048, description="跨视图定位（JSON）")


class AnnotationUpdate(BaseModel):
    body: Optional[str] = Field(default=None, description="批注正文，超过 5000 字符会截断")
    color: Optional[str] = Field(default=None, max_length=16)


class AnnotationItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    quote: str
    start_offset: int
    end_offset: int
    body: str
    color: str
    chapter_title: Optional[str] = None
    quote_prefix: Optional[str] = None
    quote_suffix: Optional[str] = None
    content_hash: Optional[str] = None
    locator: Optional[str] = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class AnnotationList(BaseModel):
    items: list[AnnotationItem]


def _progress_payload(
    material_id: int, row: Optional[MaterialReadingProgress]
) -> ProgressItem:
    """把记录（或缺失）统一成响应结构。"""
    if row is None:
        return ProgressItem(material_id=material_id, offset=0, percent=0.0)
    return ProgressItem(
        material_id=material_id,
        offset=int(row.offset or 0),
        percent=float(row.percent or 0),
        chapter_title=row.chapter_title,
        quote=row.quote,
        quote_prefix=row.quote_prefix,
        quote_suffix=row.quote_suffix,
        content_hash=row.content_hash,
        device_id=row.device_id,
        mode=row.mode,
        locator=row.locator,
        updated_at=row.updated_at,
    )


@router.get("/{material_id}/progress", response_model=ProgressItem)
async def get_material_progress(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """读取当前用户在某份资料上的阅读进度；从未读过时返回全零默认值。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    row = await reading_state_service.get_progress(
        db, user_id=user_id, material_id=material_id
    )
    return _progress_payload(material_id, row)


@router.put("/{material_id}/progress", response_model=ProgressItem)
async def put_material_progress(
    material_id: int,
    body: ProgressUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """写入（覆盖）阅读进度，同一用户同一资料只保留一条。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    row = await reading_state_service.upsert_progress(
        db,
        user_id=user_id,
        material_id=material_id,
        offset=body.offset,
        percent=body.percent,
        chapter_title=body.chapter_title,
        quote=body.quote,
        quote_prefix=body.quote_prefix,
        quote_suffix=body.quote_suffix,
        content_hash=body.content_hash,
        device_id=body.device_id,
        mode=body.mode,
        locator=body.locator,
    )
    return _progress_payload(material_id, row)


@router.get("/{material_id}/bookmarks", response_model=BookmarkList)
async def list_material_bookmarks(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """按 offset 升序列出当前用户在某份资料上的书签。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    rows = await reading_state_service.list_bookmarks(
        db, user_id=user_id, material_id=material_id
    )
    return BookmarkList(items=[BookmarkItem.model_validate(row) for row in rows])


@router.post("/{material_id}/bookmarks", response_model=BookmarkItem, status_code=201)
async def create_material_bookmark(
    material_id: int,
    body: BookmarkCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """为当前用户自己的资料新增一条书签。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    row = await reading_state_service.create_bookmark(
        db,
        user_id=user_id,
        material_id=material_id,
        offset=body.offset,
        percent=body.percent,
        label=body.label,
        chapter_title=body.chapter_title,
        quote=body.quote,
        quote_prefix=body.quote_prefix,
        quote_suffix=body.quote_suffix,
        content_hash=body.content_hash,
        locator=body.locator,
    )
    return BookmarkItem.model_validate(row)


@router.delete("/bookmarks/{bookmark_id}", status_code=204)
async def delete_material_bookmark(
    bookmark_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除一条书签；别人的书签按不存在处理（404）。"""
    deleted = await reading_state_service.delete_bookmark(
        db, user_id=int(current_user.id), bookmark_id=bookmark_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="书签不存在")
    return Response(status_code=204)


@router.get("/{material_id}/annotations", response_model=AnnotationList)
async def list_material_annotations(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """按 start_offset 升序列出当前用户在某份资料上的批注。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    rows = await reading_state_service.list_annotations(
        db, user_id=user_id, material_id=material_id
    )
    return AnnotationList(items=[AnnotationItem.model_validate(row) for row in rows])


@router.post("/{material_id}/annotations", response_model=AnnotationItem, status_code=201)
async def create_material_annotation(
    material_id: int,
    body: AnnotationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """为当前用户自己的资料新增一条批注。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    row = await reading_state_service.create_annotation(
        db,
        user_id=user_id,
        material_id=material_id,
        quote=body.quote,
        body=body.body,
        start_offset=body.start_offset,
        end_offset=body.end_offset,
        color=body.color,
        chapter_title=body.chapter_title,
        quote_prefix=body.quote_prefix,
        quote_suffix=body.quote_suffix,
        content_hash=body.content_hash,
        locator=body.locator,
    )
    return AnnotationItem.model_validate(row)


@router.patch("/annotations/{annotation_id}", response_model=AnnotationItem)
async def update_material_annotation(
    annotation_id: int,
    body: AnnotationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """修改一条批注的正文/颜色；别人的批注按不存在处理（404）。"""
    row = await reading_state_service.update_annotation(
        db,
        user_id=int(current_user.id),
        annotation_id=annotation_id,
        fields=body.model_dump(exclude_unset=True),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="批注不存在")
    return AnnotationItem.model_validate(row)


@router.delete("/annotations/{annotation_id}", status_code=204)
async def delete_material_annotation(
    annotation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除一条批注；别人的批注按不存在处理（404）。"""
    deleted = await reading_state_service.delete_annotation(
        db, user_id=int(current_user.id), annotation_id=annotation_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="批注不存在")
    return Response(status_code=204)
