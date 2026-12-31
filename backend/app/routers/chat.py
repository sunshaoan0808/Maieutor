"""AI 对话路由"""
import asyncio
import base64
import binascii
from dataclasses import dataclass, replace
import json
import logging
import re
from uuid import UUID, uuid4
import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy import select, desc, or_
from pydantic import BaseModel, Field, PrivateAttr
from typing import Any, Iterable, List, Optional, Literal, Sequence

from app.services.chat_skill_service import resolve_chat_skill_for_user, selected_skill_system_appendix
from app.services.chat_progress import chat_request_hash, save_chat_progress
from app.services.chat_delivery import (
    action_response, attach_after_explanation, convert_offered_question, delivery_events, guard_lesson_stream,
    offer_candidate, requested_action, sse, without_extra_request,
)
from app.services.question_action import QuestionAction, question_guidance, question_intent
from app.services.chat_stream_pump import TurnTimelineRecorder, pump_durable_chunks
from app.services.chat_tool_dispatch import (
    build_coach_tool_dispatcher,
    build_durable_tool_receipt,
    learner_turn_used,
    lesson_tools,
    resolve_turn_tool_capabilities,
)
from app.services.chat_turn_persistence import (
    CORRECTION_MARKERS,
    SQLITE_LOCK_RETRY_DELAYS,
    detect_and_create_wrong_questions,
    enrich_streamed_chat_turn,
    is_sqlite_database_locked,
    persist_streamed_chat_turn,
    persist_streamed_chat_turn_once,
)
from app.database import get_db
from app.i18n import language_instruction, request_locale, t, user_locale
from app.ai.factory import AIProviderFactory
from app.services.retrieval_router import RetrievalRouter
from app.services.material_image_service import list_material_images, rewrite_material_image_links
from app.models.material import Material
from app.models.chat import (
    ChatConversation,
    ChatMessage as ChatMessageModel,
    ChatToolCall,
    ChatProject,
    ChatProjectMaterial,
)
from app.models.session import Conversation as StudyConversation, StudySession
from app.services.memory_service import (
    detect_progress_feedback,
    get_conversation_summary_text,
)
from app.services.context_builder import (
    CONTEXT_INSTRUCTION,
    ContextBuilder,
    ContextBundle,
    add_personal_context,
    estimate_tokens,
)
from app.services.learning_session_context import build_learning_session_context
from app.services.learning_intent import TurnIntent, parse_turn_constraints
from app.services.explanation_scope import (
    SCOPE_PROMPTS, explanation_scope, requested_brief_answer, requests_visual, visual_worth_considering,
)
from app.services.g7_chat_service import ChatTeachingTurn, prepare_feedback, record_chat_receipt, turn_metadata
from app.services.prompt_assembler import (
    DEFAULT_SESSION_CONTEXT_BYTE_BUDGET,
    MOVE_POLICY_MODULES,
    RESTRICTED_TOOL_MOVES,
    PromptAssembler,
    PromptFragment,
    TrimDiagnostic,
    build_safe_fallback_prompt,
    retest_route,
    verify_assembled_prompt,
)
from app.services.teaching_policy_service import (
    COACH_SYSTEM_PROMPT,
    resolve_policy_tool_modules,
)
from app.services.context_policy import request_for_user
from app.services.note_context_service import (
    search_note_context,
    to_note_context_indicators,
)
from app.services.search_settings_service import get_search_settings_dict
from app.services.web_search import search_web

from app.config import settings
from app.auth import get_current_user
from app.models.user import User
from app.utils.ai_errors import classify_ai_failure
from app.services.model_availability_service import (
    clear_unavailable_model_isolated,
    record_model_unavailable_isolated,
    should_mark_model_unavailable,
)
from app.utils.error_safety import safe_exception_summary
from app.utils.prompt_safety import wrap_untrusted_context
from app.utils.utc import utc_now_db

logger = logging.getLogger(__name__)

_SQLITE_LOCK_RETRY_DELAYS = SQLITE_LOCK_RETRY_DELAYS
# Keep every yielded text frame durable before emission while batching DB
# checkpoints at ~80ms / 128 chars so Postgres commits stay lightweight and
# never stall streaming cadence.
_PROGRESS_FLUSH_INTERVAL_SECONDS = 0.08
_PROGRESS_FLUSH_MAX_CHARS = 128
_SSE_TEXT_MAX_CHARS = 32
from app.services.chat_prompt_assembly import (  # noqa: F401  (re-export for routers/tests)
    WEB_SEARCH_MODE_AUTO,
    WEB_SEARCH_MODE_PROVIDER_HOSTED,
    WEB_SEARCH_MODE_APP_SEARCH,
    WEB_SEARCH_MODE_GROK_SUMMARY,
    WEB_SEARCH_MODE_TAVILY,
    WEB_SEARCH_MODE_LOCAL_FALLBACK,
    _WEB_SEARCH_MODES,
    _ChatPromptParts,
    _DEMO_FIRST,
    _SELF_DIRECTED,
    _EXPLANATION_ONLY,
    _OTHER_OPERATION,
    _message_text_for_token_budget,
    _estimate_message_tokens,
    _starting_with_user,
    _coach_current_time_line,
    _may_interrupt,
    _lesson_turn_policy,
    _controlled_lesson_reply,
    _controlled_diagnostics,
    _infer_turn_teaching_move,
    _compute_system_prompt_token_budget,
    _collect_upstream_session_trims,
    _log_prompt_assembly_diagnostics,
    assemble_chat_prompt_with_budget,
    _finalize_chat_context,
    _lower_chat_context_from_error,
    _stream_chat_with_context_retry,
    _trim_messages_for_context_budget,
)
_CORRECTION_MARKERS = CORRECTION_MARKERS
_is_sqlite_database_locked = is_sqlite_database_locked


async def _detect_and_create_wrong_questions(
    user_msg: str,
    ai_reply: str,
    conversation_id: int,
    db: AsyncSession,
    user_id: int,
    *,
    turn_id: str,
) -> None:
    """After a completed reply, propose evidence-backed mistakes for confirmation."""
    await detect_and_create_wrong_questions(
        user_msg,
        ai_reply,
        conversation_id,
        db,
        user_id,
        turn_id=turn_id,
        create_provider_fn=AIProviderFactory.create_provider,
    )


router = APIRouter()
from app.ai.base import close_provider_safely


@router.get('/tool-support')
async def coach_tool_support(
    provider_name: Optional[str] = None, model: Optional[str] = None,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    """Only provider metadata, not credentials, is returned."""
    provider = None
    try:
        from app.ai.tool_compat import provider_tools_available
        provider = await AIProviderFactory.create_provider(
            db=db, user_id=current_user.id, provider_name=provider_name,
            model=model, scenario='chat_main')
        supported = bool(provider.codec and provider.supports_tool_calling() and provider_tools_available(provider))
        return {'supports_tools': supported}
    except Exception:
        return {'supports_tools': False}
    finally:
        await close_provider_safely(provider)


class SteerTurnRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: Optional[int] = None


@router.post('/turns/{turn_id}/steer')
async def steer_chat_turn(
    turn_id: UUID,
    body: SteerTurnRequest,
    current_user: User = Depends(get_current_user),
):
    """Inject a mid-loop steering correction into an active owner-scoped turn."""
    clean = body.message.strip()
    if not clean:
        raise HTTPException(status_code=400, detail="纠偏消息不能为空")
    from app.services.turn_steering import try_steer_active_turn
    return try_steer_active_turn(
        str(turn_id),
        user_id=int(current_user.id),
        message=clean,
        conversation_id=body.conversation_id,
    )


class ActionDraftDecision(BaseModel):
    payload: Optional[dict] = None


@router.post('/action-drafts/{draft_id}/confirm')
async def confirm_chat_action_draft(
    draft_id: int, body: ActionDraftDecision,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services.coach_drafts import decide_action_draft
    return await decide_action_draft(
        db, int(current_user.id), draft_id, 'confirm', edited_payload=body.payload)


@router.post('/action-drafts/{draft_id}/dismiss')
async def dismiss_chat_action_draft(
    draft_id: int, db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services.coach_drafts import decide_action_draft
    return await decide_action_draft(db, int(current_user.id), draft_id, 'dismiss')


BASE_SYSTEM_PROMPT = (
    "你是一个专业的学习助手，帮助用户理解和掌握各种学科知识。"
    "请清晰、简洁地回答问题。如果涉及公式或代码，请使用 Markdown 格式。"
)

MAX_TOTAL_CHARS = 90000
MAX_FALLBACK_PER_MATERIAL_CHARS = 24000
AUTO_MATERIAL_LIMIT = 8


def _looks_like_read_materials_intent(message: str) -> bool:
    """判断用户是否在请求"读取资料库内容"类意图。"""
    text = (message or "").lower()
    if not text:
        return False

    material_words = [
        "资料",
        "资料库",
        "文档",
        "文件",
        "笔记",
        "教材",
        "material",
        "notes", "document", "file", "textbook",
    ]
    action_words = [
        "读",
        "读取",
        "结合",
        "根据",
        "参考",
        "总结",
        "梳理",
        "讲解",
        "解释",
        "复习",
        "read", "summarize", "explain", "review", "based on", "according to",
    ]

    has_material = any(w in text for w in material_words)
    has_action = any(w in text for w in action_words)
    return has_material and has_action


async def _detect_materials_from_message(message: str, db: AsyncSession, *, user_id: int) -> List[dict]:
    """从用户消息中自动检测提到的资料名称。

    返回 [{"id": int, "title": str}, ...] 按标题长度降序排列。
    """
    query = select(Material.id, Material.title).where(Material.user_id == user_id)
    result = await db.execute(query)
    rows = result.all()

    msg_lower = message.lower()
    matched = []
    for row in rows:
        title = row.title or ""
        if len(title) < 2:
            continue
        if title.lower() in msg_lower:
            matched.append({"id": row.id, "title": title})

    # 按标题长度降序（优先更具体的匹配）
    matched.sort(key=lambda x: len(x["title"]), reverse=True)
    return matched


async def _load_materials(ids: List[int], db: AsyncSession, user_id: int) -> List[dict]:
    """根据 ID 列表加载当前用户的资料内容，返回 [{"title": str, "content": str}, ...]"""
    if not ids:
        return []
    result = await db.execute(
        select(Material).where(Material.id.in_(ids), Material.user_id == user_id)
    )
    materials = result.scalars().all()
    # 保持传入 ids 的顺序
    mat_map = {m.id: m for m in materials}
    out = []
    for mid in ids:
        m = mat_map.get(mid)
        if m and (m.content or m.content_status in ("image", "partial") or
                  (m.file_type or "").lower() in {"png", "jpg", "jpeg", "gif", "webp", "svg"}):
            out.append({"id": m.id, "title": m.title, "content": m.content or "",
                        "file_type": m.file_type, "content_status": m.content_status})
    return out


async def _build_system_prompt_with_rag(
    message: str,
    material_ids: List[int],
    db: AsyncSession,
    user_id: int,
    *,
    context_builder: ContextBuilder | None = None,
    material_pages: dict[int, list[int]] | None = None,
) -> str:
    """构建 RAG 感知的系统提示词。

    小资料（< SMALL_MATERIAL_THRESHOLD 字符）全文注入；
    大资料使用 RAG 语义检索 top-k chunk。
    如果 RAG 不可用，回退到全文截断注入。
    """
    from app.utils.file_extract import extract_page_numbers

    if not material_ids:
        return BASE_SYSTEM_PROMPT

    materials_data = await _load_materials(material_ids, db, user_id=user_id)
    if not materials_data:
        return BASE_SYSTEM_PROMPT

    def record_pages(mat_id: Any, text: str | None) -> None:
        if material_pages is None or mat_id is None:
            return
        pages = extract_page_numbers(text, limit=5)
        if not pages:
            return
        try:
            key = int(mat_id)
        except (TypeError, ValueError):
            return
        bucket = material_pages.setdefault(key, [])
        for p in pages:
            if p not in bucket and len(bucket) < 5:
                bucket.append(p)

    threshold = settings.SMALL_MATERIAL_THRESHOLD

    small_materials = [m for m in materials_data if m.get("content_status") != "partial" and len(m["content"]) <= threshold]
    large_materials = [m for m in materials_data if m.get("content_status") == "partial" or len(m["content"]) > threshold]

    builder = context_builder if context_builder is not None else ContextBuilder()

    def add_fallback():
        remaining = MAX_TOTAL_CHARS
        for mat in large_materials:
            if remaining <= 0:
                break
            excerpt = mat["content"][:min(remaining, MAX_FALLBACK_PER_MATERIAL_CHARS)]
            remaining -= len(excerpt)
            record_pages(mat["id"], excerpt)
            builder.add(f"material:{mat['id']}", "material", {"title": mat["title"],
                "text": rewrite_material_image_links(int(mat["id"]), excerpt),
                "truncated": mat.get("content_status") == "partial" or len(excerpt) < len(mat["content"]),
                "content_status": mat.get("content_status"),
                "retrieval_mode": "fallback_excerpt"}, priority=85, truncatable=True)

    # 小资料：全文注入，但明确标记为不可信资料上下文，防止资料内 prompt injection 越权。
    for i, mat in enumerate(small_materials):
        record_pages(mat["id"], mat["content"])
        text = rewrite_material_image_links(int(mat["id"]), mat["content"])
        if not text and (mat.get("content_status") == "image" or
                         (mat.get("file_type") or "").lower() in {"png", "jpg", "jpeg", "gif", "webp", "svg"}):
            text = (f"资料标题：{mat['title']}\n类型：图片资料\n"
                    f"原图链接：/api/materials/{mat['id']}/file\n"
                    f"提示：可调用 inspect_material_image(material_id={mat['id']}) 查看图片内容，"
                    "或直接用 Markdown 引用该链接讲解。")
        builder.add(f"material:{mat['id']}", "material", {"title": mat["title"], "text": text},
            priority=85, truncatable=True)

    # 大资料：RAG 检索
    if large_materials and settings.RAG_ENABLED:
        try:
            retrieval_router = RetrievalRouter(db)
            large_ids = [m["id"] for m in large_materials]
            material_hits = await retrieval_router.search(
                message,
                user_id=user_id,
                source_types=("material",),
                material_ids=large_ids,
                top_k=max(1, int(getattr(settings, "RAG_TOP_K", 5))),
                load_level=1,
            )
            chunks = [hit.to_material_chunk() for hit in material_hits]
            if chunks:
                for index, chunk in enumerate(chunks):
                    chunk = dict(chunk)
                    record_pages(chunk.get("material_id"), chunk.get("text"))
                    if chunk.get("material_id") is not None:
                        chunk["text"] = rewrite_material_image_links(
                            int(chunk["material_id"]), chunk.get("text") or "")
                    source = chunk.get("chunk_id") or f"material:{chunk.get('material_id')}#chunk:{chunk.get('chunk_index', index)}"
                    builder.add(source, "material", chunk, version=chunk.get("source_version"), priority=85)
            else:
                # RAG 未命中，回退到截断注入
                add_fallback()
        except Exception as e:
            # RAG 失败，回退
            logger.warning("RAG 检索失败，回退到截断注入: %s", safe_exception_summary(e))
            add_fallback()
    elif large_materials:
        # RAG 未启用，回退
        add_fallback()

    # A small bounded inventory also exposes PDF figures and companion images
    # outside the retrieved excerpt. Discovery verifies files and ownership.
    image_budget = 12
    visible_material_text = "\n".join(
        str(item.content.get("text", "")) for item in builder.items
        if item.kind == "material" and isinstance(item.content, dict))
    for mat in materials_data:
        if image_budget <= 0:
            break
        if not mat["content"]:
            continue
        try:
            images = (await list_material_images(
                db, user_id=user_id, material_id=int(mat["id"]), include_dimensions=False))[:6]
        except Exception as exc:
            logger.debug("Optional material image inventory unavailable: %s", safe_exception_summary(exc))
            continue
        images = [item for item in images if item["url"] not in visible_material_text][:image_budget]
        if images:
            inventory = "可用原图清单：\n" + "\n".join(
                f"- {item.get('alt') or item.get('filename') or '配图'} -> {item['url']} "
                f"(material_id={mat['id']}, asset_path={item['asset_path']})"
                for item in images)
            builder.add(f"material:{mat['id']}:images", "material",
                        {"title": mat["title"], "text": inventory}, priority=85, truncatable=True)
            image_budget -= len(images)

    page_hint = ""
    if material_pages and any(material_pages.values()):
        page_hint = "\n资料片段中若包含 [第 N 页] 页码标记，引用具体内容时可用 [P.N] 标注出处页码，方便用户核对原文。"

    from app.services.material_image_prompt import MATERIAL_IMAGE_REFERENCE_RULE

    return (BASE_SYSTEM_PROMPT + page_hint + "\n" + MATERIAL_IMAGE_REFERENCE_RULE
            + ("\n" + builder.build().render() if context_builder is None else ""))


async def _get_material_briefs(ids: List[int], db: AsyncSession, user_id: int) -> List[dict]:
    """返回当前用户资料简要信息，供前端展示自动命中的资料标签。"""
    if not ids or not hasattr(db, "execute"):
        return []

    result = await db.execute(
        select(Material.id, Material.title).where(Material.id.in_(ids), Material.user_id == user_id)
    )
    rows = result.all()
    title_map = {r.id: r.title for r in rows}

    out = []
    for mid in ids:
        title = title_map.get(mid)
        if title:
            out.append({"id": mid, "title": title})
    return out


async def _lesson_source_hint(db, user_id: int, conversation_id: int) -> str:
    """Ground older, unbound windows without treating a retrieval hit as a switch."""
    reads = await db.scalars(select(ChatToolCall.args).where(
        ChatToolCall.user_id == user_id, ChatToolCall.conversation_id == conversation_id,
        ChatToolCall.tool_name == 'read_material', ChatToolCall.status.in_(('ok', 'cached')),
    ).order_by(ChatToolCall.id.desc()).limit(5))
    material_ids = []
    for raw in reads:
        try:
            mid = json.loads(raw)['material_id']
        except (ValueError, KeyError, TypeError):
            continue
        if type(mid) is int and 0 < mid <= 2147483647 and mid not in material_ids:
            material_ids.append(mid)
    if not material_ids:
        return ''
    titles = dict((await db.execute(select(Material.id, Material.title).where(
        Material.user_id == user_id, Material.id.in_(material_ids),
    ))).all())
    sources = [f'#{mid} {titles[mid][:100]}' for mid in material_ids if titles.get(mid)][:2]
    if not sources:
        return ''
    return '本窗近期读过的资料（仅作线索，不代表已选目标或进度）：' + '；'.join(sources)


async def _resolve_materials_and_build_prompt(
    message: str,
    manual_ids: List[int],
    conversation_id: Optional[int],
    db: AsyncSession,
    user_id: int,
    chat_mode: str = "normal",
    context_builder: ContextBuilder | None = None,
    browser_time_zone: str | None = None,
    learning_task_id: int | None = None,
    selected_skill: dict | None = None,
    include_practice_tools: bool = True,
    stream_lesson: bool = False,
    explicit_action: bool = False,
    block_questions: bool = False,
    requested_practice: QuestionAction | None = None,
    constraints: TurnIntent | None = None,
) -> tuple[str, List[dict], List[dict]]:
    """解析资料 ID 并构建系统提示词

    Returns:
        (system_prompt, detected_materials, auto_selected_materials)
    """
    project_id: Optional[int] = None
    project_material_ids: List[int] = []
    thread_id = None
    thread_material_id = None
    can_read_session_state = False
    if conversation_id:
        conv_result = await db.execute(
            select(ChatConversation).where(
                ChatConversation.id == conversation_id,
                ChatConversation.user_id == user_id,
            )
        )
        conv = conv_result.scalar_one_or_none()
        can_read_session_state = bool(conv and not conv.is_archived and not conv.project_id and not selected_skill
                                      and settings.COACH_POST_LESSON_ENABLED)
        # Empty windows may ask to resume the account's current lesson. An
        # existing conversation has its own scope, even without a formal goal.
        if conv and not conv.project_id and not learning_task_id:
            thread_material_id = conv.material_id
            if conv.material_id or conv.chapter_id or await db.scalar(select(ChatMessageModel.id).where(
                    ChatMessageModel.conversation_id == conversation_id,
                    ChatMessageModel.role == "assistant", ChatMessageModel.status == "completed").limit(1)):
                thread_id = conversation_id
        if conv and conv.project_id:
            project_id = conv.project_id
            assoc_result = await db.execute(
                select(ChatProjectMaterial.material_id)
                .join(Material, ChatProjectMaterial.material_id == Material.id)
                .where(
                    ChatProjectMaterial.project_id == conv.project_id,
                    Material.user_id == user_id,
                )
            )
            project_material_ids = [row[0] for row in assoc_result.all()]

    # 自动检测消息中提到的资料
    detected = [] if explicit_action and manual_ids else await _detect_materials_from_message(message, db, user_id=user_id)
    detected_ids = [d["id"] for d in detected]

    if project_id is not None:
        allowed_ids = set(project_material_ids)
        manual_ids = [mid for mid in manual_ids if mid in allowed_ids]
        detected_ids = [did for did in detected_ids if did in allowed_ids]

    # 合并去重
    all_ids = list(manual_ids)
    for did in detected_ids:
        if did not in all_ids:
            all_ids.append(did)

    # 自动注入：项目绑定资料
    auto_selected: List[dict] = []
    if not all_ids and project_id is not None:
        for pid in project_material_ids:
            if pid not in all_ids:
                all_ids.append(pid)
        if project_material_ids:
            auto_selected.extend(await _get_material_briefs(project_material_ids, db, user_id=user_id))

    # 自动注入：读取资料库意图
    if not explicit_action and not all_ids and _looks_like_read_materials_intent(message):
        recent_ids = await _get_recent_material_ids(db, user_id=user_id, project_id=project_id)
        for rid in recent_ids:
            if rid not in all_ids:
                all_ids.append(rid)
        if recent_ids:
            auto_selected.extend(await _get_material_briefs(recent_ids, db, user_id=user_id))

    # 构建 RAG 感知的系统提示
    shared_context = context_builder is not None
    context_builder = context_builder if context_builder is not None else ContextBuilder()
    material_pages: dict[int, list[int]] = {}
    system_prompt = BASE_SYSTEM_PROMPT if explicit_action else await _build_system_prompt_with_rag(
        message, all_ids, db, user_id=user_id,
        context_builder=context_builder, material_pages=material_pages,
    )
    if manual_ids:
        existing_brief_ids = {item["id"] for item in detected} | {item["id"] for item in auto_selected}
        missing_manual = [mid for mid in manual_ids if mid not in existing_brief_ids]
        if missing_manual:
            auto_selected.extend(await _get_material_briefs(missing_manual, db, user_id=user_id))
    for item in detected + auto_selected:
        pages = material_pages.get(int(item["id"]))
        if pages:
            item["pages"] = pages

    from app.services.material_image_prompt import MATERIAL_IMAGE_REFERENCE_RULE

    prompt_parts = _ChatPromptParts(
        chat_mode=chat_mode,
        project_id=project_id,
        message=message,
        base_prompt=BASE_SYSTEM_PROMPT,
        has_materials=bool(all_ids),
        page_hint=(
            "资料片段中若包含 [第 N 页] 页码标记，引用具体内容时可用 [P.N] 标注出处页码，方便用户核对原文。"
            if (material_pages and any(material_pages.values()))
            else ""
        ),
        material_image_rule=MATERIAL_IMAGE_REFERENCE_RULE if all_ids else "",
        include_practice_tools=include_practice_tools,
        block_questions=block_questions,
        requested_practice=requested_practice,
        constraints=constraints or parse_turn_constraints(message),
    )
    if explicit_action:
        # Resolve the same teaching restrictions, without adding personalization,
        # optional prep or another model call to an already selected product action.
        if project_id is None and chat_mode in ('normal', 'coach'):
            try:
                async with db.begin_nested():
                    prompt_parts.session_context = await build_learning_session_context(
                        db, user_id, task_id=learning_task_id, topic=message, skill=selected_skill,
                        conversation_id=thread_id)
            except Exception as exc:
                raise HTTPException(503, '学习上下文暂不可用，请稍后重试。') from exc
        setattr(context_builder, '_prompt_parts', prompt_parts)
        return system_prompt, detected, auto_selected

    # 根据 chat_mode 注入对应的用户自定义或默认 prompt
    try:
        from app.routers.prompt_templates import get_user_prompt, DEFAULT_PROMPTS
        mode_prompt = ""
        effective_mode_key = ""
        if chat_mode == "coach":
            effective_mode_key = "coach"
            mode_prompt = await get_user_prompt(db, user_id, "coach")
            system_prompt = mode_prompt + "\n" + system_prompt
        elif chat_mode in DEFAULT_PROMPTS:
            effective_mode_key = chat_mode
            mode_prompt = await get_user_prompt(db, user_id, chat_mode)
            system_prompt = mode_prompt + "\n" + system_prompt
        elif chat_mode == "normal":
            # normal 模式用 coach prompt 作为基础人格
            effective_mode_key = "coach"
            mode_prompt = await get_user_prompt(db, user_id, "coach")
            system_prompt = mode_prompt + "\n" + system_prompt
        if mode_prompt:
            prompt_parts.mode_prompt = mode_prompt
            prompt_parts.is_custom_mode_prompt = bool(
                effective_mode_key and mode_prompt != DEFAULT_PROMPTS.get(effective_mode_key, "")
            )
    except Exception as _mpe:
        logger.warning("模式 prompt 注入失败: %s", safe_exception_summary(_mpe))

    # 无感自动激活设置里的教学法模板（如用户在主对话自然说出费曼/苏格拉底/出题/复盘/计划等）
    if chat_mode in ("normal", "coach"):
        try:
            from app.services.prompt_intent_service import build_auto_activated_prompt_appendix
            explicit_skill_id = str(selected_skill.get("id") or "") if isinstance(selected_skill, dict) else None
            async with db.begin_nested():
                auto_appendix, activated_modes = await build_auto_activated_prompt_appendix(
                    db,
                    user_id=user_id,
                    message=message,
                    chat_mode=chat_mode,
                    conversation_id=conversation_id,
                    explicit_skill_id=explicit_skill_id or None,
                    constraints=prompt_parts.constraints,
                )
            if auto_appendix:
                prompt_parts.auto_appendix = auto_appendix
                system_prompt = system_prompt + auto_appendix
                logger.info(
                    "主对话已自动激活设置提示词模板 user=%s conv=%s modes=%s",
                    user_id,
                    conversation_id,
                    activated_modes,
                )
        except Exception as _ape:
            logger.warning("无感方法模板自动激活失败: %s", safe_exception_summary(_ape))

    # Structural retrieval and GROW continuation share the real main-chat path.
    if chat_mode in ("normal", "coach") and project_id is None:
        try:
            from app.services.coach_preference_service import get_or_create_coach_preferences
            from app.services.cross_domain_transfer_service import (
                find_cross_domain_transfer_bridges, build_transfer_prompt,
            )
            from app.services.metacognitive_synthesis_service import grow_conversation_context
            async with db.begin_nested():
                transfer_prefs = await get_or_create_coach_preferences(db, user_id)
                if transfer_prefs["cross_domain_transfer_enabled"]:
                    bridges = await find_cross_domain_transfer_bridges(
                        db, user_id, message=message, material_ids=all_ids,
                    )
                    transfer_block = build_transfer_prompt(bridges)
                    if transfer_block:
                        prompt_parts.transfer_prompt = transfer_block
                        system_prompt += transfer_block
                grow_block = await grow_conversation_context(db, user_id, conversation_id)
                if grow_block:
                    prompt_parts.grow_prompt = grow_block
                    system_prompt += grow_block
        except Exception as exc:
            logger.warning("结构迁移或觉察上下文暂不可用 error_type=%s", type(exc).__name__)

    # 记忆和摘要
    if chat_mode in ("normal", "coach") and project_id is None:
        try:
            from app.services.coach_action_service import silent_prep_context
            async with db.begin_nested():
                silent_context = await silent_prep_context(db, user_id)
            if silent_context:
                context_builder.add("coach:silent_prep", "state", silent_context, priority=62)
        except Exception as exc:
            logger.warning("静默备课上下文不可用 error_type=%s", type(exc).__name__)

    from app.services.coach_persona_service import COACH_SAFETY_RULES
    teaching = COACH_SYSTEM_PROMPT if chat_mode in ("normal", "coach") else ""
    system_prompt = COACH_SAFETY_RULES + "\n" + teaching + "\n" + system_prompt
    if teaching and project_id is None and chat_mode != "project":
        if can_read_session_state:
            try:
                from app.services.coach_session_state import read_session_state, session_state_short_view
                async with db.begin_nested():
                    state = await read_session_state(db, user_id, conversation_id)
                prompt_parts.session_state_revision = state['revision']
                if state.get('focus') or state.get('observations'):
                    prompt_parts.session_state_view = session_state_short_view(state)
                focus = state.get('focus') or {}
                prompt_parts.has_session_focus = bool(focus.get('scope'))
                prompt_parts.session_focus_query = focus.get('point') or focus.get('stop_point') or ''
                prompt_parts.session_switched = bool(focus.get('away_from_bound_scope'))
                if thread_id and not thread_material_id and not prompt_parts.has_session_focus:
                    async with db.begin_nested():
                        source_hint = await _lesson_source_hint(db, user_id, thread_id)
                    if source_hint:
                        prompt_parts.session_state_view = '\n'.join(filter(None, [source_hint, prompt_parts.session_state_view]))[:550]
            except Exception as exc:
                # Keep teaching from the transcript, but don't offer writes
                # against an unknown revision when a snapshot read failed.
                logger.warning('会话状态不可用 error_type=%s', type(exc).__name__)
        try:
            async with db.begin_nested():
                session_context = await build_learning_session_context(
                    db, user_id, task_id=learning_task_id, topic=message, skill=selected_skill,
                    conversation_id=thread_id, classroom_conversation_id=conversation_id if stream_lesson else None,
                    chat_constraints=prompt_parts.constraints if not selected_skill else None,
                    has_session_focus=prompt_parts.has_session_focus,
                )
            # Server-only binding for persistence; never a prompt or SSE source.
            session_context = dict(session_context)
            review = session_context.pop('classroom_review', None)
            prompt_parts.classroom_review = review if stream_lesson else None
            prompt_parts.session_context = session_context
            context_builder.add("learning_session:shared", "state", session_context,
                                version=session_context["context_version"], priority=86)
        except Exception as exc:
            logger.warning("学习会话上下文暂不可用 error_type=%s", type(exc).__name__)
        if prompt_parts.session_context:
            try:
                turn = turn_metadata(prompt_parts.session_context, prompt_parts.constraints.cleaned_text,
                                     conversation_id=conversation_id,
                                     material_id=thread_material_id)
                prompt_parts.g7_turn = turn
                inferred = _lesson_turn_policy(message, prompt_parts)
                if inferred['teaching_move'] == 'independent_check':
                    prompt_parts.mode_prompt = ''
                can_read_classroom = (
                    not selected_skill
                    and inferred['teaching_move'] not in ('pause', 'independent_check')
                    and not inferred['self_directed']
                )
                if can_read_classroom:
                    from app.services.practice_coaching import classroom_continuation, task_continuation
                    step = (session_context.get('recommended_next_step') or {}).get('kind')
                    active_task = (session_context.get('active_task') or {}).get('id')
                    async with db.begin_nested():
                        if thread_id:
                            prompt_parts.classroom_continuation = await classroom_continuation(
                                db,
                                user_id,
                                thread_id,
                                review_only=not inferred['allow_questions'],
                            )
                        if (inferred['allow_questions'] and not prompt_parts.classroom_continuation and active_task
                                and step in ('resume_handoff', 'continue_task') and not session_context.get('retest')):
                            prompt_parts.classroom_continuation = await task_continuation(db, user_id, active_task)
                if (not selected_skill and not inferred['self_directed']
                        and inferred['teaching_move'] not in ('pause', 'independent_check')
                        and session_context.get('scope_status') != 'choose_goal'):
                    async with db.begin_nested():
                        await prepare_feedback(db, user_id, turn, move=inferred['teaching_move'], message=message,
                                               corrections_only=not inferred['allow_questions'])
            except Exception as exc:
                logger.warning('教学观察暂不可用 error_type=%s', type(exc).__name__)

    # Other conversations' review prompts are optional background, not
    # evidence of the current lesson. A live stop point takes precedence.
    if conversation_id and not prompt_parts.has_session_focus and project_id is None:
        try:
            summary = await get_conversation_summary_text(
                conversation_id, db, user_id=user_id, include_current_summary=False
            )
            context_builder.add(f"conversation:{conversation_id}:summary", "history", summary, priority=75)
        except Exception as e:
            logger.warning("构建记忆/摘要提示失败: %s", safe_exception_summary(e))

    # 项目默认指令
    if conversation_id:
        conv_result = await db.execute(
            select(ChatConversation).where(
                ChatConversation.id == conversation_id,
                ChatConversation.user_id == user_id,
            )
        )
        conv = conv_result.scalar_one_or_none()
        if conv and conv.project_id:
            proj_result = await db.execute(
                select(ChatProject).where(
                    ChatProject.id == conv.project_id,
                    ChatProject.user_id == user_id,
                )
            )
            proj = proj_result.scalar_one_or_none()
            if proj and proj.default_instructions:
                wrapped_proj = wrap_untrusted_context(
                    "项目自定义指令",
                    str(proj.default_instructions),
                    source=f"project:{proj.id}",
                    max_chars=2000,
                )
                prompt_parts.project_instructions = wrapped_proj
                prompt_parts.project_source = f"project:{proj.id}"
                system_prompt += "\n\n" + wrapped_proj

    # 注入用户学习画像（个性化建议上下文）
    try:
        from app.services.profile_service import get_or_compute_profile, build_profile_prompt_snippet
        _profile = await get_or_compute_profile(db, user_id)
        _snippet = build_profile_prompt_snippet(_profile)
        if _snippet:
            context_builder.add("profile:current", "state", _snippet, priority=80)
    except Exception as _pe:
        logger.warning("用户画像注入失败: %s", safe_exception_summary(_pe))

    # 注入自主 Agent 简报：让对话具备主动规划、风险提醒和下一步建议意识
    try:
        from app.services.agent_service import build_agent_brief, build_agent_prompt_snippet
        _agent_brief = await build_agent_brief(db, user_id)
        _agent_snippet = build_agent_prompt_snippet(_agent_brief)
        if _agent_snippet:
            context_builder.add("agent:brief", "state", _agent_snippet, priority=80)
    except Exception as _ae:
        logger.warning("自主 Agent 简报注入失败: %s", safe_exception_summary(_ae))

    try:
        request = await request_for_user(db, user_id, message, material_ids=all_ids,
                                         target_scope={"task_id": learning_task_id} if learning_task_id else None,
                                         browser_time_zone=browser_time_zone)
        request = replace(request, conversation_id=conversation_id)
        await add_personal_context(context_builder, db, user_id, request)
    except Exception as exc:
        logger.warning("阶段性理解上下文暂不可用: %s", safe_exception_summary(exc))

    # 跨章长期记忆：翻这本书已学章节的结课记录（无记录时提示词要求直说还没细讲）
    if teaching:
        from app.services.lesson_memory_service import (
            LESSON_MEMORY_INSTRUCTION, lesson_memory_item,
        )
        system_prompt += "\n\n" + LESSON_MEMORY_INSTRUCTION
        try:
            async with db.begin_nested():
                memory_item = await lesson_memory_item(
                    db, user_id, message, material_ids=all_ids or None,
                )
            if memory_item:
                source, content, version = memory_item
                context_builder.add(source, "lesson_memory", content,
                                    version=version, priority=74)
        except Exception as exc:
            logger.warning("本书课时记录上下文暂不可用: %s", safe_exception_summary(exc))

    if not shared_context:
        bundle = context_builder.build()
        system_prompt += "\n\n" + bundle.render()
        logger.info("context assembled policy=%s tokens=%s selected=%s", bundle.diagnostics["policy_version"],
            bundle.diagnostics["estimated_tokens"], len(bundle.items))
    # One F8 entry point covers defaults, custom prompts, streaming and sync.
    from app.services.coach_answer_feedback import (
        COACH_PRACTICE_INSTRUCTIONS,
        COACH_PRACTICE_INSTRUCTIONS_NO_TOOLS,
    )
    practice_block = (
        COACH_PRACTICE_INSTRUCTIONS if include_practice_tools
        else COACH_PRACTICE_INSTRUCTIONS_NO_TOOLS
    )
    prompt_parts.practice_instructions = practice_block
    setattr(context_builder, "_prompt_parts", prompt_parts)
    system_prompt += "\n" + practice_block
    if not shared_context:
        from app.services.coach_persona_service import build_coach_persona_prompt
        system_prompt += await build_coach_persona_prompt(db, user_id,
            locale=await user_locale(db, user_id), chat_mode=chat_mode)
    return system_prompt, detected, auto_selected


async def _get_recent_material_ids(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: Optional[int] = None,
    limit: int = AUTO_MATERIAL_LIMIT,
) -> List[int]:
    """获取最近上传的资料 ID（仅含有内容的资料）。"""
    query = (
        select(Material.id)
        .where(or_(Material.content.is_not(None), Material.content_status == "image"),
               Material.user_id == user_id)
    )
    if project_id is not None:
        query = query.join(
            ChatProjectMaterial,
            ChatProjectMaterial.material_id == Material.id,
        ).where(ChatProjectMaterial.project_id == project_id)
    query = query.order_by(desc(Material.created_at), desc(Material.id)).limit(limit)
    result = await db.execute(query)
    return [row[0] for row in result.all()]


# ---- Schemas ----

class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    # Only the owner-scoped recovery endpoint can set this private field.
    # It cannot be supplied in a normal /api/chat/send JSON payload.
    _resume_source_turn_id: str | None = PrivateAttr(default=None)
    _resume_context_prompt: str | None = PrivateAttr(default=None)
    _classroom_review: dict | None = PrivateAttr(default=None)
    _offer_question_card: bool = PrivateAttr(default=False)
    _teaching_demo: dict | None = PrivateAttr(default=None)
    _roadmap_preview_path: str | None = PrivateAttr(default=None)
    turn_id: UUID = Field(default_factory=uuid4)
    replace_reply_id: int | None = Field(None, gt=0)
    message: str
    history: Optional[List[ChatMessage]] = Field(default=None, max_length=200)
    material_id: Optional[int] = None
    material_ids: Optional[List[int]] = Field(default=None, max_length=50)
    conversation_id: Optional[int] = None
    study_session_id: Optional[int] = None
    image_data: Optional[List[str]] = Field(default=None, max_length=10)
    chat_mode: Optional[str] = "normal"  # "normal" | "coach"
    skill_id: Optional[str] = Field(default=None, max_length=64)
    action: Literal['mindmap'] | None = None
    provider_name: Optional[str] = None
    model: Optional[str] = None
    web_search_enabled: Optional[bool] = None
    reasoning_effort: Optional[Literal["low", "medium", "high", "xhigh", "max"]] = None
    web_search_mode: str = WEB_SEARCH_MODE_AUTO
    web_search_provider_name: Optional[str] = None
    steer_redirect: bool = False


_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def _image_data_url(image: str) -> str:
    """Build a data URL whose media type matches the actual image bytes.

    Providers such as Anthropic reject a JPEG labelled image/png, so the type
    is sniffed from the payload instead of trusted from the client.
    """
    payload = image.split(",", 1)[1] if image.startswith("data:") and "," in image else image
    payload = payload.strip()
    try:
        head = base64.b64decode(payload[:24] + "=" * (-len(payload[:24]) % 4), validate=False)
    except (binascii.Error, ValueError):
        head = b""
    media_type = next((kind for magic, kind in _IMAGE_SIGNATURES if head.startswith(magic)), None)
    if media_type is None and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        media_type = "image/webp"
    if media_type is None:
        raise HTTPException(status_code=400, detail="不支持的图片格式，请使用 PNG、JPEG、GIF 或 WebP")
    return f"data:{media_type};base64,{payload}"


async def _persist_streamed_chat_turn_once(
    *,
    body: ChatRequest,
    full_reply: str,
    user_id: int,
    sessionmaker,
    timeline: list[dict] | None = None,
    consulted: dict | None = None,
) -> None:
    await persist_streamed_chat_turn_once(
        body=body,
        full_reply=full_reply,
        user_id=user_id,
        sessionmaker=sessionmaker,
        timeline=timeline,
        consulted=consulted,
        save_progress_fn=save_chat_progress,
    )


async def _persist_streamed_chat_turn(
    *,
    body: ChatRequest,
    full_reply: str,
    user_id: int,
    sessionmaker=None,
    timeline: list[dict] | None = None,
    consulted: dict | None = None,
    teaching_move: dict | None = None,
) -> Optional[asyncio.Task]:
    """Persist the recoverable part of a streamed chat turn before SSE success."""
    return await persist_streamed_chat_turn(
        body=body,
        full_reply=full_reply,
        user_id=user_id,
        sessionmaker=sessionmaker,
        timeline=timeline,
        consulted=consulted,
        teaching_move=teaching_move,
        persist_once_fn=_persist_streamed_chat_turn_once,
        sleep_fn=asyncio.sleep,
        enrich_fn=_enrich_streamed_chat_turn,
    )


async def _enrich_streamed_chat_turn(
    *,
    conversation_id: int,
    message: str,
    full_reply: str,
    chat_mode: str,
    turn_id: str,
    user_id: int,
    sessionmaker,
    teaching_move: dict | None = None,
) -> None:
    """Best-effort summary, memory, reflection, mistake and event enrichment."""
    await enrich_streamed_chat_turn(
        conversation_id=conversation_id,
        message=message,
        full_reply=full_reply,
        chat_mode=chat_mode,
        turn_id=turn_id,
        user_id=user_id,
        sessionmaker=sessionmaker,
        teaching_move=teaching_move,
        detect_wrong_questions_fn=_detect_and_create_wrong_questions,
    )


def _chat_provider_error(
    exc: Exception,
    *,
    creating: bool = False,
    provider_name: Optional[str] = None,
    model: Optional[str] = None,
) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    failure = classify_ai_failure(exc)
    detail = failure.metadata()
    if creating and failure.configuration:
        detail["code"] = "AI_PROVIDER_NOT_CONFIGURED"
        status_code = 400
    else:
        status_code = 500
    if provider_name:
        detail["provider_name"] = provider_name
    if model:
        detail["model"] = model
    prefix = "无法创建 AI 提供商" if creating else "AI 回复失败"
    detail["message"] = f"{prefix}：{failure.message}"
    return HTTPException(status_code=status_code, detail=detail)





async def _assemble_coach_window(
    db, user_id, conversation_id, history_rows, current, provider, parts, builder,
    *, independent, declarations=None, tool_names=(), compact_status=None,
):
    """Use the same verified, final history coverage for both chat transports."""
    from app.services.coach_chat_store import assemble_history_window

    def assemble(history_messages, digest):
        parts.conversation_digest = digest
        return assemble_chat_prompt_with_budget(
            parts=parts, context_builder=builder, provider=provider, current_message=current,
            history_messages=history_messages, tool_declarations=declarations,
            enabled_tool_names=tool_names, supports_tools=bool(tool_names),
        )

    return await assemble_history_window(
        db, user_id, conversation_id, history_rows, current, provider, assemble=assemble,
        tool_declarations=declarations, compact_status=compact_status, independent=independent,
    )


def _normalize_web_search_mode(raw: Optional[str]) -> str:
    mode = (raw or WEB_SEARCH_MODE_AUTO).strip().lower()
    if mode not in _WEB_SEARCH_MODES:
        return WEB_SEARCH_MODE_AUTO
    return mode


async def _record_terminal_turn(db, user_id, body, parts, bundle, provider, *, completed, entry, records=()):
    if (body.chat_mode or 'normal') not in ('normal', 'coach') or (parts and parts.project_id is not None):
        return
    # Only durable chat turns can promote staged observations. This runs
    # after final message/tool persistence, including the interruption path.
    if (entry == 'coach_chat' and body.conversation_id and parts
            and parts.session_state_revision is not None and not body._resume_source_turn_id
            and any(r.get('tool_name') in ('update_session_state', 'record_practice_result') for r in records)):
        with anyio.move_on_after(3, shield=True):
            try:
                from app.services.coach_session_state import publish_session_state
                async with async_sessionmaker(db.bind).begin() as state_db:
                    await publish_session_state(state_db, user_id, body.conversation_id, str(body.turn_id),
                                                completed=completed)
            except Exception as exc:
                logger.warning('课堂状态发布失败 error_type=%s', type(exc).__name__)
    # The request transaction has already been released before provider I/O.
    # Telemetry must neither commit request state nor change the reply on failure.
    with anyio.move_on_after(2, shield=True):
        try:
            turn = (parts and parts.g7_turn) or turn_metadata(None, body.message, conversation_id=body.conversation_id)
            async with async_sessionmaker(db.bind).begin() as events_db:
                await record_chat_receipt(
                    events_db, user_id, turn_id=str(body.turn_id), conversation_id=body.conversation_id,
                    turn=turn, diag=bundle.diagnostics.get('prompt_assembly', {}),
                    model=getattr(provider, 'model', None), completed=completed, entry=entry,
                    opening_chapter=parts.opening_chapter if parts else None,
                    tools={r.get('tool_name') for r in records if r.get('status') == 'ok'},
                )
        except Exception as exc:
            logger.warning('教学回执写入失败 error_type=%s', type(exc).__name__)


async def _bound_study_session(db, user_id, body):
    """Both chat paths use the same server-owned, live task for assessment checks."""
    from app.services.study_session_service import active_session, session_task_context

    session = await active_session(db, user_id) if body.study_session_id else None
    if not session or session.id != body.study_session_id:
        body.study_session_id = None
        return None, None
    return session, await session_task_context(db, user_id, session)


# ---- SSE streaming endpoint ----

@router.post('/messages/{message_id}/question-card')
async def convert_practice_message(message_id: int, db: AsyncSession = Depends(get_db),
                                   current_user: User = Depends(get_current_user)):
    return await convert_offered_question(db, int(current_user.id), message_id)


@router.post("/send")
async def chat_send(
    body: ChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    request: Request = None,
):
    """发送消息并以 SSE 流式返回 AI 回复"""
    user_id = int(current_user.id)  # Freeze before context compaction can roll back.
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="消息不能为空")
    # Validate owner-scoped Skill before writing chat messages.
    selected_skill = await resolve_chat_skill_for_user(db, user_id, body.skill_id, body.message)

    # Verify conversation ownership if conversation_id is provided
    conv_obj: Optional[ChatConversation] = None
    if body.conversation_id:
        conv_check = await db.execute(
            select(ChatConversation).where(
                ChatConversation.id == body.conversation_id,
                ChatConversation.user_id == user_id,
            )
        )
        conv_obj = conv_check.scalar_one_or_none()
        if not conv_obj:
            raise HTTPException(status_code=404, detail="对话不存在")

    history_before = None
    if body.replace_reply_id:
        from app.services.chat_replacement import replacement_target
        if not conv_obj or conv_obj.is_archived:
            raise HTTPException(409, '对话记录已修改，请重新发送。')
        previous_question, _ = await replacement_target(db, conv_obj.id, body.replace_reply_id)
        history_before = previous_question.id

    # A06: never trust a client-supplied StudySession id. A stopped, timed
    # out, or foreign session is treated exactly as no session (without 404).
    # Explicit user-attached material IDs take priority over the active chapter.
    requested_session = body.study_session_id
    live_session, session_task = await _bound_study_session(db, user_id, body)

    # 合并手动选择的资料 ID（兼容旧的 material_id 字段）
    manual_ids: List[int] = list(body.material_ids or [])
    if body.material_id and body.material_id not in manual_ids:
        manual_ids.append(body.material_id)
    if not manual_ids and session_task and session_task.get("material_id"):
        manual_ids.append(int(session_task["material_id"]))
    if conv_obj and conv_obj.chapter_id and conv_obj.material_id:
        manual_ids = [mid for mid in manual_ids if int(mid) != int(conv_obj.material_id)]

    # One opt-in JEV route decides optional note RAG and main-model tools.
    # Explicit attachments, owner scope and actual tool execution stay app-owned.
    from app.ai.turn_runtime import plan_runtime_route, RuntimeRouteDecision
    from app.services.tool_registry import SESSION_STATE_TOOLS, coach_tools_for_skill
    question, block_questions, can_offer_card = question_intent(body.message, selected_skill)
    action = requested_action(body, selected_skill, question)
    _TOOL_PREFERRED_SEARCH_ACTIONS = frozenset({'web_search', 'search_materials', 'search_notes'})
    is_tool_preferred_search = bool(action and action.name in _TOOL_PREFERRED_SEARCH_ACTIONS)
    lesson_first = bool(action and ((action.question and action.question.explain_first) or action.explain_first))
    if body.action and not action:
        raise HTTPException(422, '请在普通对话中选择资料后生成导图')
    if action and conv_obj.is_archived:
        raise HTTPException(409, '请先恢复该对话')
    if action and conv_obj.material_id and not conv_obj.chapter_id and not manual_ids and action.kind:
        manual_ids.append(conv_obj.material_id)
    constraints = parse_turn_constraints(body.message)
    may_interrupt = not action and not question and _may_interrupt(constraints, block_questions)
    context_builder = ContextBuilder()
    system_prompt, detected, auto_selected = await _resolve_materials_and_build_prompt(
        message=body.message,
        manual_ids=manual_ids,
        conversation_id=body.conversation_id,
        db=db,
        user_id=user_id,
        chat_mode=body.chat_mode or "normal",
        context_builder=context_builder,
        browser_time_zone=(request.headers.get("X-Mnemox-Time-Zone") if request else None),
        learning_task_id=live_session.task_id if live_session and session_task else None,
        selected_skill=selected_skill,
        stream_lesson=bool(may_interrupt and not can_offer_card
                           and not body._resume_source_turn_id and not body.image_data and not body.steer_redirect),
        block_questions=block_questions,
        requested_practice=question,
        constraints=constraints,
        **({'explicit_action': True} if action and not lesson_first and not is_tool_preferred_search else {}),
    )

    prompt_parts: Optional[_ChatPromptParts] = getattr(context_builder, '_prompt_parts', None)
    if lesson_first and prompt_parts:
        if action and action.name == 'present_mindmap':
            prompt_parts.mindmap_after_explanation = True
        else:
            prompt_parts.card_after_explanation = True
    move = _lesson_turn_policy(body.message, prompt_parts, block_questions=block_questions)
    independent = move['teaching_move'] == 'independent_check'
    session_event = {'type': 'study_session', 'session': (
        {'id': body.study_session_id, 'task': session_task} if body.study_session_id else None
    )} if requested_session is not None else None
    controlled = _controlled_lesson_reply(body, prompt_parts, move, request_locale(request))
    if controlled and not action:
        bundle = _controlled_diagnostics(move)
        await db.rollback()
        progress = await save_chat_progress(body=body, user_id=user_id, context_diagnostics=bundle.diagnostics)
        if progress and progress['existed']:
            if progress['status'] != 'completed':
                raise HTTPException(409, '该请求已提交，请查看会话中的执行结果。')
            controlled = progress['content']
        else:
            await _persist_streamed_chat_turn(body=body, full_reply=controlled, user_id=user_id)
            await _record_terminal_turn(db, user_id, body, prompt_parts, bundle, None,
                                        completed=True, entry='coach_chat')
        frames = [sse(session_event)] if session_event else []
        frames.extend([sse({'content': controlled}), 'data: [DONE]\n\n'])
        return StreamingResponse(iter(frames), media_type='text/event-stream')

    runtime_route = RuntimeRouteDecision(auto_retrieve=False, source='explicit') if (action and not is_tool_preferred_search) else await plan_runtime_route(
        db, user_id=user_id, user_message='请引导我进入独立复测。' if independent else body.message,
        tool_names=[name for name in lesson_tools(coach_tools_for_skill(selected_skill, message=body.message), move)
                    if name not in SESSION_STATE_TOOLS],
        has_explicit_materials=bool(manual_ids), has_image=bool(body.image_data),
        has_selected_skill=bool(selected_skill),
        resume=bool(body._resume_source_turn_id),
    )
    logger.info('runtime route source=%s tools=%s auto_rag=%s attempts=%s',
                runtime_route.source, runtime_route.use_tools,
                runtime_route.auto_retrieve, runtime_route.attempts)
    note_context_hits = []
    try:
        if runtime_route.auto_retrieve and not independent and not move['self_directed']:
            note_context_hits = await search_note_context(
                db, user_id=user_id, query=body.message, limit=3,
            )
        for hit in note_context_hits:
            context_builder.add(f"note:{hit.id}", "note", {"title": hit.title,
                "text": hit.excerpt[:1800], "retrieval_mode": hit.retrieval_mode,
                "truncated": len(hit.excerpt) > 1800}, version=str(hit.updated_at) if hit.updated_at else None, priority=80)
    except Exception:
        logger.warning("构建笔记上下文失败")
        note_context_hits = []

    from app.services.coach_chat_store import load_coach_history, prepare_context_window
    include_last_exercise = bool(
        move['allow_questions']
        or (
            not independent
            and not move['self_directed']
            and move['teaching_move'] not in ('pause', 'independent_check')
            and (
                bool(prompt_parts and prompt_parts.classroom_continuation)
                or bool(re.search(r'刚才|上面|那道|这道|那题|这题|我选|选项|没听懂', body.message))
            )
        )
    )
    history_rows = [] if (action and not lesson_first and not is_tool_preferred_search) or independent else await load_coach_history(db, user_id, body.conversation_id,
        exclude_turn_id=str(body.turn_id), include_last_exercise=include_last_exercise,
        **({'before_message_id': history_before} if history_before else {}))
    messages = [entry.wire() for entry in history_rows]
    is_project_scope = bool(
        (prompt_parts and (prompt_parts.project_id is not None or prompt_parts.chat_mode == "project"))
        or bool(getattr(conv_obj, "project_id", None))
        or body.chat_mode == "project"
    )
    deferred_card = None
    fallback_search_action_args: dict[str, Any] | None = None
    if action:
        # Resolve the scope under the same policy as chat, before creating a provider
        # or budgeting the full tool list. Local actions need neither of those.
        materials = list({m['id']: m for m in detected + auto_selected}.values())
        mids = [m['id'] for m in materials]
        if conv_obj.project_id:
            project = await db.scalar(select(ChatProject.id).where(
                ChatProject.id == conv_obj.project_id, ChatProject.user_id == user_id,
                ChatProject.is_archived.is_(False)))
            if not project:
                raise HTTPException(404, '项目不可用')
            permitted = set(await db.scalars(select(ChatProjectMaterial.material_id).where(
                ChatProjectMaterial.project_id == project)))
            if not set(manual_ids).issubset(permitted):
                raise HTTPException(404, '资料不在当前项目中')
            materials = [m for m in materials if m['id'] in permitted]
            mids = [m['id'] for m in materials]
        if manual_ids and not set(manual_ids).issubset(mids):
            raise HTTPException(404, '所选资料不可用')
        chapter_id = conv_obj.chapter_id or (session_task or {}).get('chapter_id')
        explicit_material_ids = set(body.material_ids or ())
        if body.material_id:
            explicit_material_ids.add(body.material_id)
        active_material = conv_obj.material_id or (session_task or {}).get('material_id')
        if explicit_material_ids and explicit_material_ids != {active_material}:
            chapter_id = None
        if chapter_id and action.kind:
            from app.models.material import Chapter
            row = (await db.execute(select(Material.id, Material.title).select_from(Chapter).join(Material).where(
                Chapter.id == chapter_id, Material.user_id == user_id))).one_or_none()
            if not row or (active_material and active_material != row.id):
                raise HTTPException(404, '所选资料不可用')
            if conv_obj.project_id and row.id not in permitted:
                raise HTTPException(404, '章节不在当前项目中')
            mids = [row.id]
            materials = [{'id': row.id, 'title': row.title}]
        if explicit_material_ids and not explicit_material_ids.issubset(mids):
            raise HTTPException(404, '所选资料不可用')
        if not action.kind and action.name != 'search_materials':
            materials = []
        task_id = live_session.task_id if live_session and session_task else None
        if is_tool_preferred_search:
            # Defer raw-list fallback until we know whether the active model supports native
            # tool calling: tool-capable models synthesize a real answer via web/material/note tools;
            # text-only models gracefully fall back to the provider-free search receipt.
            fallback_search_action_args = dict(
                uid=user_id, body=body, action=action, skill=selected_skill,
                material_ids=mids, task_id=task_id, chapter_id=chapter_id,
                materials=materials, session_event=session_event,
                locale=request_locale(request),
                teaching_move=move['teaching_move'], allow_questions=move['allow_questions'],
            )
        elif lesson_first and not controlled and not independent:
            deferred_card = dict(uid=user_id, body=body, action=action, skill=selected_skill,
                material_ids=mids, task_id=task_id, chapter_id=chapter_id, locale=request_locale(request))
        else:
            await db.rollback()
            return await action_response(uid=user_id, body=body, action=action, skill=selected_skill,
                material_ids=mids, task_id=task_id, chapter_id=chapter_id, materials=materials, session_event=session_event,
                locale=request_locale(request), teaching_move=move['teaching_move'], allow_questions=move['allow_questions'])
    if conv_obj and conv_obj.chapter_id and not (prompt_parts and prompt_parts.session_switched):
        from app.services.chapter_focus_service import build_chapter_focus_context
        chapter_focus = await build_chapter_focus_context(
            db,
            user_id=user_id,
            chapter_id=int(conv_obj.chapter_id),
            study_mode=conv_obj.study_mode,
            is_opening_turn=(len(history_rows) == 0),
            focus_query=body.message,
            session_focus_query=prompt_parts.session_focus_query if prompt_parts else '',
            teaching_move=(prompt_parts.session_context or {}).get('teaching_move') if prompt_parts else None,
            include_teaching=bool(move['allow_questions']),
            explanation_scope=move['explanation_scope'],
        )
        await db.refresh(conv_obj)
        if live_session is not None:
            await db.refresh(live_session)
        if chapter_focus:
            if prompt_parts is not None:
                prompt_parts.set_chapter_focus(chapter_focus)
                if (history_rows and prompt_parts.project_id is None and prompt_parts.chat_mode in ('coach', 'normal')
                        and move['allow_questions']
                        and chapter_focus.get('chapter_id')):
                    from app.services.coach_answer_feedback import chapter_practice_scope
                    prompt_parts.practice_scope = await chapter_practice_scope(db, user_id, chapter_focus['chapter_id'],
                        conversation_id=body.conversation_id, message=body.message)
                if not history_rows and chapter_focus.get('material_id') and chapter_focus.get('chapter_id'):
                    prompt_parts.opening_chapter = (chapter_focus['material_id'], chapter_focus['chapter_id'])
            else:
                system_prompt += "\n" + chapter_focus["prompt_block"]
            det_mat = chapter_focus.get("detected_material")
            if det_mat and not any(d.get("id") == det_mat["id"] for d in detected):
                detected.append(det_mat)
        try:
            from app.services.chapter_continuation_service import build_chapter_continuation_context
            chapter_cont = await build_chapter_continuation_context(
                db,
                user_id=user_id,
                chapter_id=int(conv_obj.chapter_id),
                current_conversation_id=int(conv_obj.id),
                current_history_count=len(history_rows),
            )
            if chapter_cont and chapter_cont.get("prompt_block"):
                if prompt_parts is not None:
                    prompt_parts.chapter_continuation_block = chapter_cont["prompt_block"]
                else:
                    system_prompt += "\n" + chapter_cont["prompt_block"]
        except Exception:
            logger.debug("跳过章节跨窗口续接上下文组装")
    if (not is_project_scope and not independent and move['explanation_scope'] != 'brief'
            and not (prompt_parts and prompt_parts.session_switched)):
        try:
            from app.services.anchor_case_service import build_anchor_case_hot_card

            async with db.begin_nested():
                anchor_card = await build_anchor_case_hot_card(
                    db,
                    user_id=user_id,
                    material_id=(int(conv_obj.material_id) if (conv_obj and conv_obj.material_id) else (body.material_id or (manual_ids[0] if manual_ids else None))),
                    chapter_id=(int(conv_obj.chapter_id) if (conv_obj and conv_obj.chapter_id) else None),
                    query=body.message or "",
                    allow_auto_create=bool(move['allow_questions']),
                )
            if anchor_card and anchor_card.get("auto_created"):
                try:
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise
            if anchor_card and anchor_card.get("prompt_block"):
                if prompt_parts is not None:
                    prompt_parts.anchor_case_block = anchor_card["prompt_block"]
                else:
                    system_prompt += "\n" + anchor_card["prompt_block"]
        except Exception as exc:
            logger.debug("跳过主线演进案例热卡组装: %s", safe_exception_summary(exc))
        from app.services.coach_conversation_search import recent_conversations_block
        recent = ("" if context_builder.source_diagnostics.get("zero_hit") else
                  await recent_conversations_block(db, user_id, body.conversation_id))
        if recent:
            recent_block = (
                '[最近其他学习对话]\n'
                + wrap_untrusted_context('近期对话线索', recent, source='recent_conversations')
                + '\n[/最近其他学习对话]'
            )
            if prompt_parts is not None:
                prompt_parts.recent_conversations_block = recent_block
            else:
                system_prompt += '\n' + recent_block
    try:
        from app.services.side_thread_service import build_side_thread_context_block
        side_context = await build_side_thread_context_block(db, int(user_id), body.conversation_id)
        if side_context:
            if prompt_parts is not None:
                prompt_parts.side_thread_block = side_context
            else:
                system_prompt += '\n' + side_context
    except Exception:
        logger.debug("跳过临时概念澄清上下文组装")
    if live_session and session_task:
        minutes = max(0, int((utc_now_db() - live_session.started_at).total_seconds() // 60))
        task_name = session_task.get("title") or ""
        chapter_name = session_task.get("chapter_title") or ""
        material_name = session_task.get("material_title") or ""
        if await user_locale(db, int(user_id)) == "en-US":
            live_block = (
                f'The user is studying "{task_name}" (chapter "{chapter_name}", '
                f'material "{material_name}") and has spent {minutes} min on it. '
                'Prefer this chapter when relevant; answer other questions normally.'
            )
        else:
            live_block = (
                f'用户正在学习任务「{task_name}」（章节「{chapter_name}」，资料「{material_name}」），'
                f'已经学了 {minutes} 分钟。相关时优先结合这一章回答；用户问别的，也照常回答。'
            )
        if prompt_parts is not None:
            prompt_parts.live_session_block = live_block
        else:
            system_prompt += '\n' + live_block
    tool_guidance_text = (
        '需要个人学习数据时优先用只读工具查询，不得编造。'
        '使用未确认记忆时必须表明未经用户确认；没有查询结果时说不知道。'
        '新增笔记、目标、计划、错题等只能生成待确认草案。'
        '用户想定学习计划或讨论学习方向时，信息不足最多问两个关键问题（学习目标、每周可用天数、截止日期）；'
        '然后优先调用 propose_study_plan 给出 2–3 个各有取舍的方案。用户要求改方案就再调用一次，'
        '旧方案须作废。create_goal_tasks 仅用于用户明确说好的少量单独任务，不用于长期计划。'
        '方案只有用户打开完整预览并最终确认才建立，不可说已经建立任务。'
        'When planning studies, ask no more than two essential questions if details are missing;'
        ' then call propose_study_plan with 2–3 trade-off options. Revised requests need new proposals.'
        ' Never use create_goal_tasks for long-term plans; nothing is created until user confirms.'
        '用户明确以“记住…”提出要求时，可调用 remember 即时记录原话；'
        '敏感或冲突信息仍需用户确认，绝不替用户编造记忆。'
        '当用户反馈对话摘要/提炼太简略或太啰嗦、旁观者洞察不够深入或方向偏了、或长期记忆「需决策」每天太多/太少时，'
        '可先用 get_distillation_policy 查看现状，再自主调用 update_distillation_policy 在后台调整策略并自然告知用户已调整好，无需让用户去翻设置页。'
    )
    if prompt_parts is not None:
        prompt_parts.tool_guidance_block = tool_guidance_text
    else:
        system_prompt += '\n' + tool_guidance_text
    if body.steer_redirect:
        steer_text = (
            '[插队纠偏提示] 用户刚才在中途打断了你的上一条未完成回复，并给出了新的方向或补充要求。'
            '请直接顺着用户这条最新指令调整方向继续回答，承接前文已经给出的有效信息，不要重复前文已说过的内容。'
        )
        if prompt_parts is not None:
            prompt_parts.steer_redirect_block = steer_text
        else:
            system_prompt += '\n' + steer_text

    # 构建用户消息（支持图片）
    if body.image_data and len(body.image_data) > 0:
        content_parts = [{"type": "text", "text": body.message}]
        for img_b64 in body.image_data:
            content_parts.append({
                "type": "image_url",
                "image_url": {"url": _image_data_url(img_b64)}
            })
        messages.append({"role": "user", "content": content_parts})
    else:
        messages.append({"role": "user", "content": '请引导我进入独立复测。' if independent else body.message})

    # 获取当前激活的 AI 提供商
    selected_provider_names: list[str] = []
    try:
        provider = await AIProviderFactory.create_provider(
            provider_name=body.provider_name,
            model=body.model,
            db=db,
            scenario="chat_main",
            user_id=user_id,
            on_provider_selected=selected_provider_names.append,
        )
    except Exception as e:
        raise _chat_provider_error(
            e,
            creating=True,
            provider_name=(selected_provider_names[0] if selected_provider_names else body.provider_name),
            model=body.model,
        ) from None

    # Vision fallback for user-attached images when the active primary model is text-only:
    # Priority: primary model first -> custom vision_fallback route -> default gpt-6.2-sol -> honest non-fabrication notice.
    from app.ai.model_profile import images_enabled, model_supports_images
    _primary_profile = getattr(provider, "model_profile", None)
    primary_supports_images = (
        images_enabled(_primary_profile)
        if _primary_profile is not None
        else model_supports_images(getattr(provider, "model", ""))
    )
    primary_provider_name = (
        selected_provider_names[0]
        if selected_provider_names
        else (getattr(provider, "provider_name", None) or body.provider_name)
    )
    vision_fallback_notice: Optional[str] = None
    if body.image_data and len(body.image_data) > 0 and not primary_supports_images:
        from app.services.vision_fallback_service import describe_images_with_fallback
        fallback_images = [
            {"data_url": _image_data_url(img_b64), "label": f"用户上传图片 #{idx}"}
            for idx, img_b64 in enumerate(body.image_data, 1)
        ]
        vf = await describe_images_with_fallback(
            db,
            user_id,
            fallback_images,
            user_prompt=body.message,
            primary_model=getattr(provider, "model", "") or "",
            primary_provider_name=primary_provider_name,
            context_label="用户在主教练对话中上传的图片",
        )
        base_text = (body.message or "").strip()
        if vf.ok:
            transcribed_block = (
                f"[识图兜底转写（主模型 {getattr(provider, 'model', '')} 为纯文本模型，"
                f"已由兜底视觉模型 {vf.model} 客观识别以下图片内容）]\n"
                f"{vf.text}\n"
                "[/识图兜底转写]"
            )
            messages[-1] = {
                "role": "user",
                "content": f"{base_text}\n\n{transcribed_block}" if base_text else transcribed_block,
            }
            vision_fallback_notice = f"已使用识图兜底模型 {vf.model} 识别图片"
        else:
            messages[-1] = {
                "role": "user",
                "content": f"{base_text}\n\n{vf.notice}" if base_text else vf.notice,
            }
            vision_fallback_notice = f"图片未能识别（{vf.error_reason or '未配置可用识图兜底模型'}），已仅基于文字回复"

    # Compute *actual* tool declarations before history compaction; the stream
    # must use this exact capability snapshot, not re-decide the policy later.
    try:
        search_settings = await get_search_settings_dict(db, user_id)
    except Exception as exc:
        logger.warning("读取联网设置失败，改为普通对话: %s", safe_exception_summary(exc))
        search_settings = {"coach_web_search_enabled": False}
    except BaseException:
        await close_provider_safely(provider)
        raise
    from app.services.search_settings_service import search_settings_for_request
    search_settings = search_settings_for_request(
        search_settings, mode=body.web_search_mode, provider_name=body.web_search_provider_name)
    try:
        from app.services.coach_chat_store import plan_context_budget
        tool_caps = resolve_turn_tool_capabilities(
            provider=provider,
            selected_skill=selected_skill,
            search_settings=search_settings,
            request_web_search_enabled=body.web_search_enabled,
            resume_source_turn_id=body._resume_source_turn_id,
            resume_context_prompt=body._resume_context_prompt,
            system_prompt=("" if prompt_parts is not None else system_prompt),
            lesson_policy=move,
            message=body.message,
        )
        search_allowed = tool_caps.search_allowed
        # A direct JEV decision skips external capabilities, not this
        # conversation's private workspace. Never add a tool that failed
        # provider/skill/lesson gating, including on execution recovery.
        state_allowed = bool(
            prompt_parts and prompt_parts.session_state_revision is not None
            and not (is_project_scope or independent or selected_skill or body._resume_source_turn_id
                     or move['self_directed'] or question)
        )
        enabled_tools = {
            name: spec for name, spec in tool_caps.enabled_tools.items()
            if (state_allowed if name in SESSION_STATE_TOOLS else runtime_route.use_tools)
        }
        if deferred_card:
            # Only the pre-authorized second step may attach an artifact.
            enabled_tools = {name: spec for name, spec in enabled_tools.items()
                             if spec.kind == 'read' and spec.risk_level == 'read_only'}
        supports_tools = tool_caps.supports_tools
        if fallback_search_action_args is not None and not supports_tools:
            await close_provider_safely(provider)
            await db.rollback()
            return await action_response(**fallback_search_action_args)
        use_tools_for_turn = bool(supports_tools and (runtime_route.use_tools or enabled_tools))
        from app.services.coach_chat_store import coach_tool_declarations
        from app.services.coach_tool_review_service import get_user_tool_review
        from app.services.explanation_scope import suppresses_visual
        from app.services.tool_registry import build_progressive_tool_surface

        allow_skill_loading = bool(
            use_tools_for_turn
            and runtime_route.use_tools
            and selected_skill is None
            and not independent
            and not deferred_card
            and not body._resume_source_turn_id
            and not move['self_directed']
            and move['teaching_move'] not in ('independent_check', 'independent_evidence_check', 'pause')
        )
        excluded_skill_ids: set[str] = set()
        if suppresses_visual(body.message) or move['review_reserved']:
            excluded_skill_ids.update(('interactive_card', 'diagram'))
        if move['teaching_move'] == 'answer_directly' and not move.get('direct_demo'):
            excluded_skill_ids.update(('feynman', 'socratic', 'quiz'))
        contextual_tools: list[str] = []
        last_assistant_reply = next(
            (entry.content for entry in reversed(history_rows) if entry.role == "assistant" and entry.content),
            "",
        )
        if (
            (prompt_parts and prompt_parts.classroom_continuation)
            or (last_assistant_reply and learner_turn_used(last_assistant_reply))
        ):
            contextual_tools.append("record_practice_result")
        if move.get('explanation_scope') in ('connect', 'repair', 'deep'):
            contextual_tools.extend(("trace_concept_graph", "concept_neighborhood"))
        tool_review = await get_user_tool_review(db, user_id) if (use_tools_for_turn and enabled_tools) else None
        tool_surface = build_progressive_tool_surface(
            enabled_tools,
            hot_tool_names=tool_review.hot_tools if tool_review else (),
            demoted_tool_names=tool_review.demoted_tools if tool_review else frozenset(),
            preferred_skill_ids=tool_review.ranked_skills if tool_review else (),
            excluded_skill_ids=excluded_skill_ids,
            contextual_tools=contextual_tools,
            message=body.message,
            selected_skill=selected_skill,
            allow_skill_loading=allow_skill_loading,
        ) if use_tools_for_turn else None
        initial_tools = tool_surface.initial_tools if tool_surface is not None else {}
        deferred_tools = tool_surface.deferred_tools if tool_surface is not None else {}
        authorized_tools = tool_surface.all_authorized_tools if tool_surface is not None else {}
        loadable_skill_ids = tool_surface.loadable_skill_ids if tool_surface is not None else frozenset()
        declarations = coach_tool_declarations(provider, initial_tools) if use_tools_for_turn else []
        time_line = await _coach_current_time_line(db, user_id, request)
        language_line = language_instruction(request_locale(request))
        from app.services.coach_persona_service import build_coach_persona_prompt
        persona_prompt = await build_coach_persona_prompt(db, user_id,
            locale=request_locale(request), chat_mode=body.chat_mode or 'normal',
            user_message=body.message)
        skill_appendix = '' if question else selected_skill_system_appendix(selected_skill)
        compaction_status: dict = {}
        if prompt_parts is not None:
            if body._resume_source_turn_id:
                resume_block = "恢复模式：只允许读取工具；已完成的步骤不得重复写入，待确认草案交还用户手动处理。"
                if body._resume_context_prompt:
                    resume_block += "\n" + body._resume_context_prompt[:6200]
                prompt_parts.resume_context_block = resume_block
            prompt_parts.time_line = time_line
            prompt_parts.language_line = language_line
            prompt_parts.persona_prompt = persona_prompt
            prompt_parts.skill_appendix = skill_appendix
            from app.services.learner_dna_distillation_service import build_learner_dna_prompt_block
            from app.services.material_distillation_service import build_distilled_knowledge_index_hint
            is_indep_turn = bool(independent or move['teaching_move'] == 'independent_check')
            prompt_parts.learner_dna_block = await build_learner_dna_prompt_block(
                db, user_id, independent=is_indep_turn,
            )
            if not is_indep_turn:
                try:
                    prompt_parts.distilled_index_hint = await build_distilled_knowledge_index_hint(db, user_id)
                except Exception:
                    prompt_parts.distilled_index_hint = ""
            assembled_prompt_text, messages, context_bundle, budget_plan, compacted_messages = await _assemble_coach_window(
                db, user_id, body.conversation_id, history_rows, messages[-1], provider, prompt_parts,
                context_builder, independent=independent, declarations=declarations,
                tool_names=tuple(initial_tools) if use_tools_for_turn else (), compact_status=compaction_status,
            )
            assembly_diag = context_bundle.diagnostics['prompt_assembly']
            if assembly_diag['degraded_to_safe_fallback']:
                enabled_tools = {}
                initial_tools = {}
                deferred_tools = {}
                authorized_tools = {}
                loadable_skill_ids = frozenset()
                use_tools_for_turn = search_allowed = False
                budget_plan = plan_context_budget(provider, assembled_prompt_text, messages[-1])
            assembly_diag['runtime_tools'] = sorted(initial_tools) if use_tools_for_turn else []
            assembly_diag['deferred_tools_count'] = len(deferred_tools) if use_tools_for_turn else 0
            if compacted_messages or db.dirty:
                # Persist digest coverage and quote cooldown before releasing reads.
                await db.commit()
            system_prompt, messages, context_bundle = _finalize_chat_context(
                assembled_prompt_text, messages, provider, context_bundle,
                tool_tokens=budget_plan.tool_tokens,
                persona_prompt="",
                pre_assembled=True,
            )
        else:
            system_prompt = tool_caps.system_prompt
            system_prompt += '\n' + time_line
            system_prompt += '\n' + language_line
            # Reserve the suffix before budgeting history and extras; finalize places it last.
            system_prompt += persona_prompt
            system_prompt += skill_appendix
            budget_plan = plan_context_budget(provider, system_prompt, messages[-1], tool_declarations=declarations)
            context_builder.token_budget = budget_plan.extras_cap
            context_bundle = context_builder.build()
            extras_tokens = estimate_tokens(context_bundle.render())
            messages, system_prompt, compacted_messages = await prepare_context_window(
                db, user_id, body.conversation_id, history_rows,
                messages[-1], system_prompt, provider, plan=budget_plan,
                extras_tokens=extras_tokens, compact_status=compaction_status)
            if compacted_messages or db.dirty:
                # Persist digest coverage and quote cooldown before releasing reads.
                await db.commit()
            system_prompt, messages, context_bundle = _finalize_chat_context(
                system_prompt, messages, provider, context_bundle, tool_tokens=budget_plan.tool_tokens,
                persona_prompt=persona_prompt)
        selected_sources = {item.source for item in context_bundle.items}
        note_context_hits = [hit for hit in note_context_hits if f"note:{hit.id}" in selected_sources]
        note_indicators = to_note_context_indicators(note_context_hits) if note_context_hits else []
        memory_indicators = [dict(item.content) for item in context_bundle.items
                             if item.kind == "memory" and item.source.startswith("memory:")
                             and isinstance(item.content, dict) and "id" in item.content]
        merged_detected = []
        seen_ids = set()
        for item in detected + auto_selected:
            if item["id"] in seen_ids:
                continue
            seen_ids.add(item["id"])
            merged_detected.append(item)
        consulted_sources: dict[str, Any] = {
            "materials": list(merged_detected),
            "notes": list(note_indicators),
            "memories": list(memory_indicators),
            "web": [],
            **({"notice": vision_fallback_notice} if vision_fallback_notice else {}),
        }

        collected_reply: list[str] = []
        timeline_recorder = TurnTimelineRecorder()
        try:
            await db.rollback()
        except Exception as exc:
            logger.warning("释放流式对话请求数据库会话失败: %s", safe_exception_summary(exc))

        request_hash = chat_request_hash(body)
        runtime_records: list[dict] = []
        progress = await save_chat_progress(body=body, user_id=user_id, request_hash=request_hash,
                                            context_diagnostics=context_bundle.diagnostics,
                                            consulted=consulted_sources)
        title_task: Optional[asyncio.Task[Optional[str]]] = None
        if progress and progress.get("should_auto_title") and body.conversation_id and not move['self_directed']:
            from app.services.chat_titles import generate_and_persist_conversation_title, track_title_task

            title_task = track_title_task(
                asyncio.create_task(
                    generate_and_persist_conversation_title(
                        user_id=user_id,
                        conversation_id=int(body.conversation_id),
                        first_message=body.message,
                        provisional_title=str(progress.get("provisional_title") or ""),
                        chapter_id=progress.get("chapter_id"),
                        material_id=progress.get("material_id"),
                    )
                )
            )
    except BaseException:
        await close_provider_safely(provider)
        raise

    receipt_recorded = False
    interruption_saved = False

    async def _event_stream():
        nonlocal receipt_recorded, interruption_saved
        # Emit a binding update only if this turn explicitly supplied a
        # study-session ID; ordinary chats retain their existing SSE order.
        # Invalid/ended/foreign IDs must not interrupt the user's response.
        if requested_session is not None:
            study_session_event = {
                'type': 'study_session',
                'session': ({'id': int(body.study_session_id), 'task': session_task}
                            if body.study_session_id else None),
            }
            yield "data: " + json.dumps(study_session_event, ensure_ascii=False) + "\n\n"
        if progress and progress["existed"]:
            if deferred_card and progress['content']:
                yield sse({'content': progress['content']})
            if body.conversation_id:
                for event in await delivery_events(user_id, body.conversation_id, str(body.turn_id)):
                    yield sse(event)
            if progress["content"] and not deferred_card:
                yield f"data: {json.dumps({'content': progress['content']}, ensure_ascii=False)}\n\n"
            if progress["status"] == "completed":
                yield "data: [DONE]\n\n"
            else:
                yield f"data: {json.dumps({'error': '该请求已提交但回复未完成，请查看历史记录后发起新的提问。'}, ensure_ascii=False)}\n\n"
            return
        finished = False
        runtime_stop_reason = None
        if compacted_messages or compaction_status:
            yield f"data: {json.dumps({'type': 'context_compacted', 'phase': compaction_status.get('phase', 'digest'), 'summarized_messages': compacted_messages}, ensure_ascii=False)}\n\n"
        # 先发送自动命中的资料信息（标题匹配 + 项目资料 + 读取资料库意图）
        if merged_detected:
            det_data = json.dumps(
                {"type": "materials_detected", "materials": merged_detected},
                ensure_ascii=False,
            )
            yield f"data: {det_data}\n\n"

        # Emit memory indicators
        if memory_indicators:
            mem_data = json.dumps(
                {"type": "memory_indicators", "memories": memory_indicators},
                ensure_ascii=False,
            )
            yield f"data: {mem_data}\n\n"

        if note_indicators:
            note_data = json.dumps(
                {
                    "type": "note_context_indicators",
                    "notes": note_indicators,
                },
                ensure_ascii=False,
            )
            yield f"data: {note_data}\n\n"

        try:
            # E: the user-level switch is authoritative. Never eagerly search based
            # on message keywords; the model chooses whether to invoke web_search.
            from app.ai.turn_runtime import run_turn
            from app.services.turn_steering import (
                drain_turn_steers,
                mark_turn_phase,
                register_active_turn,
            )
            # Do not share a live AsyncSession with concurrently running reads.
            # A separate per-call executor enforces the authenticated owner.
            # Same Runtime decision controls optional RAG and tool access;
            # no second JEV call and all tool validation still uses run_turn.
            turn_id_str = str(body.turn_id)
            register_active_turn(
                turn_id_str,
                user_id=user_id,
                conversation_id=body.conversation_id,
                supports_mid_loop=use_tools_for_turn,
            )
            if use_tools_for_turn:
                from app.models.coach import CoachPreference
                tool_round_limit = await db.scalar(select(CoachPreference.max_tool_rounds).where(
                    CoachPreference.user_id == user_id)) or 30
                dispatch_coach_tool = build_coach_tool_dispatcher(
                    user_id=user_id,
                    conversation_id=body.conversation_id,
                    turn_id=body.turn_id,
                    selected_skill=selected_skill,
                    search_settings=search_settings,
                    search_allowed=search_allowed,
                    material_ids=manual_ids or None,
                    primary_supports_images=primary_supports_images,
                    primary_provider_name=primary_provider_name,
                    primary_model=getattr(provider, "model", None),
                    enabled_tools=authorized_tools,
                    loadable_skill_ids=loadable_skill_ids,
                    session_state_revision=prompt_parts.session_state_revision if state_allowed else 0,
                    question_limit=move['allow_questions'],
                    collected_reply=collected_reply,
                )
                durable_tool_receipt = build_durable_tool_receipt(
                    user_id=user_id,
                    conversation_id=body.conversation_id,
                    turn_id=body.turn_id,
                    collected_reply=collected_reply,
                    turn_timeline=timeline_recorder,
                    request_hash=request_hash,
                    body=body,
                    save_progress_fn=save_chat_progress,
                )

                stream = run_turn(
                    provider=provider, messages=messages, system_prompt=system_prompt,
                    user_id=user_id, enabled_tools=initial_tools,
                    deferred_tools=deferred_tools,
                    max_rounds=tool_round_limit,
                    execute=dispatch_coach_tool,
                    records=runtime_records, on_tool_receipt=durable_tool_receipt,
                    on_phase_change=lambda phase: mark_turn_phase(turn_id_str, phase),
                    drain_steers=lambda: drain_turn_steers(turn_id_str),
                    **({"reasoning_effort": body.reasoning_effort} if body.reasoning_effort is not None else {}),
                )
            else:
                auto_stream = getattr(provider, "chat_stream_auto_web_search", None)
                if search_allowed and not supports_tools and callable(auto_stream):
                    configure_search = getattr(provider, "configure_web_search", None)
                    if callable(configure_search):
                        configure_search(search_settings, hosted=(
                            _normalize_web_search_mode(search_settings.get("default_mode"))
                            in (WEB_SEARCH_MODE_PROVIDER_HOSTED, WEB_SEARCH_MODE_GROK_SUMMARY)))
                    stream_method = auto_stream
                else:
                    stream_method = provider.chat_stream
                stream = _stream_chat_with_context_retry(
                    stream_method, provider, messages, system_prompt, 0.7,
                    **({"reasoning_effort": body.reasoning_effort} if body.reasoning_effort is not None else {}))
            await db.rollback()
            guarded = guard_lesson_stream(stream, records=runtime_records,
                no_followup=bool(deferred_card) or (not move['allow_questions'] and not move['review_reserved'] and not question))
            async for chunk in pump_durable_chunks(
                guarded,
                body=body,
                user_id=user_id,
                request_hash=request_hash,
                collected_reply=collected_reply,
                timeline_recorder=timeline_recorder,
                save_progress_fn=save_chat_progress,
                flush_interval=_PROGRESS_FLUSH_INTERVAL_SECONDS,
                flush_max_chars=_PROGRESS_FLUSH_MAX_CHARS,
            ):
                if isinstance(chunk, dict):
                    if chunk.get('type') == 'heartbeat':
                        yield ': ping\n\n'
                        continue
                    # Typed process events are never appended to assistant text.
                    if chunk.get('type') == 'loop_stopped':
                        runtime_stop_reason = chunk.get('reason')
                    elif chunk.get('type') == 'roadmap_draft_ready':
                        chunk['turn_id'] = turn_id_str
                        body._roadmap_preview_path = chunk['preview_path']
                    elif chunk.get('type') == 'web_search_results' and isinstance(chunk.get('results'), list):
                        seen_urls = {str(w.get('url') or '') for w in consulted_sources['web']}
                        for item in chunk['results']:
                            if isinstance(item, dict) and item.get('url') and str(item['url']) not in seen_urls:
                                seen_urls.add(str(item['url']))
                                consulted_sources['web'].append(item)
                    yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                else:
                    # The whole chunk is already durable. Smaller frames do not
                    # require extra transactions or expose uncommitted text.
                    for offset in range(0, len(chunk), _SSE_TEXT_MAX_CHARS):
                        data = json.dumps(
                            {"content": chunk[offset:offset + _SSE_TEXT_MAX_CHARS]},
                            ensure_ascii=False,
                        )
                        yield f"data: {data}\n\n"

            # F3: persist a visible completion notice, including reasoning-only truncation.
            if getattr(provider, "last_response_truncated", False):
                notice = "\n\n⚠️ 回答被截断，可以说「继续」。"
                collected_reply.append(notice)
                timeline_recorder.record_text(notice)
                await save_chat_progress(
                    body=body, user_id=user_id, content="".join(collected_reply), request_hash=request_hash,
                    timeline=timeline_recorder.snapshot(),
                )
                yield f"data: {json.dumps({'type': 'response_truncated_notice', 'message': notice.strip(), 'content': notice}, ensure_ascii=False)}\n\n"

            # Detect progress feedback before persistence and final success.
            full_reply = "".join(collected_reply)
            has_block_tool = any(r.get('tool_name') in ('present_question_set', 'present_mindmap')
                                 and r.get('status') == 'ok' for r in runtime_records)
            if not full_reply.strip() and has_block_tool and body.conversation_id:
                delivered = await delivery_events(user_id, body.conversation_id, turn_id_str)
                if delivered:
                    full_reply = t('请在题卡上作答。' if delivered[0]['kind'] == 'question_set' else '请查看下方导图。', request_locale(request))
                    collected_reply.append(full_reply)
                    timeline_recorder.record_text(full_reply)
                    await save_chat_progress(body=body, user_id=user_id, content=full_reply, request_hash=request_hash,
                                             timeline=timeline_recorder.snapshot())
                    yield sse({'content': full_reply})
            if not full_reply.strip() and body._roadmap_preview_path:
                full_reply = t('路线草案已准备好，确认后才会更新正式路线。', request_locale(request))
                collected_reply.append(full_reply)
                timeline_recorder.record_text(full_reply)
                await save_chat_progress(body=body, user_id=user_id, content=full_reply, request_hash=request_hash,
                                         timeline=timeline_recorder.snapshot())
                yield sse({'content': full_reply})
            if not full_reply.strip():
                raise ValueError("供应商没有返回回复内容，请重试")
            if (deferred_card and not runtime_stop_reason and not has_block_tool
                    and not getattr(provider, 'last_response_truncated', False)
                    and not any(r.get('tool_name') == 'user_steer' for r in runtime_records)):
                locale = request_locale(request)
                deferred_name = deferred_card['action'].name
                deferred_label = t('思维导图' if deferred_name == 'present_mindmap' else '题卡', locale)
                yield sse({'type': 'action_progress', 'message': t('正在准备{label}…', locale, label=deferred_label)})
                missing, outcome = await attach_after_explanation(**deferred_card, text=full_reply)
                has_block_tool = outcome == 'created'
                yield sse({'type': 'action_result', 'tool': deferred_name, 'status': outcome})
                if missing:
                    notice = '\n\n' + missing
                    full_reply += notice
                    collected_reply.append(notice)
                    timeline_recorder.record_text(notice)
                    await save_chat_progress(body=body, user_id=user_id, content=full_reply, request_hash=request_hash,
                                             timeline=timeline_recorder.snapshot())
                    yield sse({'content': notice})
            try:
                feedback = await detect_progress_feedback(body.message, full_reply, db)
                if feedback:
                    fb_data = json.dumps(
                        {"type": "progress_feedback", "feedback": feedback},
                        ensure_ascii=False,
                    )
                    yield f"data: {fb_data}\n\n"
            except Exception:
                pass

            try:
                seen_urls = {str(w.get('url') or '') for w in consulted_sources['web']}
                for rec in runtime_records:
                    if rec.get('tool_name') == 'web_search' and isinstance(rec.get('sources'), list):
                        for src in rec['sources']:
                            if isinstance(src, dict) and src.get('url') and str(src['url']) not in seen_urls:
                                seen_urls.add(str(src['url']))
                                consulted_sources['web'].append(src)
                body._offer_question_card = (not has_block_tool and not runtime_stop_reason
                    and not getattr(provider, 'last_response_truncated', False)
                    and not any(r.get('tool_name') == 'user_steer' for r in runtime_records)
                    and offer_candidate(body, selected_skill, move, full_reply, can_offer_card))
                if (move['review_reserved'] and not runtime_stop_reason and not has_block_tool
                        and not body._offer_question_card
                        and not getattr(provider, 'last_response_truncated', False)
                        and not any(r.get('tool_name') in ('present_question_set', 'record_practice_result', 'user_steer')
                                    or r.get('draft_id') for r in runtime_records)
                        and not learner_turn_used(full_reply)):
                    body._classroom_review = prompt_parts.classroom_review
                from app.services.coach_chat_store import persist_tool_receipts
                if body.replace_reply_id:
                    if runtime_stop_reason or getattr(provider, 'last_response_truncated', False):
                        yield sse({'error': '回复未完成，已保留原回答。'})
                        return
                    await persist_tool_receipts(user_id, body.conversation_id,
                                                 str(body.turn_id), runtime_records)
                # Only the G7 receipt records the planned policy. Legacy
                # ai.question.asked metrics cannot verify strategy execution.
                await _persist_streamed_chat_turn(
                    body=body,
                    full_reply=full_reply,
                    user_id=user_id,
                    timeline=timeline_recorder.snapshot(),
                    consulted=consulted_sources,
                )
                if not body.replace_reply_id:
                    await persist_tool_receipts(user_id, body.conversation_id,
                                                 str(body.turn_id), runtime_records,
                                                 stop_reason=runtime_stop_reason)
                if body.conversation_id and (has_block_tool or body._classroom_review or body._offer_question_card or body._teaching_demo):
                    for event in await delivery_events(user_id, body.conversation_id, turn_id_str):
                        yield sse(event)
            except Exception:
                error_data = json.dumps(
                    {"error": "AI 回复已生成，但消息保存失败。请重试，本次回复未确认持久化。"},
                    ensure_ascii=False,
                )
                yield f"data: {error_data}\n\n"
                return

            finished = True
            reply_complete = not runtime_stop_reason and not getattr(provider, 'last_response_truncated', False)
            await _record_terminal_turn(db, user_id, body, prompt_parts, context_bundle, provider,
                                        completed=reply_complete, entry='coach_chat', records=runtime_records)
            receipt_recorded = True
            resolved_provider = getattr(provider, "provider_name", None) or (
                selected_provider_names[0] if selected_provider_names else body.provider_name
            )
            resolved_model = getattr(provider, "model", None) or body.model
            await clear_unavailable_model_isolated(user_id, resolved_provider, resolved_model)
            if title_task is not None and body.conversation_id:
                try:
                    generated_title = await asyncio.wait_for(asyncio.shield(title_task), timeout=1.5)
                    if generated_title:
                        title_event = json.dumps(
                            {
                                "type": "conversation_title",
                                "conversation_id": int(body.conversation_id),
                                "title": generated_title,
                            },
                            ensure_ascii=False,
                        )
                        yield f"data: {title_event}\n\n"
                except (asyncio.TimeoutError, Exception):
                    pass
            # 保存成功后再发送结束标记，避免前端误判为可恢复成功。
            yield "data: [DONE]\n\n"
        except Exception as e:
            failure = classify_ai_failure(e)
            resolved_provider = getattr(provider, "provider_name", None) or (
                selected_provider_names[0] if selected_provider_names else body.provider_name
            )
            resolved_model = getattr(provider, "model", None) or body.model
            if should_mark_model_unavailable(failure.code, explicit_test=False):
                await record_model_unavailable_isolated(
                    user_id, resolved_provider, resolved_model, reason=failure.code,
                )
            logger.warning(
                "流式 AI 回复失败 conversation_id=%s user_id=%s code=%s status=%s",
                body.conversation_id, user_id, failure.code, failure.upstream_status,
            )
            error_payload = {
                "error": f"AI 回复失败：{failure.message}",
                **failure.metadata(),
            }
            if resolved_provider:
                error_payload["provider_name"] = resolved_provider
            if resolved_model:
                error_payload["model"] = resolved_model
            error_data = json.dumps(error_payload, ensure_ascii=False)
            yield f"data: {error_data}\n\n"
            return
        finally:
            from app.services.turn_steering import unregister_active_turn
            unregister_active_turn(str(body.turn_id))
            if not finished:
                # Cancellation cannot erase already emitted content. A hard process
                # exit leaves status=streaming, which history also shows as unfinished.
                with anyio.move_on_after(5, shield=True):
                    try:
                        await save_chat_progress(body=body, user_id=user_id,
                            content="".join(collected_reply), status="interrupted",
                            request_hash=request_hash,
                            timeline=timeline_recorder.snapshot(),
                            consulted=consulted_sources)
                        interruption_saved = True
                    except Exception as exc:
                        logger.warning("保存聊天中断状态失败: %s", safe_exception_summary(exc))
                if runtime_records or runtime_stop_reason:
                    from app.services.coach_chat_store import persist_tool_receipts
                    with anyio.move_on_after(5, shield=True):
                        try:
                            await persist_tool_receipts(user_id, body.conversation_id,
                                                        str(body.turn_id), runtime_records,
                                                        stop_reason=runtime_stop_reason)
                        except Exception as exc:
                            logger.warning('保存已执行的工具记录失败: %s', safe_exception_summary(exc))

    from app.services.agent_execution_stream import execution_event_stream
    from app.services.execution_journal import append_execution_event

    async def record_execution_metadata(event: dict) -> None:
        # Only conversation-based, user-owned turns have a replayable journal.
        # This is metadata only; text, tools' raw inputs and results are never
        # passed to the persistent log.
        if body.conversation_id:
            await append_execution_event(user_id, int(body.conversation_id), event)

    async def event_stream():
        from contextlib import aclosing
        try:
            # Explicitly close both generators: async-for alone does not close
            # its source when the SSE consumer disconnects between frames.
            async with aclosing(_event_stream()) as source:
                async with aclosing(execution_event_stream(
                    source, str(body.turn_id), on_metadata_event=record_execution_metadata,
                )) as events:
                    async for event in events:
                        yield event
        finally:
            if not receipt_recorded and not (progress and progress.get('existed')):
                # A client may disconnect after run_started, before entering
                # the producer's inner try/finally or receiving any text.
                if body.replace_reply_id and not interruption_saved:
                    with anyio.move_on_after(5, shield=True):
                        try:
                            await save_chat_progress(body=body, user_id=user_id, content='', status='interrupted',
                                                     request_hash=request_hash)
                        except Exception as exc:
                            logger.warning('Retry cleanup skipped: %s', type(exc).__name__)
                await _record_terminal_turn(db, user_id, body, prompt_parts, context_bundle, provider,
                                            completed=False, entry='coach_chat', records=runtime_records)
            await close_provider_safely(provider)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---- Non-streaming fallback ----

class ChatResponse(BaseModel):
    reply: str
    detected_materials: Optional[List[dict]] = None


@router.post("/send-sync", response_model=ChatResponse)
async def chat_send_sync(
    body: ChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    request: Request = None,
):
    """发送消息并一次性返回 AI 回复（非流式）"""
    if body.replace_reply_id:
        raise HTTPException(422, '请使用流式接口重新生成回答。')
    user_id = int(current_user.id)
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="消息不能为空")
    # Validate owner-scoped Skill before writing chat messages.
    selected_skill = await resolve_chat_skill_for_user(db, user_id, body.skill_id, body.message)

    # Verify conversation ownership if conversation_id is provided
    conv_obj_sync: Optional[ChatConversation] = None
    if body.conversation_id:
        conv_check = await db.execute(
            select(ChatConversation).where(
                ChatConversation.id == body.conversation_id,
                ChatConversation.user_id == user_id,
            )
        )
        conv_obj_sync = conv_check.scalar_one_or_none()
        if not conv_obj_sync:
            raise HTTPException(status_code=404, detail="对话不存在")

    # 合并手动选择的资料 ID
    manual_ids: List[int] = list(body.material_ids or [])
    if body.material_id and body.material_id not in manual_ids:
        manual_ids.append(body.material_id)
    if conv_obj_sync and conv_obj_sync.chapter_id and conv_obj_sync.material_id:
        manual_ids = [mid for mid in manual_ids if int(mid) != int(conv_obj_sync.material_id)]

    live_session, session_task = await _bound_study_session(db, user_id, body)
    question, block_questions, _ = question_intent(body.message, selected_skill)

    context_builder = ContextBuilder()
    system_prompt, detected, auto_selected = await _resolve_materials_and_build_prompt(
        message=body.message,
        manual_ids=manual_ids,
        conversation_id=body.conversation_id,
        db=db,
        user_id=user_id,
        chat_mode=body.chat_mode or "normal",
        context_builder=context_builder,
        browser_time_zone=(request.headers.get("X-Mnemox-Time-Zone") if request else None),
        learning_task_id=live_session.task_id if live_session and session_task else None,
        selected_skill=selected_skill,
        include_practice_tools=False,
        block_questions=block_questions,
        requested_practice=question,
    )

    prompt_parts_sync: Optional[_ChatPromptParts] = getattr(context_builder, '_prompt_parts', None)
    move = _lesson_turn_policy(body.message, prompt_parts_sync, block_questions=block_questions)
    independent = move['teaching_move'] == 'independent_check'
    controlled = _controlled_lesson_reply(body, prompt_parts_sync, move, request_locale(request))
    if controlled:
        await db.rollback()
        await _record_terminal_turn(db, user_id, body, prompt_parts_sync, _controlled_diagnostics(move), None,
                                    completed=True, entry='coach_chat_sync')
        return ChatResponse(reply=controlled)

    note_context_hits = []
    try:
        note_context_hits = [] if independent or move['self_directed'] else await search_note_context(
            db,
            user_id=user_id,
            query=body.message,
            limit=3,
        )
        for hit in note_context_hits:
            context_builder.add(f"note:{hit.id}", "note", {"title": hit.title,
                "text": hit.excerpt[:1800], "retrieval_mode": hit.retrieval_mode,
                "truncated": len(hit.excerpt) > 1800}, version=str(hit.updated_at) if hit.updated_at else None, priority=80)
    except Exception:
        logger.warning("构建同步对话笔记上下文失败")

    from app.services.coach_chat_store import load_coach_history, prepare_context_window
    history_rows = [] if independent else await load_coach_history(db, user_id, body.conversation_id,
        exclude_turn_id=str(body.turn_id), include_last_exercise=bool(move['allow_questions']))
    messages = [entry.wire() for entry in history_rows]
    is_project_scope_sync = bool(
        (prompt_parts_sync and (prompt_parts_sync.project_id is not None or prompt_parts_sync.chat_mode == "project"))
        or bool(getattr(conv_obj_sync, "project_id", None))
        or body.chat_mode == "project"
    )
    if conv_obj_sync and conv_obj_sync.chapter_id and not (prompt_parts_sync and prompt_parts_sync.session_switched):
        from app.services.chapter_focus_service import build_chapter_focus_context
        chapter_focus = await build_chapter_focus_context(
            db,
            user_id=user_id,
            chapter_id=int(conv_obj_sync.chapter_id),
            study_mode=conv_obj_sync.study_mode,
            is_opening_turn=(len(history_rows) == 0),
            focus_query=body.message,
            session_focus_query=prompt_parts_sync.session_focus_query if prompt_parts_sync else '',
            teaching_move=(prompt_parts_sync.session_context or {}).get('teaching_move') if prompt_parts_sync else None,
            include_teaching=bool(move['allow_questions']),
            explanation_scope=move['explanation_scope'],
        )
        await db.refresh(conv_obj_sync)
        if chapter_focus:
            if prompt_parts_sync is not None:
                prompt_parts_sync.set_chapter_focus(chapter_focus)
                if not history_rows and chapter_focus.get('material_id') and chapter_focus.get('chapter_id'):
                    prompt_parts_sync.opening_chapter = (chapter_focus['material_id'], chapter_focus['chapter_id'])
            else:
                system_prompt += "\n" + chapter_focus["prompt_block"]
            det_mat = chapter_focus.get("detected_material")
            if det_mat and not any(d.get("id") == det_mat["id"] for d in detected):
                detected.append(det_mat)
        try:
            from app.services.chapter_continuation_service import build_chapter_continuation_context
            chapter_cont = await build_chapter_continuation_context(
                db,
                user_id=user_id,
                chapter_id=int(conv_obj_sync.chapter_id),
                current_conversation_id=int(conv_obj_sync.id),
                current_history_count=len(history_rows),
            )
            if chapter_cont and chapter_cont.get("prompt_block"):
                if prompt_parts_sync is not None:
                    prompt_parts_sync.chapter_continuation_block = chapter_cont["prompt_block"]
                else:
                    system_prompt += "\n" + chapter_cont["prompt_block"]
        except Exception:
            logger.debug("跳过同步章节跨窗口续接上下文组装")
    if (not is_project_scope_sync and not independent and move['explanation_scope'] != 'brief'
            and not (prompt_parts_sync and prompt_parts_sync.session_switched)):
        try:
            from app.services.anchor_case_service import build_anchor_case_hot_card

            async with db.begin_nested():
                anchor_card_sync = await build_anchor_case_hot_card(
                    db,
                    user_id=user_id,
                    material_id=(int(conv_obj_sync.material_id) if (conv_obj_sync and conv_obj_sync.material_id) else body.material_id),
                    chapter_id=(int(conv_obj_sync.chapter_id) if (conv_obj_sync and conv_obj_sync.chapter_id) else None),
                    query=body.message or "",
                    allow_auto_create=bool(move['allow_questions']),
                )
            if anchor_card_sync and anchor_card_sync.get("auto_created"):
                try:
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise
            if anchor_card_sync and anchor_card_sync.get("prompt_block"):
                if prompt_parts_sync is not None:
                    prompt_parts_sync.anchor_case_block = anchor_card_sync["prompt_block"]
                else:
                    system_prompt += "\n" + anchor_card_sync["prompt_block"]
        except Exception as exc:
            logger.debug("跳过同步主线演进案例热卡组装: %s", safe_exception_summary(exc))
        from app.services.coach_conversation_search import recent_conversations_block
        recent = ("" if context_builder.source_diagnostics.get("zero_hit") else
                  await recent_conversations_block(db, user_id, body.conversation_id))
        if recent:
            recent_block_sync = (
                '[最近其他学习对话]\n'
                + wrap_untrusted_context('近期对话线索', recent, source='recent_conversations')
            )
            if prompt_parts_sync is not None:
                prompt_parts_sync.recent_conversations_block = recent_block_sync
            else:
                system_prompt += '\n' + recent_block_sync
    messages.append({"role": "user", "content": '请引导我进入独立复测。' if independent else body.message})

    selected_provider_names: list[str] = []
    try:
        provider = await AIProviderFactory.create_provider(
            provider_name=body.provider_name,
            model=body.model,
            db=db,
            scenario="chat_main",
            user_id=user_id,
            on_provider_selected=selected_provider_names.append,
        )
    except Exception as e:
        raise _chat_provider_error(
            e,
            creating=True,
            provider_name=(selected_provider_names[0] if selected_provider_names else body.provider_name),
            model=body.model,
        ) from None

    try:
        from app.services.coach_chat_store import plan_context_budget
        time_line_sync = await _coach_current_time_line(db, user_id, request)
        language_line_sync = language_instruction(request_locale(request))
        from app.services.coach_persona_service import build_coach_persona_prompt
        persona_prompt = await build_coach_persona_prompt(db, user_id,
            locale=request_locale(request), chat_mode=body.chat_mode or 'normal',
            user_message=body.message)
        skill_appendix_sync = '' if question else selected_skill_system_appendix(selected_skill)
        if prompt_parts_sync is not None:
            prompt_parts_sync.time_line = time_line_sync
            prompt_parts_sync.language_line = language_line_sync
            prompt_parts_sync.persona_prompt = persona_prompt
            prompt_parts_sync.skill_appendix = skill_appendix_sync
            from app.services.learner_dna_distillation_service import build_learner_dna_prompt_block
            from app.services.material_distillation_service import build_distilled_knowledge_index_hint
            prompt_parts_sync.learner_dna_block = await build_learner_dna_prompt_block(
                db, user_id, independent=bool(question),
            )
            if not question:
                try:
                    prompt_parts_sync.distilled_index_hint = await build_distilled_knowledge_index_hint(db, user_id)
                except Exception:
                    prompt_parts_sync.distilled_index_hint = ""
            assembled_sync_prompt, messages, context_bundle, budget_plan, compacted_messages = await _assemble_coach_window(
                db, user_id, body.conversation_id, history_rows, messages[-1], provider, prompt_parts_sync,
                context_builder, independent=independent,
            )
            # Persist only a successful digest; release reads before the reply model.
            if compacted_messages:
                await db.commit()
            else:
                await db.rollback()
            system_prompt, messages, context_bundle = _finalize_chat_context(
                assembled_sync_prompt, messages, provider, context_bundle,
                persona_prompt="",
                pre_assembled=True,
            )
        else:
            system_prompt += '\n' + time_line_sync
            system_prompt += '\n' + language_line_sync
            system_prompt += persona_prompt
            system_prompt += skill_appendix_sync
            budget_plan = plan_context_budget(provider, system_prompt, messages[-1])
            context_builder.token_budget = budget_plan.extras_cap
            context_bundle = context_builder.build()
            messages, system_prompt, compacted_messages = await prepare_context_window(
                db, user_id, body.conversation_id, history_rows,
                messages[-1], system_prompt, provider, plan=budget_plan,
                extras_tokens=estimate_tokens(context_bundle.render()))
            # Persist only a successful digest; release reads before the reply model.
            if compacted_messages:
                await db.commit()
            else:
                await db.rollback()
            system_prompt, messages, context_bundle = _finalize_chat_context(
                system_prompt, messages, provider, context_bundle, persona_prompt=persona_prompt)
        selected_sources = {item.source for item in context_bundle.items}
        note_context_hits = [hit for hit in note_context_hits if f"note:{hit.id}" in selected_sources]

        if body.web_search_enabled:
            raise HTTPException(
                status_code=400,
                detail="联网搜索目前仅支持流式对话接口。",
            )
    except BaseException:
        await close_provider_safely(provider)
        raise

    reply_complete = False
    try:
        try:
            reply = await provider.chat(
                messages=messages,
                system_prompt=system_prompt,
                temperature=0.7,
            )
        except Exception as exc:
            retry_messages = _lower_chat_context_from_error(provider, messages, system_prompt, exc)
            if retry_messages is None:
                raise
            reply = await provider.chat(
                messages=retry_messages, system_prompt=system_prompt, temperature=0.7,
            )
        if not move['allow_questions'] and not question and reply:
            reply = without_extra_request(reply)
        if getattr(provider, "last_response_truncated", False):
            reply += "\n\n⚠️ 回答被截断，可以说「继续」。"
        merged_detected = []
        seen_ids = set()
        for item in detected + auto_selected:
            if item["id"] in seen_ids:
                continue
            seen_ids.add(item["id"])
            merged_detected.append(item)

        resolved_provider = getattr(provider, "provider_name", None) or (
            selected_provider_names[0] if selected_provider_names else body.provider_name
        )
        resolved_model = getattr(provider, "model", None) or body.model
        if (reply or "").strip():
            await clear_unavailable_model_isolated(user_id, resolved_provider, resolved_model)
            reply_complete = not getattr(provider, 'last_response_truncated', False)
        return ChatResponse(
            reply=reply,
            detected_materials=merged_detected if merged_detected else None,
        )
    except Exception as e:
        failure = classify_ai_failure(e)
        resolved_provider = getattr(provider, "provider_name", None) or (
            selected_provider_names[0] if selected_provider_names else body.provider_name
        )
        resolved_model = getattr(provider, "model", None) or body.model
        if should_mark_model_unavailable(failure.code, explicit_test=False):
            await record_model_unavailable_isolated(
                user_id, resolved_provider, resolved_model, reason=failure.code,
            )
        raise _chat_provider_error(
            e, provider_name=resolved_provider, model=resolved_model,
        ) from None
    finally:
        await _record_terminal_turn(db, user_id, body, prompt_parts_sync, context_bundle, provider,
                                    completed=reply_complete, entry='coach_chat_sync')
        await close_provider_safely(provider)
