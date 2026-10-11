"""对话管理路由"""
import json
import logging
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, or_, func
from pydantic import BaseModel
from typing import Any, Optional, List

from app.database import get_db
from app.models.chat import ChatConversation, ChatMessage
from app.auth import get_current_user
from app.models.user import User
from app.utils.pydantic_compat import provided_model_fields

router = APIRouter()
logger = logging.getLogger(__name__)


def _parse_message_image_data(raw: Any) -> Optional[List[str]]:
    """Best-effort parse of stored image_data. Never fail conversation load for bad rows."""
    if raw is None:
        return None
    if isinstance(raw, list):
        return [str(item) for item in raw if item is not None]
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        logger.warning("Invalid chat_messages.image_data JSON; returning null")
        return None
    if isinstance(parsed, list):
        return [str(item) for item in parsed if item is not None]
    if isinstance(parsed, str) and parsed:
        return [parsed]
    return None


# ---- Schemas ----

class ConversationCreate(BaseModel):
    title: Optional[str] = "新对话"
    project_id: Optional[int] = None


class ConversationUpdate(BaseModel):
    title: Optional[str] = None
    project_id: Optional[int] = None
    is_pinned: Optional[bool] = None


class ConversationFork(BaseModel):
    title: Optional[str] = None
    up_to_index: Optional[int] = None


class ConversationMessageCreate(BaseModel):
    role: str
    content: str
    image_data: Optional[List[str]] = None


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    image_data: Optional[List[str]] = None
    status: str = "completed"
    turn_id: Optional[str] = None
    created_at: str

    model_config = {"from_attributes": True}


class ConversationOut(BaseModel):
    id: int
    title: str
    project_id: Optional[int] = None
    is_pinned: bool
    summary: Optional[str] = None
    created_at: str
    updated_at: str

    model_config = {"from_attributes": True}


class ConversationDetail(ConversationOut):
    messages: List[MessageOut] = []


# ---- Endpoints ----

@router.get("")
async def list_conversations(
    project_id: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """列出对话（支持按项目筛选和关键词搜索）"""
    query = select(ChatConversation).where(ChatConversation.user_id == current_user.id)

    if project_id is not None:
        query = query.where(ChatConversation.project_id == project_id)

    if search:
        # 搜索对话标题或消息内容
        keyword = f"%{search}%"
        query = query.outerjoin(ChatMessage).where(
            or_(
                ChatConversation.title.ilike(keyword),
                ChatMessage.content.ilike(keyword),
            )
        ).distinct()

    query = query.order_by(desc(ChatConversation.is_pinned), desc(ChatConversation.updated_at))
    query = query.offset(skip).limit(limit)

    result = await db.execute(query)
    conversations = result.scalars().all()

    out = []
    keyword = (search or "").strip()
    for c in conversations:
        matched_preview = None
        if keyword:
            msg_result = await db.execute(
                select(ChatMessage)
                .where(
                    ChatMessage.conversation_id == c.id,
                    ChatMessage.content.ilike(f"%{keyword}%"),
                )
                .order_by(ChatMessage.id.desc())
                .limit(1)
            )
            m = msg_result.scalar_one_or_none()
            if m and m.content:
                text = m.content.replace("\n", " ").strip()
                idx = text.lower().find(keyword.lower())
                if idx >= 0:
                    start = max(0, idx - 20)
                    end = min(len(text), idx + len(keyword) + 40)
                    matched_preview = text[start:end]
                else:
                    matched_preview = text[:60]

        out.append(
            {
                "id": c.id,
                "title": c.title,
                "project_id": c.project_id,
                "is_pinned": c.is_pinned,
                "summary": c.summary,
                "matched_preview": matched_preview,
                "created_at": str(c.created_at or ""),
                "updated_at": str(c.updated_at or ""),
            }
        )

    return out


@router.post("")
async def create_conversation(
    body: ConversationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """创建新对话"""
    conv = ChatConversation(
        user_id=current_user.id,
        title=body.title or "新对话",
        project_id=body.project_id,
    )
    db.add(conv)
    await db.flush()
    await db.refresh(conv)
    return {
        "id": conv.id,
        "title": conv.title,
        "project_id": conv.project_id,
        "is_pinned": conv.is_pinned,
        "created_at": str(conv.created_at or ""),
        "updated_at": str(conv.updated_at or ""),
    }


@router.get("/{conversation_id}")
async def get_conversation(
    conversation_id: int,
    limit: int = Query(100, ge=1, le=500, description="消息数量限制"),
    offset: int = Query(0, ge=0, description="消息偏移量"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取对话详情（含消息，支持分页）"""
    result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="对话不存在")

    # 添加分页支持，避免长对话加载过多消息
    msg_result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.id)
        .limit(limit)
        .offset(offset)
    )
    messages = msg_result.scalars().all()
    
    # 获取消息总数用于前端分页
    count_result = await db.execute(
        select(func.count(ChatMessage.id)).where(ChatMessage.conversation_id == conversation_id)
    )
    total_messages = count_result.scalar() or 0

    return {
        "id": conv.id,
        "title": conv.title,
        "project_id": conv.project_id,
        "is_pinned": conv.is_pinned,
        "summary": conv.summary,
        "created_at": str(conv.created_at or ""),
        "updated_at": str(conv.updated_at or ""),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "image_data": _parse_message_image_data(m.image_data),
                "status": m.status, "turn_id": m.turn_id,
                "created_at": str(m.created_at or ""),
            }
            for m in messages
        ],
        "total_messages": total_messages,
        "limit": limit,
        "offset": offset,
    }


@router.post("/{conversation_id}/messages")
async def append_conversation_messages(
    conversation_id: int,
    body: List[ConversationMessageCreate],
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """追加已经在前端完成的对话消息，例如 Agent 确认写入结果。"""
    result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="对话不存在")

    created = []
    for item in body[:20]:
        role = (item.role or "").strip()
        content = (item.content or "").strip()
        if role not in {"user", "assistant"} or not content:
            raise HTTPException(status_code=400, detail="消息角色或内容无效")
        msg = ChatMessage(
            conversation_id=conversation_id,
            role=role,
            content=content,
            image_data=json.dumps(item.image_data, ensure_ascii=False) if item.image_data else None,
        )
        db.add(msg)
        await db.flush()
        await db.refresh(msg)
        created.append(
            {
                "id": msg.id,
                "role": msg.role,
                "content": msg.content,
                "image_data": item.image_data,
                "created_at": str(msg.created_at or ""),
            }
        )
        if conv.title == "新对话" and role == "user":
            conv.title = content[:50]
        conv.updated_at = datetime.now()

    await db.flush()
    return {"messages": created}


@router.put("/{conversation_id}")
async def update_conversation(
    conversation_id: int,
    body: ConversationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """更新对话"""
    result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="对话不存在")

    fields_set = provided_model_fields(body)

    if body.title is not None:
        conv.title = body.title
    if "project_id" in fields_set:
        conv.project_id = body.project_id
    if body.is_pinned is not None:
        conv.is_pinned = body.is_pinned

    await db.flush()
    await db.refresh(conv)
    return {
        "id": conv.id,
        "title": conv.title,
        "project_id": conv.project_id,
        "is_pinned": conv.is_pinned,
        "created_at": str(conv.created_at or ""),
        "updated_at": str(conv.updated_at or ""),
    }


@router.post("/{conversation_id}/fork")
async def fork_conversation(
    conversation_id: int,
    body: ConversationFork,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """复制当前对话到指定消息位置，用于编辑历史消息和创建分支。"""
    result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    source = result.scalar_one_or_none()
    if not source:
        raise HTTPException(status_code=404, detail="对话不存在")

    msg_result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.id)
    )
    source_messages = msg_result.scalars().all()
    if body.up_to_index is None:
        messages_to_copy = source_messages
    else:
        copy_count = max(0, min(len(source_messages), body.up_to_index + 1))
        messages_to_copy = source_messages[:copy_count]

    fork = ChatConversation(
        user_id=current_user.id,
        title=body.title or f"{source.title or '新对话'} 的分支",
        project_id=source.project_id,
        summary=source.summary if body.up_to_index is None else None,
    )
    db.add(fork)
    await db.flush()

    for msg in messages_to_copy:
        db.add(ChatMessage(
            conversation_id=fork.id,
            role=msg.role,
            content=msg.content,
            image_data=msg.image_data,
            status=msg.status,
        ))

    await db.flush()
    await db.refresh(fork)
    return {
        "id": fork.id,
        "title": fork.title,
        "project_id": fork.project_id,
        "is_pinned": fork.is_pinned,
        "summary": fork.summary,
        "created_at": str(fork.created_at or ""),
        "updated_at": str(fork.updated_at or ""),
    }


@router.delete("/{conversation_id}")
async def delete_conversation(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除对话及其消息"""
    from app.utils.mutation_lock import lock_user_mutation
    from app.models.external_chat import ExternalChatSession

    await lock_user_mutation(db, current_user.id)
    result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="对话不存在")

    mapping = await db.scalar(select(ExternalChatSession).where(
        ExternalChatSession.conversation_id == conversation_id,
        ExternalChatSession.user_id == current_user.id,
    ).with_for_update())
    if mapping:
        mapping.status = "deleted"
    await db.delete(conv)
    return {"ok": True}
