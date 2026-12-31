"""对话管理路由"""
from app.services.chat_titles import is_placeholder_title
from app.services.chat_replacement import STAGING, discard_lesson_projection as _discard_lesson_projection
from app.utils.utc import to_utc_iso, utc_now_db
import hashlib
import json
import logging
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, or_, func, delete, update
from pydantic import BaseModel, Field
from typing import Any, Optional, List, Literal

from app.config import settings
from app.database import get_db
from app.models.chat_ui_block import ChatUIBlock
from app.services.chat_question_sets import CreateQuestionSet, blocks_for_messages, create_question_set
from app.models.chat import ChatConversation, ChatMessage, ChatToolCall, ChatTurn, ChatProject
from app.models.material import Chapter, Material
from app.models.memory import ChatMemoryEvent, ConversationSummary, UserMemory
from app.models.coach import CoachPreference
from app.auth import get_current_user
from app.models.user import User
from app.utils.error_safety import safe_exception_summary
from app.utils.pydantic_compat import provided_model_fields

router = APIRouter()
logger = logging.getLogger(__name__)


async def _resolve_owned_material_chapter(
    db: AsyncSession,
    user_id: int,
    material_id: Optional[int],
    chapter_id: Optional[int],
) -> tuple[Optional[int], Optional[int]]:
    """Validate material/chapter ownership for a conversation binding."""
    resolved_material_id = material_id
    resolved_chapter_id = chapter_id
    if resolved_chapter_id is not None:
        row = (await db.execute(
            select(Chapter.id, Chapter.material_id)
            .join(Material, Material.id == Chapter.material_id)
            .where(Chapter.id == resolved_chapter_id, Material.user_id == user_id)
        )).first()
        if row is None:
            raise HTTPException(status_code=404, detail="章节不存在")
        if resolved_material_id is not None and resolved_material_id != row.material_id:
            raise HTTPException(status_code=400, detail="章节与所选资料不匹配")
        resolved_material_id = row.material_id
    elif resolved_material_id is not None:
        mat = await db.scalar(select(Material.id).where(
            Material.id == resolved_material_id, Material.user_id == user_id,
        ))
        if mat is None:
            raise HTTPException(status_code=404, detail="资料不存在")
    return resolved_material_id, resolved_chapter_id


def _hydrate_turn_timeline(raw_timeline: Any, process_entries: List[dict]) -> Optional[List[dict]]:
    """Reconstruct interleaved thinking/text/tool segments from ChatTurn.timeline and ChatToolCall receipts."""
    if not raw_timeline:
        return None
    if isinstance(raw_timeline, str):
        try:
            parsed = json.loads(raw_timeline)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
    elif isinstance(raw_timeline, list):
        parsed = raw_timeline
    else:
        return None
    if not isinstance(parsed, list) or not parsed:
        return None

    step_by_call_id = {
        str(step.get("call_id")): step
        for step in process_entries
        if isinstance(step, dict) and step.get("call_id")
    }
    used_call_ids: set[str] = set()
    hydrated: List[dict] = []
    for idx, item in enumerate(parsed):
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text":
            text = str(item.get("text") or "")
            if text:
                hydrated.append({"type": "text", "id": f"text-{idx}", "text": text})
        elif kind == "thinking":
            text = str(item.get("text") or "").strip()
            if text:
                hydrated.append({"type": "thinking", "id": f"thinking-{idx}", "text": text, "status": "done"})
        elif kind == "tools":
            call_ids = item.get("call_ids")
            if isinstance(call_ids, list):
                steps = []
                for cid in call_ids:
                    key = str(cid)
                    if key in step_by_call_id and key not in used_call_ids:
                        used_call_ids.add(key)
                        steps.append(step_by_call_id[key])
                if steps:
                    hydrated.append({"type": "tools", "id": f"tools-{idx}", "steps": steps})

    leftover = [
        step for step in process_entries
        if isinstance(step, dict) and str(step.get("call_id") or "") not in used_call_ids
    ]
    if leftover:
        hydrated.insert(0, {"type": "tools", "id": "tools-leftover", "steps": leftover})

    has_non_text = any(block.get("type") in ("tools", "thinking") for block in hydrated)
    return hydrated if has_non_text else None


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

StudyModeLiteral = Literal["guided", "diagnostic", "free"]


async def _resolve_owned_material_chapter(
    db: AsyncSession,
    user_id: int,
    material_id: Optional[int],
    chapter_id: Optional[int],
) -> tuple[Optional[int], Optional[int]]:
    resolved_material_id = material_id
    resolved_chapter_id = chapter_id
    if resolved_chapter_id is not None:
        row = (await db.execute(
            select(Chapter.id, Chapter.material_id)
            .join(Material, Material.id == Chapter.material_id)
            .where(Chapter.id == resolved_chapter_id, Material.user_id == user_id)
        )).first()
        if row is None:
            raise HTTPException(status_code=404, detail="章节不存在")
        if resolved_material_id is not None and resolved_material_id != row.material_id:
            raise HTTPException(status_code=400, detail="章节与所选资料不匹配")
        resolved_material_id = row.material_id
    elif resolved_material_id is not None:
        mat = await db.scalar(select(Material.id).where(
            Material.id == resolved_material_id, Material.user_id == user_id,
        ))
        if mat is None:
            raise HTTPException(status_code=404, detail="资料不存在")
    return resolved_material_id, resolved_chapter_id


class ConversationCreate(BaseModel):
    title: Optional[str] = None
    project_id: Optional[int] = None
    material_id: Optional[int] = None
    chapter_id: Optional[int] = None
    study_mode: Optional[StudyModeLiteral] = None


class ConversationUpdate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    project_id: Optional[int] = None
    material_id: Optional[int] = None
    chapter_id: Optional[int] = None
    study_mode: Optional[StudyModeLiteral] = None
    is_pinned: Optional[bool] = None
    is_archived: Optional[bool] = None


class ConversationFork(BaseModel):
    title: Optional[str] = None
    up_to_index: Optional[int] = None


class ConversationTruncate(BaseModel):
    keep_count: int = Field(..., ge=0)


class ConversationMessageCreate(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    image_data: Optional[List[str]] = Field(default=None, max_length=10)


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    image_data: Optional[List[str]] = None
    status: str = "completed"
    turn_id: Optional[str] = None
    variant_group_id: Optional[str] = None
    variant_index: int = 1
    variants: Optional[List[dict]] = None
    process: List[dict] = []
    memory_events: List[dict] = []
    drafts: List[dict] = []
    stop_reason: Optional[str] = None
    created_at: str

    model_config = {"from_attributes": True}


class ConversationOut(BaseModel):
    id: int
    title: str
    project_id: Optional[int] = None
    material_id: Optional[int] = None
    chapter_id: Optional[int] = None
    study_mode: Optional[str] = None
    is_pinned: bool
    is_archived: bool = False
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
    material_id: Optional[int] = None,
    chapter_id: Optional[int] = None,
    search: Optional[str] = Query(None),
    archived: bool = Query(False),
    unfiled: bool = Query(False),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """列出对话（支持按项目/资料/章节筛选和关键词搜索）"""
    query = select(ChatConversation).where(
        ChatConversation.user_id == current_user.id,
        ChatConversation.is_archived.is_(archived),
    )

    if project_id is not None:
        query = query.where(ChatConversation.project_id == project_id)
    elif unfiled:
        query = query.where(ChatConversation.project_id.is_(None))
    if material_id is not None:
        query = query.where(ChatConversation.material_id == material_id)
    if chapter_id is not None:
        query = query.where(ChatConversation.chapter_id == chapter_id)

    if search:
        # 搜索对话标题或消息内容
        keyword = f"%{search}%"
        query = query.outerjoin(ChatMessage).where(
            or_(
                ChatConversation.title.ilike(keyword),
                (ChatMessage.status != STAGING)
                & ChatMessage.is_active_variant.is_(True)
                & ChatMessage.content.ilike(keyword),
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
                    ChatMessage.status != STAGING,
                    ChatMessage.is_active_variant.is_(True),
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
                "material_id": c.material_id,
                "chapter_id": c.chapter_id,
                "study_mode": c.study_mode,
                "is_pinned": c.is_pinned,
                "is_archived": c.is_archived,
                "summary": c.summary,
                "matched_preview": matched_preview,
                "created_at": to_utc_iso(c.created_at) if c.created_at else "",
                "updated_at": to_utc_iso(c.updated_at) if c.updated_at else "",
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
    if body.project_id is not None:
        project = await db.scalar(select(ChatProject.id).where(
            ChatProject.id == body.project_id,
            ChatProject.user_id == current_user.id,
            ChatProject.is_archived.is_(False),
        ))
        if project is None:
            raise HTTPException(status_code=404, detail="项目不存在")
    resolved_material_id, resolved_chapter_id = await _resolve_owned_material_chapter(
        db, current_user.id, body.material_id, body.chapter_id,
    )
    conv = ChatConversation(
        user_id=current_user.id,
        title=body.title if body.title is not None else "",
        project_id=body.project_id,
        material_id=resolved_material_id,
        chapter_id=resolved_chapter_id,
        study_mode=body.study_mode,
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    response_payload = {
        "id": conv.id,
        "title": conv.title,
        "project_id": conv.project_id,
        "material_id": conv.material_id,
        "chapter_id": conv.chapter_id,
        "study_mode": conv.study_mode,
        "is_pinned": conv.is_pinned,
        "is_archived": conv.is_archived,
        "created_at": to_utc_iso(conv.created_at) if conv.created_at else "",
        "updated_at": to_utc_iso(conv.updated_at) if conv.updated_at else "",
    }
    if conv.chapter_id is not None and conv.material_id is not None:
        try:
            from app.services.chapter_prep_service import schedule_chapter_prefetch
            await schedule_chapter_prefetch(db, int(conv.material_id), int(conv.chapter_id), user_id=int(current_user.id))
        except Exception as exc:
            await db.rollback()
            logger.warning("创建对话触发章节预取调度失败: %s", safe_exception_summary(exc))
    return response_payload


class CoachConversationPrivacy(BaseModel):
    cross_conversation_enabled: bool = True
    max_tool_rounds: int = Field(default=30, ge=1, le=30)


class CoachConversationPrivacyUpdate(BaseModel):
    cross_conversation_enabled: bool = True
    max_tool_rounds: Optional[int] = Field(default=None, ge=1, le=30)


@router.get('/coach-privacy', response_model=CoachConversationPrivacy)
async def get_coach_conversation_privacy(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services.coach_conversation_search import cross_conversation_enabled
    row = await db.get(CoachPreference, current_user.id)
    return {'cross_conversation_enabled': await cross_conversation_enabled(db, current_user.id),
            'max_tool_rounds': row.max_tool_rounds if row else 30}


@router.put('/coach-privacy', response_model=CoachConversationPrivacy)
async def update_coach_conversation_privacy(
    body: CoachConversationPrivacyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = await db.get(CoachPreference, current_user.id)
    if row is None:
        from app.services.coach_preference_service import create_missing_preferences
        row = await create_missing_preferences(db, current_user.id)
    row.cross_conversation_enabled = body.cross_conversation_enabled
    if body.max_tool_rounds is not None:
        row.max_tool_rounds = body.max_tool_rounds
    await db.flush()
    return {'cross_conversation_enabled': row.cross_conversation_enabled,
            'max_tool_rounds': row.max_tool_rounds}


class UpdateMindmapUiBlockRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=120)
    root: dict[str, Any]
    relations: list[dict[str, Any]] = Field(default_factory=list, max_length=40)
    mermaid_source: str = Field(min_length=1, max_length=60000)
    node_count: Optional[int] = Field(default=None, ge=1, le=500)
    max_depth: Optional[int] = Field(default=None, ge=0, le=10)


@router.patch("/ui-blocks/{block_id}")
async def update_mindmap_ui_block(
    block_id: str,
    body: UpdateMindmapUiBlockRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """图形化编辑后保存对话内的交互式思维导图卡片，并同步沉淀新增概念边。"""
    block = await db.scalar(
        select(ChatUIBlock).where(
            ChatUIBlock.block_id == str(block_id),
            ChatUIBlock.user_id == current_user.id,
        )
    )
    if block is None:
        raise HTTPException(status_code=404, detail="思维导图卡片不存在")
    existing_payload = dict(block.payload or {})
    if existing_payload.get("kind") != "mindmap":
        raise HTTPException(status_code=400, detail="当前卡片不支持思维导图编辑")

    next_title = str(body.title or body.root.get("label") or existing_payload.get("title") or "思维导图").strip()[:120]
    next_payload = {
        **existing_payload,
        "title": next_title,
        "root": body.root,
        "relations": body.relations,
        "mermaid_source": body.mermaid_source,
    }
    if body.node_count is not None:
        next_payload["node_count"] = int(body.node_count)
    if body.max_depth is not None:
        next_payload["max_depth"] = int(body.max_depth)

    block.payload = next_payload
    block.version = int(block.version or 1) + 1

    conv = await db.get(ChatConversation, block.conversation_id)
    if conv is not None and int(conv.user_id) == int(current_user.id):
        conv.updated_at = utc_now_db()

    try:
        from app.services.mindmap_graph_service import harvest_mindmap_to_concept_graph

        async with db.begin_nested():
            await harvest_mindmap_to_concept_graph(
                db,
                user_id=int(current_user.id),
                root=body.root,
                relations=body.relations,
                material_id=next_payload.get("material_id"),
                chapter_id=next_payload.get("chapter_id"),
            )
    except Exception:
        pass

    await db.commit()
    return {"ok": True, "block_id": block.block_id, "version": block.version, "payload": next_payload}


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

    # 添加分页支持，避免长对话加载过多消息（仅加载当前激活版本，隐藏历史重试版本）
    msg_result = await db.execute(
        select(ChatMessage)
        .where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.status != STAGING,
            ChatMessage.is_active_variant.is_(True),
        )
        .order_by(ChatMessage.id)
        .limit(limit)
        .offset(offset)
    )
    messages = msg_result.scalars().all()

    # 获取消息总数用于前端分页
    count_result = await db.execute(
        select(func.count(ChatMessage.id)).where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.status != STAGING,
            ChatMessage.is_active_variant.is_(True),
        )
    )
    total_messages = count_result.scalar() or 0

    # 为含多版本的 assistant 消息加载同组全部兄弟版本（按 variant_index ASC, id ASC 排序）
    variant_group_ids = list({
        m.variant_group_id
        for m in messages
        if m.role == "assistant" and m.variant_group_id
    })
    siblings_by_group: dict[str, list[ChatMessage]] = {}
    all_assistant_messages: list[ChatMessage] = [m for m in messages if m.role == "assistant"]
    seen_assistant_ids: set[int] = {m.id for m in all_assistant_messages}
    if variant_group_ids:
        sibling_rows = (await db.scalars(
            select(ChatMessage)
            .where(
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.role == "assistant",
                ChatMessage.status != STAGING,
                ChatMessage.variant_group_id.in_(variant_group_ids),
            )
            .order_by(ChatMessage.variant_index.asc(), ChatMessage.id.asc())
        )).all()
        for sib in sibling_rows:
            if not sib.variant_group_id:
                continue
            siblings_by_group.setdefault(sib.variant_group_id, []).append(sib)
            if sib.id not in seen_assistant_ids:
                seen_assistant_ids.add(sib.id)
                all_assistant_messages.append(sib)

    reply_ids = [m.id for m in all_assistant_messages]
    from app.services.coach_chat_store import tool_process_for_messages
    process_by_message = await tool_process_for_messages(
        db, current_user.id, conversation_id, all_assistant_messages,
    )
    blocks_by_message = await blocks_for_messages(
        db, current_user.id, conversation_id, reply_ids,
        with_practice=True,
    )
    from app.services.coach_drafts import get_drafts_for_messages
    draft_by_message = await get_drafts_for_messages(
        db, current_user.id, conversation_id, reply_ids,
    )
    memory_events_by_message = {}
    if reply_ids:
        memory_events = (await db.execute(select(ChatMemoryEvent, UserMemory)
            .join(UserMemory, UserMemory.id == ChatMemoryEvent.memory_id)
            .where(ChatMemoryEvent.user_id == current_user.id,
                   UserMemory.user_id == current_user.id,
                   ChatMemoryEvent.conversation_id == conversation_id,
                   ChatMemoryEvent.message_id.in_(reply_ids)))).all()
        for event, memory in memory_events:
            memory_events_by_message.setdefault(event.message_id, []).append({
                'id': event.id, 'memory_id': memory.id, 'value': memory.memory_value,
                'action': event.action, 'status': memory.status,
                'review_status': memory.review_status, 'confirmed_by': memory.confirmed_by,
            })
    turn_ids = list({m.turn_id for m in all_assistant_messages if m.turn_id})
    stopped = {}
    timelines = {}
    consulted_by_turn = {}
    conversion_offers = {}
    roadmap_previews = {}
    if turn_ids:
        turns = (await db.scalars(select(ChatTurn).where(
            ChatTurn.user_id == current_user.id, ChatTurn.conversation_id == conversation_id,
            ChatTurn.id.in_(turn_ids)))).all()
        stopped = {item.id: item.stop_reason for item in turns if item.stop_reason}
        timelines = {item.id: item.timeline for item in turns if item.timeline}
        for item in turns:
            if not item.context_diagnostics:
                continue
            try:
                diag = json.loads(item.context_diagnostics)
            except (ValueError, TypeError):
                continue
            if isinstance(diag, dict):
                if item.status == 'completed' and diag.get('question_card_offer'):
                    conversion_offers[item.id] = diag['question_card_offer']
                if diag.get('roadmap_preview_path'):
                    roadmap_previews[item.id] = diag['roadmap_preview_path']
            raw_consulted = diag.get("consulted") if isinstance(diag, dict) else None
            if not isinstance(raw_consulted, dict):
                continue
            cleaned = {
                "materials": [x for x in (raw_consulted.get("materials") or []) if isinstance(x, dict)],
                "notes": [x for x in (raw_consulted.get("notes") or []) if isinstance(x, dict)],
                "memories": [x for x in (raw_consulted.get("memories") or []) if isinstance(x, dict)],
                "web": [x for x in (raw_consulted.get("web") or []) if isinstance(x, dict)],
            }
            if any(cleaned.values()):
                consulted_by_turn[item.id] = cleaned

    def _serialize_variant(v: ChatMessage) -> dict[str, Any]:
        v_process = process_by_message.get(v.id, [])
        v_timeline = (
            _hydrate_turn_timeline(timelines.get(v.turn_id), v_process)
            if v.turn_id
            else None
        )
        entry: dict[str, Any] = {
            "id": v.id,
            "variant_index": int(v.variant_index or 1),
            "is_active": bool(v.is_active_variant),
            "content": v.content,
            "status": v.status,
            "turn_id": v.turn_id,
            "ui_blocks": blocks_by_message.get(v.id, []),
            "process": v_process,
            "timeline": v_timeline,
            "consulted": consulted_by_turn.get(v.turn_id) if v.turn_id else None,
            "stop_reason": stopped.get(v.turn_id) if v.turn_id else None,
            "drafts": draft_by_message.get(v.id, []),
            "memory_events": memory_events_by_message.get(v.id, []),
            "created_at": to_utc_iso(v.created_at) if v.created_at else "",
        }
        if v.turn_id and v.turn_id in roadmap_previews:
            entry["roadmap_preview_path"] = roadmap_previews[v.turn_id]
        return entry

    def _variant_payload(m: ChatMessage) -> dict[str, Any]:
        if m.role != "assistant" or not m.variant_group_id:
            return {}
        siblings = siblings_by_group.get(m.variant_group_id) or []
        if len(siblings) <= 1:
            return {}
        return {
            "variant_group_id": m.variant_group_id,
            "variant_index": int(m.variant_index or 1),
            "variants": [_serialize_variant(v) for v in siblings],
        }

    return {
        "id": conv.id,
        "title": conv.title,
        "project_id": conv.project_id,
        "material_id": conv.material_id,
        "chapter_id": conv.chapter_id,
        "study_mode": conv.study_mode,
        "is_pinned": conv.is_pinned,
        "is_archived": conv.is_archived,
        "summary": conv.summary,
        "created_at": to_utc_iso(conv.created_at) if conv.created_at else "",
        "updated_at": to_utc_iso(conv.updated_at) if conv.updated_at else "",
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "image_data": _parse_message_image_data(m.image_data),
                "status": m.status, "turn_id": m.turn_id,
                **_variant_payload(m),
                **({"ui_blocks": blocks_by_message[m.id]} if m.id in blocks_by_message else {}),
                **({'question_card_available': True} if settings.CHAT_QUESTION_SETS_ENABLED and not conv.is_archived
                   and m.role == 'assistant' and m.status == 'completed' and m.id not in blocks_by_message
                   and m.turn_id in conversion_offers and conversion_offers[m.turn_id] ==
                   hashlib.sha256(m.content.encode()).hexdigest() else {}),
                **({'roadmap_preview_path': roadmap_previews[m.turn_id]}
                   if m.role == 'assistant' and m.turn_id in roadmap_previews else {}),
                "process": process_by_message.get(m.id, []),
                **({
                    "timeline": hydrated,
                } if m.role == "assistant" and m.turn_id and (hydrated := _hydrate_turn_timeline(
                    timelines.get(m.turn_id), process_by_message.get(m.id, []),
                )) else {}),
                **({
                    "consulted": consulted_by_turn[m.turn_id],
                } if m.role == "assistant" and m.turn_id and m.turn_id in consulted_by_turn else {}),
                "memory_events": memory_events_by_message.get(m.id, []),
                "drafts": draft_by_message.get(m.id, []),
                "stop_reason": stopped.get(m.turn_id),
                "created_at": to_utc_iso(m.created_at) if m.created_at else "",
            }
            for m in messages
        ],
        "total_messages": total_messages,
        "question_sets_available": settings.CHAT_QUESTION_SETS_ENABLED and not conv.is_archived,
        "limit": limit,
        "offset": offset,
    }


@router.post("/{conversation_id}/question-set")
async def append_question_set(
    conversation_id: int,
    body: CreateQuestionSet,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not settings.CHAT_QUESTION_SETS_ENABLED:
        raise HTTPException(404, "题卡功能未启用")
    message_id = await create_question_set(db, current_user.id, conversation_id, body)
    return {"message_id": message_id}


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
                "created_at": to_utc_iso(msg.created_at) if msg.created_at else "",
            }
        )
        if is_placeholder_title(conv.title) and role == "user":
            conv.title = content[:50]
        conv.updated_at = utc_now_db()

    if created and not conv.project_id and not conv.is_archived:
        from app.services.coach_idle_digest_worker import queue_desktop_lesson
        await queue_desktop_lesson(db, conv.user_id, conv.id, conv.updated_at)
    await db.flush()
    return {"messages": created}


@router.post("/{conversation_id}/messages/{message_id}/select-variant")
async def select_message_variant(
    conversation_id: int,
    message_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """在同一重试版本组中原子切换当前激活的回答版本。"""
    from app.utils.mutation_lock import lock_user_mutation

    await lock_user_mutation(db, current_user.id)
    conv = await db.scalar(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    if conv is None:
        raise HTTPException(status_code=404, detail="对话不存在")

    target = await db.scalar(
        select(ChatMessage).where(
            ChatMessage.id == message_id,
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.status != STAGING,
        )
    )
    if target is None:
        raise HTTPException(status_code=404, detail="消息不存在")
    if target.role != "assistant" or not target.variant_group_id:
        raise HTTPException(status_code=400, detail="该消息没有可切换的历史版本")

    group_rows = (await db.scalars(
        select(ChatMessage)
        .where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.variant_group_id == target.variant_group_id,
            ChatMessage.status != STAGING,
        )
        .order_by(ChatMessage.variant_index.asc(), ChatMessage.id.asc())
    )).all()
    if not any(row.role == "assistant" and row.id == target.id for row in group_rows):
        raise HTTPException(status_code=404, detail="消息不存在")

    matching_user_exists = any(
        row.role == "user" and row.variant_index == target.variant_index
        for row in group_rows
    )
    for row in group_rows:
        if row.role == "assistant":
            row.is_active_variant = row.id == target.id
        elif row.role == "user" and matching_user_exists:
            row.is_active_variant = row.variant_index == target.variant_index

    min_group_id = min(row.id for row in group_rows)
    summary = await db.scalar(
        select(ConversationSummary).where(
            ConversationSummary.user_id == current_user.id,
            ConversationSummary.conversation_id == conversation_id,
        )
    )
    if summary is not None and (summary.covers_until_message_id or 0) >= min_group_id:
        summary.compaction_summary = None
        summary.covers_until_message_id = None

    await db.flush()
    return {
        "ok": True,
        "active_message_id": target.id,
        "variant_group_id": target.variant_group_id,
        "variant_index": int(target.variant_index or 1),
    }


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

    old_scope = (conv.project_id, conv.material_id, conv.chapter_id)
    if body.title is not None:
        conv.title = body.title
    if "project_id" in fields_set:
        if body.project_id is not None:
            project = await db.scalar(select(ChatProject.id).where(
                ChatProject.id == body.project_id,
                ChatProject.user_id == current_user.id,
                ChatProject.is_archived.is_(False),
            ))
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
        conv.project_id = body.project_id
    if "material_id" in fields_set or "chapter_id" in fields_set:
        next_material = body.material_id if "material_id" in fields_set else conv.material_id
        next_chapter = body.chapter_id if "chapter_id" in fields_set else conv.chapter_id
        resolved_material, resolved_chapter = await _resolve_owned_material_chapter(
            db, current_user.id, next_material, next_chapter,
        )
        conv.material_id = resolved_material
        conv.chapter_id = resolved_chapter
    if "study_mode" in fields_set:
        conv.study_mode = body.study_mode
    if body.is_pinned is not None:
        conv.is_pinned = body.is_pinned
    if body.is_archived is not None:
        conv.is_archived = body.is_archived
    if old_scope != (conv.project_id, conv.material_id, conv.chapter_id):
        await _discard_lesson_projection(db, current_user.id, conversation_id)

    await db.commit()
    await db.refresh(conv)
    response_payload = {
        "id": conv.id,
        "title": conv.title,
        "project_id": conv.project_id,
        "material_id": conv.material_id,
        "chapter_id": conv.chapter_id,
        "study_mode": conv.study_mode,
        "is_pinned": conv.is_pinned,
        "is_archived": conv.is_archived,
        "created_at": to_utc_iso(conv.created_at) if conv.created_at else "",
        "updated_at": to_utc_iso(conv.updated_at) if conv.updated_at else "",
    }
    if (
        ("chapter_id" in fields_set or "material_id" in fields_set)
        and conv.chapter_id is not None
        and conv.material_id is not None
    ):
        try:
            from app.services.chapter_prep_service import schedule_chapter_prefetch
            await schedule_chapter_prefetch(db, int(conv.material_id), int(conv.chapter_id), user_id=int(current_user.id))
        except Exception as exc:
            await db.rollback()
            logger.warning("切换章节触发预取调度失败: %s", safe_exception_summary(exc))
    return response_payload


@router.post("/{conversation_id}/truncate")
async def truncate_conversation(
    conversation_id: int,
    body: ConversationTruncate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """已停用旧版原地截断接口：防止旧标签页在重试失败时直接删光历史记录。"""
    from app.utils.mutation_lock import lock_user_mutation

    await lock_user_mutation(db, current_user.id)
    conversation = await db.scalar(select(ChatConversation).where(
        ChatConversation.id == conversation_id,
        ChatConversation.user_id == current_user.id,
    ))
    if conversation is None:
        raise HTTPException(status_code=404, detail="对话不存在")
    raise HTTPException(
        status_code=409,
        detail="当前页面版本较旧，已阻止直接删除历史记录。请刷新页面后重新生成或新建分支。",
    )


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

    max_fork_messages = 2000
    fetch_limit = (
        max_fork_messages
        if body.up_to_index is None
        else max(0, min(body.up_to_index + 1, max_fork_messages))
    )
    msg_result = await db.execute(
        select(ChatMessage)
        .where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.status != STAGING,
            ChatMessage.is_active_variant.is_(True),
        )
        .order_by(ChatMessage.id)
        .limit(fetch_limit)
    )
    messages_to_copy = msg_result.scalars().all()

    raw_title = (body.title or f"{source.title or '新对话'} 的分支").strip()
    fork = ChatConversation(
        user_id=current_user.id,
        title=(raw_title or "新对话 的分支")[:200],
        project_id=source.project_id,
        material_id=source.material_id,
        chapter_id=source.chapter_id,
        study_mode=source.study_mode,
        # Forked histories need their own digest cursor; never reuse a summary
        # which may cover messages not present in this branch.
        summary=None,
    )
    db.add(fork)
    await db.flush()

    forked_messages = []
    for msg in messages_to_copy:
        copy = ChatMessage(
            conversation_id=fork.id,
            role=msg.role,
            content=msg.content,
            image_data=msg.image_data,
            status='interrupted' if msg.status == 'streaming' else msg.status,
        )
        db.add(copy)
        forked_messages.append((msg, copy))

    await db.flush()
    mapping = {original.id: clone.id for original, clone in forked_messages}
    if mapping:
        from app.models.learning_event import LearningEvent
        from app.services.chat_question_sets import _QSET_SOURCE, _QSET_SUBMITTED_EVENT

        submitted_blocks: set[tuple[int, str]] = set()
        ev_data = LearningEvent.event_data
        submission_rows = (await db.scalars(select(ev_data).where(
            LearningEvent.user_id == current_user.id,
            LearningEvent.source == _QSET_SOURCE,
            LearningEvent.event_type == _QSET_SUBMITTED_EVENT,
            ev_data["conversation_id"].as_integer() == conversation_id,
            ev_data["message_id"].as_integer().in_(set(mapping.keys())),
        ))).all()
        for data in submission_rows:
            if not isinstance(data, dict):
                continue
            src_mid = data.get("message_id")
            bid = data.get("block_id")
            if isinstance(src_mid, int) and isinstance(bid, str):
                submitted_blocks.add((src_mid, bid))

        blocks = await db.scalars(select(ChatUIBlock).where(
            ChatUIBlock.user_id == current_user.id,
            ChatUIBlock.conversation_id == conversation_id,
            ChatUIBlock.source_message_id.in_(mapping),
        ))
        for block in blocks:
            payload = block.payload if isinstance(block.payload, dict) else None
            # Do not clone an already-submitted question set into an unanswered
            # interactive card in the branch; the original answer lives in source.
            if (
                payload
                and payload.get("kind") == "question_set"
                and (int(block.source_message_id), str(block.block_id)) in submitted_blocks
            ):
                continue
            db.add(ChatUIBlock(
                user_id=current_user.id, conversation_id=fork.id,
                source_message_id=mapping[block.source_message_id], block_id=block.block_id,
                version=block.version, payload=block.payload,
            ))
    if mapping:
        original_receipts = (await db.scalars(select(ChatToolCall).where(
            ChatToolCall.user_id == current_user.id,
            ChatToolCall.conversation_id == conversation_id,
            ChatToolCall.message_id.in_(mapping.keys())))).all()
        for receipt in original_receipts:
            db.add(ChatToolCall(
                user_id=current_user.id, conversation_id=fork.id,
                message_id=mapping[receipt.message_id],
                turn_id=f'fork-{fork.id}-{receipt.message_id}',
                call_id=receipt.call_id, round=receipt.round, call_index=receipt.call_index,
                tool_name=receipt.tool_name, args=receipt.args, status=receipt.status,
                result_text=receipt.result_text, result_digest=receipt.result_digest,
                sources=receipt.sources, draft_id=None, duration_ms=receipt.duration_ms,
            ))
    await db.flush()
    await db.refresh(fork)
    return {
        "id": fork.id,
        "title": fork.title,
        "project_id": fork.project_id,
        "material_id": fork.material_id,
        "chapter_id": fork.chapter_id,
        "study_mode": fork.study_mode,
        "is_pinned": fork.is_pinned,
        "is_archived": fork.is_archived,
        "summary": fork.summary,
        "created_at": to_utc_iso(fork.created_at) if fork.created_at else "",
        "updated_at": to_utc_iso(fork.updated_at) if fork.updated_at else "",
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


@router.get("/{conversation_id}/settlement")
async def get_conversation_settlement_endpoint(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取当前会话已无损沉淀的卡片/错题与未结算消息数。"""
    from app.services.session_settlement_service import get_conversation_settlement

    res = await get_conversation_settlement(db, int(current_user.id), conversation_id)
    if res.get("status") == "missing":
        raise HTTPException(status_code=404, detail="对话不存在")
    return res


@router.post("/{conversation_id}/settle")
async def settle_conversation_endpoint(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """主动触发本节无损结算（读取原始消息终态，防误判、去重、支持撤回与章节状态刷新）。"""
    from app.services.session_settlement_service import settle_conversation_session
    from app.utils.ai_errors import classify_ai_failure

    try:
        res = await settle_conversation_session(
            db,
            int(current_user.id),
            conversation_id,
            trigger="manual",
        )
    except Exception as exc:
        failure = classify_ai_failure(exc)
        logger.warning("Manual session settlement failed conv=%s code=%s", conversation_id, failure.code)
        raise HTTPException(status_code=503, detail="AI 服务暂时不可用，请检查模型配置后重试") from None
    if res.get("status") == "missing":
        raise HTTPException(status_code=404, detail="对话不存在")
    return res


@router.get("/{conversation_id}/chapter-handoff")
async def get_chapter_handoff_endpoint(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取当前章节对话的跨窗口续接交接卡与长对话切窗提示。"""
    from app.services.chapter_continuation_service import get_conversation_chapter_handoff

    res = await get_conversation_chapter_handoff(
        db,
        user_id=int(current_user.id),
        conversation_id=conversation_id,
    )
    if res.get("status") == "missing":
        raise HTTPException(status_code=404, detail="对话不存在")
    return res


@router.post("/{conversation_id}/continue-chapter")
async def continue_chapter_endpoint(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """为同一章节开启清爽新对话窗口，自动结算并继承三层零失真上下文。"""
    from app.services.chapter_continuation_service import continue_chapter_in_new_window

    uid = int(current_user.id)
    deferred = settings.COACH_POST_LESSON_ENABLED
    res = await continue_chapter_in_new_window(
        db,
        user_id=uid,
        conversation_id=conversation_id,
        settle_first=not deferred,
    )
    if res.get("status") == "missing":
        raise HTTPException(status_code=404, detail="对话不存在")
    if res.get("status") == "no_chapter":
        raise HTTPException(status_code=400, detail="当前对话未绑定章节，无法开启章节续学窗口")
    if deferred:
        from sqlalchemy.ext.asyncio import async_sessionmaker
        from app.services.background_runner import chat_turn_enrichment_runner
        from app.services.chapter_mainline import teaching_message
        from app.services.coach_session_state import read_session_state
        from app.services.session_settlement_service import settle_conversation_session

        last_id = await db.scalar(select(func.max(ChatMessage.id)).where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.status.in_(('completed', 'interrupted')),
            ChatMessage.is_active_variant.is_(True),
            func.trim(ChatMessage.content) != '',
            teaching_message(),
        ))
        revision = (await read_session_state(db, uid, conversation_id))['revision']
        factory = async_sessionmaker(db.bind, expire_on_commit=False)
        await db.commit()
        if last_id:
            async def finish_handoff():
                async with factory() as worker:
                    await settle_conversation_session(
                        worker, uid, conversation_id, trigger='handoff',
                        boundary=(uid, conversation_id, last_id, revision),
                    )
                    await worker.commit()

            chat_turn_enrichment_runner.submit(('conversation', uid, conversation_id), finish_handoff)
    return res
