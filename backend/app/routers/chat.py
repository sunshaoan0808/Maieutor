"""AI 对话路由"""
import asyncio
import base64
import binascii
import json
import logging
import re
import time
from uuid import UUID, uuid4
import anyio
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from sqlalchemy.exc import OperationalError
from pydantic import BaseModel, Field, PrivateAttr
from typing import Any, AsyncIterator, List, Optional

from app.services.background_runner import chat_turn_enrichment_runner
from app.services.chat_skill_service import resolve_chat_skill_for_user, selected_skill_system_appendix
from app.services.chat_progress import chat_request_hash, save_chat_progress
from app.database import get_db
from app.i18n import language_instruction, request_locale, t, user_locale
from app.ai.factory import AIProviderFactory
from app.ai.rag_service import get_rag_service
from app.services.retrieval_router import RetrievalRouter
from app.models.material import Material
from app.models.chat import (
    ChatConversation,
    ChatMessage as ChatMessageModel,
    ChatProject,
    ChatProjectMaterial,
)
from app.models.session import Conversation as StudyConversation, StudySession
from app.services.memory_service import (
    build_memory_prompt_fragment,
    detect_progress_feedback,
    get_conversation_summary_text,
    get_relevant_memories,
    upsert_conversation_summary,
    upsert_user_memories_from_turn,
)
from app.services.context_builder import ContextBuilder, add_personal_context, estimate_tokens
from app.services.learning_session_context import build_learning_session_context
from app.services.teaching_policy_service import COACH_SYSTEM_PROMPT
from app.services.context_policy import request_for_user
from app.services.note_context_service import (
    build_note_context_prompt,
    search_note_context,
    to_note_context_indicators,
)
from app.services.search_settings_service import get_search_settings_dict
from app.services.search_cache_service import search_web_with_cache
from app.services.web_search import SearchProviderSettings, WebSearchResult, search_web

from app.config import settings
from app.auth import get_current_user
from app.models.user import User
from app.utils.ai_errors import classify_ai_failure
from app.utils.error_safety import safe_exception_summary
from app.utils.prompt_safety import wrap_untrusted_context

logger = logging.getLogger(__name__)

_SQLITE_LOCK_RETRY_DELAYS = (0.25, 0.75, 1.5, 3.0)
# Streaming checkpoints: roughly two short write transactions per second per
# active stream instead of one every 150 ms.
_PROGRESS_FLUSH_INTERVAL_SECONDS = 0.5
_PROGRESS_FLUSH_MAX_CHARS = 2048
WEB_SEARCH_MODE_AUTO = "auto"
WEB_SEARCH_MODE_PROVIDER_HOSTED = "provider_hosted"
WEB_SEARCH_MODE_APP_SEARCH = "app_search"
WEB_SEARCH_MODE_GROK_SUMMARY = "grok_summary"
WEB_SEARCH_MODE_TAVILY = "tavily"
WEB_SEARCH_MODE_LOCAL_FALLBACK = "local_fallback"
_WEB_SEARCH_MODES = {
    WEB_SEARCH_MODE_AUTO,
    WEB_SEARCH_MODE_PROVIDER_HOSTED,
    WEB_SEARCH_MODE_APP_SEARCH,
    WEB_SEARCH_MODE_GROK_SUMMARY,
    WEB_SEARCH_MODE_TAVILY,
    WEB_SEARCH_MODE_LOCAL_FALLBACK,
}
_DEFAULT_GROK_SEARCH_PROVIDER_NAME = "openai-grok"
_URL_PATTERN = re.compile(r"https?://[^\s<>()\"']+")


# Correction markers that suggest the user made a mistake
_CORRECTION_MARKERS = [
    # 中文纠正标识
    "不正确", "不对", "错了", "纠正", "更正", "准确地说", "应该是",
    "正确的是", "其实", "不太准确", "需要注意", "请注意",
    "让我纠正", "让我重新解释", "这里有个误解",
    "常见误解", "常见错误", "不完全正确",
    "有一点偏差", "不够准确", "并非如此",
    "事实上", "实际上", "严格来说",
    # 英文纠正标识
    "not correct", "actually", "incorrect", "wrong",
    "misconception", "let me correct", "let me clarify",
    "that's not quite", "not exactly", "not quite right",
    "common mistake", "be careful", "important to note",
]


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
    # Asking a question does not demonstrate a misconception. Only the user's
    # own declarative answers can become candidate wrong questions.
    cleaned_user = " ".join((user_msg or "").split())
    if not cleaned_user or cleaned_user.endswith(("?", "？")):
        return
    if not any(marker in (ai_reply or "").lower() for marker in _CORRECTION_MARKERS):
        return

    from app.services.behavior_evidence_service import resolve_analysis_time_zone
    from app.services.coach_time_service import current_time_line
    zone, origin = await resolve_analysis_time_zone(db, user_id)
    time_line = current_time_line(zone, unknown_time_zone=(origin != 'coach_preference'))
    prompt = (
        "你是错题检测器。只判断用户自己陈述的观点或给出的答案是否有知识性错误。"
        "用户只是在提问不算错误；AI 自己的更正、补充和 AI 前面的错误也不算。"
        "每条结果必须提供 evidence，逐字摘自本次【用户消息】里出错的说法。"
        "只输出最多2条的 JSON 数组：\n"
        '[{"content":"错误的问题/概念","answer":"正确答案","explanation":"错误原因","evidence":"用户原话"}]\n'
        "找不到用户自己的明确错误就输出 []；不要解释。\n"
        + time_line + "\n"
        + wrap_untrusted_context(
            "待检测对话",
            f"用户消息：{user_msg[:500]}\nAI回复：{ai_reply[:800]}",
            source="chat_turn",
        )
    )
    try:
        from app.ai.factory import AIProviderFactory
        import re as _re
        from app.services.coach_drafts import create_action_draft
        from app.services.notification_service import record_notification

        provider = await AIProviderFactory.create_provider(
            db=db, scenario="wrong_detect", user_id=user_id)
        raw = await provider.chat(
            messages=[{"role": "user", "content": prompt}],
            system_prompt="你是错题检测器。"+time_line+"\n只输出 JSON 数组。\n" + language_instruction(await user_locale(db, user_id)),
            temperature=0.1,
        )
        reply = (raw or "").strip()
        if reply.startswith("###"):
            return
        if reply.startswith("```"):
            reply = _re.sub(r"^```(?:json)?", "", reply, flags=_re.IGNORECASE).strip()
            if reply.endswith("```"):
                reply = reply[:-3].strip()
        items = json.loads(reply)
        if not isinstance(items, list):
            return
        accepted = 0
        for item in items[:2]:
            if not isinstance(item, dict):
                continue
            evidence = " ".join(str(item.get("evidence") or "").split())
            if len(evidence) < 4 or evidence not in cleaned_user:
                continue
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            draft = await create_action_draft(
                user_id, conversation_id, turn_id, f"auto_wrong:{accepted}",
                "add_wrong_question", {
                    "content": content,
                    "answer": str(item.get("answer") or ""),
                    "explanation": str(item.get("explanation") or ""),
                })
            if draft.get("status") == "pending":
                accepted += 1
        if accepted:
            locale = await user_locale(db, user_id)
            await record_notification(
                db, user_id, kind="wrong_question",
                title=t("教练发现了可能的错题，等你确认", locale),
                body=t("确认后才会收入错题本；说得不对就点「忽略」。", locale),
                route=f"/conversations/{conversation_id}", action_label=t("去确认", locale),
                dedupe_key=f"auto_wrong:{conversation_id}:{turn_id}",
            )
            await db.flush()
    except Exception as exc:
        logger.warning("错题候选检测失败: %s", safe_exception_summary(exc))


router = APIRouter()


@router.get('/tool-support')
async def coach_tool_support(
    provider_name: Optional[str] = None, model: Optional[str] = None,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    """Only provider metadata, not credentials, is returned."""
    try:
        from app.ai.tool_compat import tool_available
        provider = await AIProviderFactory.create_provider(
            db=db, user_id=current_user.id, provider_name=provider_name,
            model=model, scenario='chat_main')
        supported = bool(provider.codec and provider.supports_tool_calling() and
                         tool_available(provider.api_protocol,
                                        getattr(provider, 'base_url', ''), provider.model))
        return {'supports_tools': supported}
    except Exception:
        return {'supports_tools': False}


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

MAX_TOTAL_CHARS = 30000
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
        if m and m.content:
            out.append({"id": m.id, "title": m.title, "content": m.content})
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

    small_materials = [m for m in materials_data if len(m["content"]) <= threshold]
    large_materials = [m for m in materials_data if len(m["content"]) > threshold]

    builder = context_builder if context_builder is not None else ContextBuilder()

    def add_fallback():
        remaining = MAX_TOTAL_CHARS
        for mat in large_materials:
            if remaining <= 0:
                break
            excerpt = mat["content"][:min(remaining, 5000)]
            remaining -= len(excerpt)
            record_pages(mat["id"], excerpt)
            builder.add(f"material:{mat['id']}", "material", {"title": mat["title"],
                "text": excerpt, "truncated": len(excerpt) < len(mat["content"]),
                "retrieval_mode": "fallback_excerpt"}, priority=85, truncatable=True)

    # 小资料：全文注入，但明确标记为不可信资料上下文，防止资料内 prompt injection 越权。
    for i, mat in enumerate(small_materials):
        record_pages(mat["id"], mat["content"])
        builder.add(f"material:{mat['id']}", "material", {"title": mat["title"], "text": mat["content"]},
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
                    record_pages(chunk.get("material_id"), chunk.get("text"))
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

    page_hint = ""
    if material_pages and any(material_pages.values()):
        page_hint = "\n资料片段中若包含 [第 N 页] 页码标记，引用具体内容时可用 [P.N] 标注出处页码，方便用户核对原文。"

    return BASE_SYSTEM_PROMPT + page_hint + ("\n" + builder.build().render() if context_builder is None else "")


def _fallback_large_materials(materials: List[dict]) -> str:
    """大资料回退：截断注入。"""
    remaining = MAX_TOTAL_CHARS
    parts = []
    truncated = False

    for mat in materials:
        if remaining <= 0:
            truncated = True
            break
        content = mat["content"]
        if len(content) > remaining:
            content = content[:remaining]
            truncated = True
        remaining -= len(content)
        parts.append(wrap_untrusted_context(f"资料截断：{mat['title']}", content, source=f"material:{mat.get('id')}"))

    text = "".join(parts)
    if truncated:
        text += "（注意：资料内容较长，以上仅为部分内容）\n"
    text += "--- 资料内容结束 ---\n"
    return text


async def _get_material_briefs(ids: List[int], db: AsyncSession, user_id: int) -> List[dict]:
    """返回当前用户资料简要信息，供前端展示自动命中的资料标签。"""
    if not ids:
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
) -> tuple[str, List[dict], List[dict]]:
    """解析资料 ID 并构建系统提示词

    Returns:
        (system_prompt, detected_materials, auto_selected_materials)
    """
    project_id: Optional[int] = None
    project_material_ids: List[int] = []
    if conversation_id:
        conv_result = await db.execute(
            select(ChatConversation).where(
                ChatConversation.id == conversation_id,
                ChatConversation.user_id == user_id,
            )
        )
        conv = conv_result.scalar_one_or_none()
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
    detected = await _detect_materials_from_message(message, db, user_id=user_id)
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
    if not all_ids and _looks_like_read_materials_intent(message):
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
    system_prompt = await _build_system_prompt_with_rag(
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

    # 根据 chat_mode 注入对应的用户自定义或默认 prompt
    try:
        from app.routers.prompt_templates import get_user_prompt, DEFAULT_PROMPTS
        mode_prompt = ""
        if chat_mode == "coach":
            mode_prompt = await get_user_prompt(db, user_id, "coach")
            system_prompt = mode_prompt + "\n" + system_prompt
        elif chat_mode in DEFAULT_PROMPTS:
            mode_prompt = await get_user_prompt(db, user_id, chat_mode)
            system_prompt = mode_prompt + "\n" + system_prompt
        elif chat_mode == "normal":
            # normal 模式用 coach prompt 作为基础人格
            mode_prompt = await get_user_prompt(db, user_id, "coach")
            system_prompt = mode_prompt + "\n" + system_prompt
    except Exception as _mpe:
        logger.warning("模式 prompt 注入失败: %s", safe_exception_summary(_mpe))

    # 记忆和摘要
    try:
        if conversation_id:
            summary = await get_conversation_summary_text(
                conversation_id, db, user_id=user_id, include_current_summary=False
            )
            context_builder.add(f"conversation:{conversation_id}:summary", "history", summary, priority=75)
    except Exception as e:
        logger.warning("构建记忆/摘要提示失败: %s", safe_exception_summary(e))

    from app.services.coach_persona_service import COACH_SAFETY_RULES
    teaching = COACH_SYSTEM_PROMPT if chat_mode in ("normal", "coach") else ""
    system_prompt = COACH_SAFETY_RULES + "\n" + teaching + "\n" + system_prompt
    if teaching and project_id is None:
        try:
            async with db.begin_nested():
                session_context = await build_learning_session_context(
                    db, user_id, task_id=learning_task_id, topic=message, skill=selected_skill,
                )
            context_builder.add("learning_session:shared", "state", session_context,
                                version=session_context["context_version"], priority=86)
        except Exception as exc:
            logger.warning("学习会话上下文暂不可用 error_type=%s", type(exc).__name__)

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
                system_prompt += "\n\n" + wrap_untrusted_context(
                    "项目自定义指令",
                    str(proj.default_instructions),
                    source=f"project:{proj.id}",
                    max_chars=2000,
                )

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
        from dataclasses import replace
        request = replace(request, conversation_id=conversation_id)
        await add_personal_context(context_builder, db, user_id, request)
    except Exception as exc:
        logger.warning("阶段性理解上下文暂不可用: %s", safe_exception_summary(exc))

    bundle = context_builder.build()
    if not shared_context:
        system_prompt += "\n\n" + bundle.render()
    logger.info("context assembled policy=%s tokens=%s selected=%s", bundle.diagnostics["policy_version"],
        bundle.diagnostics["estimated_tokens"], len(bundle.items))
    # One F8 entry point covers defaults, custom prompts, streaming and sync.
    from app.services.coach_answer_feedback import COACH_PRACTICE_INSTRUCTIONS
    system_prompt += "\n" + COACH_PRACTICE_INSTRUCTIONS
    if not shared_context:
        from app.services.coach_persona_service import build_coach_persona_prompt
        system_prompt += await build_coach_persona_prompt(db, user_id,
            locale=await user_locale(db, user_id), chat_mode=chat_mode)
    return system_prompt, detected, auto_selected


async def _get_project_material_ids(conversation_id: int, db: AsyncSession, user_id: int) -> List[int]:
    """获取对话所属项目绑定的资料 ID 列表。"""
    conv_result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == user_id,
        )
    )
    conv = conv_result.scalar_one_or_none()
    if not conv or not conv.project_id:
        return []

    assoc_result = await db.execute(
        select(ChatProjectMaterial.material_id)
        .join(Material, ChatProjectMaterial.material_id == Material.id)
        .where(
            ChatProjectMaterial.project_id == conv.project_id,
            Material.user_id == user_id,
        )
    )
    return [row[0] for row in assoc_result.all()]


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
        .where(Material.content.is_not(None), Material.user_id == user_id)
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
    turn_id: UUID = Field(default_factory=uuid4)
    message: str
    history: Optional[List[ChatMessage]] = None
    material_id: Optional[int] = None
    material_ids: Optional[List[int]] = None
    conversation_id: Optional[int] = None
    study_session_id: Optional[int] = None
    image_data: Optional[List[str]] = None
    chat_mode: Optional[str] = "normal"  # "normal" | "coach"
    skill_id: Optional[str] = Field(default=None, max_length=64)
    provider_name: Optional[str] = None
    model: Optional[str] = None
    web_search_enabled: bool = False
    web_search_mode: str = WEB_SEARCH_MODE_AUTO
    web_search_provider_name: Optional[str] = None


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


def _is_sqlite_database_locked(exc: Exception) -> bool:
    if isinstance(exc, OperationalError) and "database is locked" in str(exc).lower():
        return True
    return "sqlite3.operationalerror" in str(exc).lower() and "database is locked" in str(exc).lower()


async def _persist_streamed_chat_turn_once(
    *,
    body: ChatRequest,
    full_reply: str,
    user_id: int,
    sessionmaker,
) -> None:
    await save_chat_progress(body=body, user_id=user_id, content=full_reply,
                             status="completed", sessionmaker=sessionmaker)


async def _persist_streamed_chat_turn(
    *,
    body: ChatRequest,
    full_reply: str,
    user_id: int,
    sessionmaker=None,
) -> Optional[asyncio.Task]:
    """Persist the recoverable part of a streamed chat turn before SSE success.

    Post-turn enrichment is detached from the stream and returned as a task:
    the client gets ``[DONE]`` without waiting for extra model calls, and a
    disconnect after the core save can no longer cancel memory extraction.
    """
    if not (body.conversation_id or body.study_session_id):
        return None

    if sessionmaker is None:
        from app.database import async_session_maker
        sessionmaker = async_session_maker

    for attempt, delay in enumerate((0, *_SQLITE_LOCK_RETRY_DELAYS), start=1):
        if delay:
            await asyncio.sleep(delay)
        try:
            await _persist_streamed_chat_turn_once(
                body=body,
                full_reply=full_reply,
                user_id=user_id,
                sessionmaker=sessionmaker,
            )
            break
        except Exception as exc:
            if _is_sqlite_database_locked(exc) and attempt <= len(_SQLITE_LOCK_RETRY_DELAYS):
                logger.warning(
                    "流式对话核心消息保存遇到 SQLite 写锁，准备重试: attempt=%s conversation_id=%s study_session_id=%s user_id=%s",
                    attempt,
                    body.conversation_id,
                    body.study_session_id,
                    user_id,
                )
                continue
            logger.warning(
                "流式对话核心消息保存失败: conversation_id=%s study_session_id=%s user_id=%s err=%s",
                body.conversation_id,
                body.study_session_id,
                user_id,
                safe_exception_summary(exc),
            )
            raise

    if not body.conversation_id:
        return None

    # Capture plain values only: the request body may hold base64 images.
    conversation_id = int(body.conversation_id)
    message = body.message
    chat_mode = body.chat_mode or "normal"
    return chat_turn_enrichment_runner.submit(
        ("conversation", int(user_id), conversation_id),
        lambda: _enrich_streamed_chat_turn(
            conversation_id=conversation_id,
            message=message,
            full_reply=full_reply,
            chat_mode=chat_mode,
            turn_id=str(body.turn_id),
            user_id=int(user_id),
            sessionmaker=sessionmaker,
        ),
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
) -> None:
    """Best-effort summary, memory, reflection, mistake and event enrichment."""
    async with sessionmaker() as enrich_db:
        try:
            try:
                from app.services.coach_idle_digest_worker import run_digest_job
                await run_digest_job(sessionmaker, user_id, conversation_id)
            except Exception as e:
                await enrich_db.rollback()
                logger.warning('对话摘要调度失败 code=%s', classify_ai_failure(e).code)

            try:
                from app.services.coach_chat_store import proactive_compact_conversation
                await proactive_compact_conversation(enrich_db, user_id, conversation_id)
                await enrich_db.commit()
            except Exception as e:
                await enrich_db.rollback()
                logger.warning('后台上下文预整理失败: %s', safe_exception_summary(e))

            try:
                await _detect_and_create_wrong_questions(
                    message,
                    full_reply,
                    conversation_id,
                    enrich_db,
                    user_id=user_id,
                    turn_id=turn_id,
                )
                await enrich_db.commit()
            except Exception as e:
                await enrich_db.rollback()
                logger.warning("错题自动检测失败: %s", safe_exception_summary(e))

            try:
                from app.services.event_tracker import EventTracker as _ET
                from app.models.learning_event import EventType as _EVT
                _tracker = _ET(enrich_db, user_id=user_id)
                await _tracker.track(
                    event_type=_EVT.AI_QUESTION_ASKED,
                    event_data={
                        "conversation_id": conversation_id,
                        "message_len": len(message),
                        "reply_len": len(full_reply),
                        "chat_mode": chat_mode,
                    },
                    session_id=str(conversation_id),
                )
                await enrich_db.commit()
            except Exception as e:
                await enrich_db.rollback()
                logger.warning("学习事件追踪失败: %s", safe_exception_summary(e))
        except Exception as exc:
            await enrich_db.rollback()
            logger.warning(
                "流式对话后处理失败，但核心消息已保存: conversation_id=%s user_id=%s err=%s",
                conversation_id,
                user_id,
                safe_exception_summary(exc),
            )




def _chat_provider_error(exc: Exception, *, creating: bool = False) -> HTTPException:
    failure = classify_ai_failure(exc)
    detail = failure.metadata()
    if creating and failure.configuration:
        detail["code"] = "AI_PROVIDER_NOT_CONFIGURED"
        status_code = 400
    else:
        status_code = 500
    prefix = "无法创建 AI 提供商" if creating else "AI 回复失败"
    detail["message"] = f"{prefix}：{failure.message}"
    return HTTPException(status_code=status_code, detail=detail)


def _format_web_search_context(results: list[WebSearchResult]) -> str:
    lines: list[str] = []
    for index, item in enumerate(results, start=1):
        provider = getattr(item, "source_provider", "local")
        domain = getattr(item, "source_domain", None)
        credibility = getattr(item, "credibility_score", None)
        merged = getattr(item, "merged_from_providers", None) or []
        source_bits = [f"搜索来源: {provider}"]
        if domain:
            source_bits.append(f"域名: {domain}")
        if credibility is not None:
            source_bits.append(f"可信度: {credibility:.2f}")
        if len(merged) > 1:
            source_bits.append(f"合并来源: {', '.join(merged)}")
        lines.append(
            "\n".join(
                [
                    f"[{index}] {item.title}",
                    f"URL: {item.url}",
                    f"摘要: {item.snippet or '无摘要'}",
                    *source_bits,
                ]
            )
        )
    return "\n\n".join(lines)


def _is_hosted_web_search_unsupported(exc: Exception) -> bool:
    text = str(exc).lower()
    return (
        "当前供应商不支持 openai 内置联网搜索" in text
        or "当前供应商不支持工具调用联网搜索" in text
        or ("does not support" in text and "web_search" in text)
        or ("unsupported" in text and "web_search" in text)
        or ("unsupported" in text and "tool" in text)
        or ("tool_choice" in text and "no tools were specified" in text)
        or ("tool choice" in text and "no tools were specified" in text)
        or ("不支持" in text and "工具" in text)
    )


def _message_text_for_token_budget(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif item.get("type") == "image_url":
                parts.append("[image]")
        return "\n".join(parts)
    return str(content or "")


def _estimate_message_tokens(message: dict) -> int:
    text = _message_text_for_token_budget(message)
    role = str(message.get("role") or "")
    return max(1, estimate_tokens(text + role) + 4)


def _starting_with_user(messages: list[dict]) -> list[dict]:
    """Providers such as Anthropic require the conversation to open with a user turn."""
    start = next((index for index, message in enumerate(messages) if message.get("role") == "user"), len(messages))
    return messages[start:]


def _history_messages(history: Optional[List[ChatMessage]]) -> list[dict]:
    """Prior turns that are safe to resend to any provider.

    A failed turn is stored as an empty interrupted reply. Resending it makes
    Anthropic reject every later turn of the conversation, so only non-empty
    user/assistant messages are kept.
    """
    messages = [
        {"role": msg.role, "content": msg.content}
        for msg in history or []
        if msg.role in {"user", "assistant"} and (msg.content or "").strip()
    ]
    return _starting_with_user(messages)


async def _coach_current_time_line(db: AsyncSession, user_id: int, request: Request) -> str:
    from app.models.coach import CoachPreference
    from app.services.coach_time_service import resolve_coach_time_zone, current_time_line
    # Lightweight unit-route adapters may not implement scalar(); the real
    # authenticated request always has an AsyncSession.
    saved = (await db.scalar(select(CoachPreference.time_zone).where(
        CoachPreference.user_id == user_id))) if hasattr(db, 'scalar') else None
    browser = request.headers.get('X-Mnemox-Time-Zone') if request else None
    locale = request.headers.get('X-Mnemox-Locale', 'zh-CN') if request else 'zh-CN'
    zone, unknown = resolve_coach_time_zone(browser, saved)
    return current_time_line(zone, locale, unknown_time_zone=unknown)


def _finalize_chat_context(system_prompt, messages, provider, bundle, *,
                           tool_tokens: int = 0, persona_prompt: str = ""):
    """Assemble the already budgeted request; never independently trim history."""
    from app.ai.model_profile import compute_budget, resolve_profile
    from app.services.coach_chat_store import estimate_wire_messages

    profile = getattr(provider, "model_profile", None) or resolve_profile(
        getattr(provider, "base_url", ""), getattr(provider, "model", "unknown"),
        user={"context_window": getattr(provider, "max_context_tokens", None)})
    if isinstance(bundle, ContextBuilder):
        bundle = bundle.build()
    text = bundle.render()
    from app.services.coach_persona_service import append_context_then_persona
    combined = append_context_then_persona(system_prompt, text, persona_prompt)
    estimated_input = estimate_tokens(combined) + estimate_wire_messages(messages)
    budget = compute_budget(profile, input_tokens=estimated_input, tool_tokens=tool_tokens)
    if budget.output_limit <= 0:
        raise HTTPException(422, '当前问题与必要指令超过上下文上限，请缩短问题或提高模型的上下文上限。')
    provider.max_context_tokens = budget.effective_context
    provider.max_output_tokens = budget.output_limit
    return combined, messages, bundle


def _lower_chat_context_from_error(provider, messages: list[dict], system_prompt: str,
                                   exc: Exception) -> list[dict] | None:
    """One-shot 400 context retry, without replaying previously emitted tokens.

    S3 will replace this loss-prone tail trimming with a durable AI digest.
    """
    from dataclasses import replace
    from app.ai.model_capability_store import classify_capability_error
    from app.ai.model_profile import compute_budget, resolve_profile

    learned = classify_capability_error(exc)
    window = learned.get('context_window')
    if not window:
        return None
    old = getattr(provider, 'model_profile', None)
    if old is None:
        old = resolve_profile(getattr(provider, 'base_url', ''), getattr(provider, 'model', 'unknown'))
    new_window = min(old.model_window or old.context_window, window)
    if new_window >= getattr(provider, 'max_context_tokens', old.context_window):
        return None
    profile = replace(old, model_window=new_window)
    required = estimate_tokens(system_prompt) + _estimate_message_tokens(messages[-1]) + 16
    if required >= new_window:
        return None
    trimmed = _trim_messages_for_context_budget(messages, new_window - estimate_tokens(system_prompt) - 16)
    estimated_input = estimate_tokens(system_prompt) + sum(_estimate_message_tokens(m) for m in trimmed) + 16
    budget = compute_budget(profile, input_tokens=estimated_input,
                            tool_tokens=min(1024, max(0, new_window // 20)))
    if budget.output_limit <= 0:
        return None
    provider.model_profile = profile
    provider.max_context_tokens = budget.effective_context
    provider.max_output_tokens = budget.output_limit
    return trimmed


async def _stream_chat_with_context_retry(stream_method, provider, messages,
                                          system_prompt, temperature):
    current = messages
    for attempt in range(2):
        emitted = False
        try:
            async for part in stream_method(messages=current, system_prompt=system_prompt,
                                            temperature=temperature):
                emitted = True
                yield part
            return
        except Exception as exc:
            if attempt or emitted:
                raise
            trimmed = _lower_chat_context_from_error(provider, current, system_prompt, exc)
            if trimmed is None:
                raise
            current = trimmed


def _trim_messages_for_context_budget(messages: list[dict], max_context_tokens: Optional[int]) -> list[dict]:
    if not max_context_tokens or max_context_tokens <= 0:
        return messages
    if not messages:
        return messages

    # Keep the most recent contiguous turns. Skipping an oversized message and
    # continuing would hand the model answers without their questions.
    remaining = max_context_tokens
    selected_reversed: list[dict] = []
    for message in reversed(messages):
        cost = _estimate_message_tokens(message)
        if selected_reversed and cost > remaining:
            break
        selected_reversed.append(message)
        remaining -= cost

    selected_reversed.reverse()
    return _starting_with_user(selected_reversed) or [messages[-1]]


def _normalize_web_search_mode(raw: Optional[str]) -> str:
    mode = (raw or WEB_SEARCH_MODE_AUTO).strip().lower()
    if mode not in _WEB_SEARCH_MODES:
        return WEB_SEARCH_MODE_AUTO
    return mode


def _extract_urls(text: str) -> list[str]:
    seen: set[str] = set()
    urls: list[str] = []
    for match in _URL_PATTERN.findall(text or ""):
        url = match.rstrip(".,);]}>\"'")
        if not url.startswith(("http://", "https://")):
            continue
        key = url.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        urls.append(url)
    return urls


def _strip_markdown_fences(text: str) -> str:
    cleaned = (text or "").strip()
    if not cleaned.startswith("```"):
        return cleaned
    lines = cleaned.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _parse_search_summary_payload(raw_text: str) -> tuple[str, list[dict]]:
    cleaned = _strip_markdown_fences(raw_text)
    candidates = [cleaned]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        candidates.append(cleaned[start : end + 1])

    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue

        summary = str(
            data.get("summary")
            or data.get("answer")
            or data.get("content")
            or ""
        ).strip()
        sources_raw = data.get("sources") or data.get("results") or []
        results: list[dict] = []
        for item in sources_raw:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            results.append(
                {
                    "title": str(item.get("title") or url).strip(),
                    "url": url,
                    "snippet": str(item.get("snippet") or "").strip(),
                }
            )
        if summary or results:
            return summary, results[:5]

    urls = _extract_urls(cleaned)
    fallback_results = [
        {"title": url, "url": url, "snippet": ""}
        for url in urls[:5]
    ]
    return cleaned, fallback_results


async def _collect_stream_text(stream: AsyncIterator[str], *, max_chars: int = 16000) -> str:
    parts: list[str] = []
    total = 0
    async for chunk in stream:
        text = str(chunk)
        if not text:
            continue
        parts.append(text)
        total += len(text)
        if total >= max_chars:
            break
    return "".join(parts)


async def _build_provider_search_summary_prompt(
    *,
    query: str,
    db: AsyncSession,
    user_id: int,
    provider_name: Optional[str] = None,
) -> tuple[str, list[dict]]:
    search_provider_name = (provider_name or _DEFAULT_GROK_SEARCH_PROVIDER_NAME).strip()
    search_provider = await AIProviderFactory.create_provider(
        provider_name=search_provider_name,
        db=db,
        scenario="chat_main",
        user_id=user_id,
    )

    if not search_provider.supports_web_search():
        raise ValueError("选定的搜索提供商不支持联网搜索。")

    stream_method = getattr(search_provider, "chat_stream_with_web_search", None)
    if not callable(stream_method):
        raise ValueError("选定的搜索提供商不支持联网搜索。")

    summary_instruction = (
        "你是一名联网研究助手。请先搜索网页，再输出严格 JSON 对象，不要使用 Markdown 代码块。"
        '格式必须是 {"summary":"...","sources":[{"title":"...","url":"...","snippet":"..."}]}。'
        "summary 请简洁总结；sources 保留 2-5 个最重要来源；url 必须是绝对链接。"
    )
    summary_instruction += "\n" + language_instruction(await user_locale(db, user_id))
    raw_summary = await _collect_stream_text(
        stream_method(
            messages=[{"role": "user", "content": query}],
            system_prompt=summary_instruction,
            temperature=0.1,
        )
    )
    summary, results = _parse_search_summary_payload(raw_summary)
    if not summary and not results:
        raise ValueError("搜索提供商没有返回可用搜索结果。")

    payload_parts: list[str] = []
    if summary:
        payload_parts.append(f"搜索总结:\n{summary}")
    if results:
        payload_parts.append(
            "来源链接:\n"
            + _format_web_search_context(
                [WebSearchResult(**item) for item in results]
            )
        )
    wrapped = wrap_untrusted_context(
        "联网搜索结果（专用搜索提供商总结）",
        "\n\n".join(payload_parts),
        source=f"search_provider:{search_provider_name}",
        max_chars=8000,
    )
    prompt = (
        "\n\n用户开启了联网搜索。下面是由专用搜索提供商联网检索并总结的网页结果。"
        "请优先基于这些结果回答；如果结果不足以支持结论，请明确说明不确定。"
        "引用网页信息时请带上对应 URL。\n"
        f"{wrapped}"
    )
    return prompt, results


def _should_use_provider_web_search(provider, mode: str, search_settings: Optional[dict] = None) -> bool:
    normalized_mode = _normalize_web_search_mode(mode)
    if normalized_mode == WEB_SEARCH_MODE_PROVIDER_HOSTED:
        supports_native = getattr(provider, "supports_native_web_search", lambda: False)
        return bool(supports_native())
    if not provider.supports_web_search():
        return False

    if normalized_mode in {
        WEB_SEARCH_MODE_APP_SEARCH,
        WEB_SEARCH_MODE_GROK_SUMMARY,
        WEB_SEARCH_MODE_TAVILY,
        WEB_SEARCH_MODE_LOCAL_FALLBACK,
    }:
        return False
    if normalized_mode == WEB_SEARCH_MODE_AUTO and search_settings:
        if (
            search_settings.get("enabled")
            and search_settings.get("tavily_api_key")
            and search_settings.get("provider") in {"auto", "tavily"}
        ):
            return False
    return True


async def _build_external_web_search_prompt(
    query: str,
    *,
    db: Optional[AsyncSession] = None,
    user_id: Optional[int] = None,
    mode: str = WEB_SEARCH_MODE_AUTO,
) -> tuple[str, list[dict]]:
    settings_data: Optional[dict] = None
    if db is not None and user_id is not None:
        try:
            settings_data = await get_search_settings_dict(db, user_id)
        except Exception:
            settings_data = None

    if settings_data:
        if mode == WEB_SEARCH_MODE_TAVILY:
            settings_data["enabled"] = True
            settings_data["provider"] = "tavily"
        elif mode in {WEB_SEARCH_MODE_APP_SEARCH, WEB_SEARCH_MODE_LOCAL_FALLBACK}:
            settings_data["enabled"] = True
            settings_data["provider"] = "local_fallback"
    settings = (
        SearchProviderSettings(
            **{
                key: value
                for key, value in (settings_data or {}).items()
                if key in SearchProviderSettings.__dataclass_fields__
            }
        )
        if settings_data
        else None
    )
    results = await search_web_with_cache(
        query,
        db=db,
        user_id=user_id,
        limit=5,
        settings=settings,
        mode=mode,
        search_func=search_web,
    )
    if not results:
        return "", []

    payload = _format_web_search_context(results)
    wrapped = wrap_untrusted_context(
        "联网搜索结果",
        payload,
        source="external_web_search",
        max_chars=6000,
    )
    prompt = (
        "\n\n用户开启了联网搜索，但当前模型供应商没有内置搜索工具。"
        "下面是启问代为检索到的网页搜索结果。请优先基于这些结果回答；"
        "如果结果不足或无法支持结论，请明确说明不确定。引用网页信息时请带上对应 URL。\n"
        f"{wrapped}"
    )
    event_results = [
        {
            "title": item.title,
            "url": item.url,
            "snippet": item.snippet,
            "source_provider": getattr(item, "source_provider", "local"),
            "score": getattr(item, "score", None),
            "published_date": getattr(item, "published_date", None),
            "canonical_url": getattr(item, "canonical_url", None),
            "source_domain": getattr(item, "source_domain", None),
            "credibility_score": getattr(item, "credibility_score", None),
            "rank_score": getattr(item, "rank_score", None),
            "merged_from_providers": getattr(item, "merged_from_providers", []),
        }
        for item in results
    ]
    return prompt, event_results

# ---- SSE streaming endpoint ----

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
    if body.conversation_id:
        conv_check = await db.execute(
            select(ChatConversation).where(
                ChatConversation.id == body.conversation_id,
                ChatConversation.user_id == user_id,
            )
        )
        if not conv_check.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="对话不存在")

    # A06: never trust a client-supplied StudySession id. A stopped, timed
    # out, or foreign session is treated exactly as no session (without 404).
    # Explicit user-attached material IDs take priority over the active chapter.
    from app.services.study_session_service import active_session, session_task_context
    requested_session = body.study_session_id
    live_session = await active_session(db, int(user_id)) if requested_session else None
    session_task = None
    if live_session is None or live_session.id != requested_session:
        body.study_session_id = None
        live_session = None
    else:
        session_task = await session_task_context(db, int(user_id), live_session)

    # 合并手动选择的资料 ID（兼容旧的 material_id 字段）
    manual_ids: List[int] = list(body.material_ids or [])
    if body.material_id and body.material_id not in manual_ids:
        manual_ids.append(body.material_id)
    if not manual_ids and session_task and session_task.get("material_id"):
        manual_ids.append(int(session_task["material_id"]))

    # One opt-in JEV route decides optional note RAG and main-model tools.
    # Explicit attachments, owner scope and actual tool execution stay app-owned.
    from app.ai.turn_runtime import plan_runtime_route
    from app.services.tool_registry import coach_tools_for_skill
    runtime_route = await plan_runtime_route(
        db, user_id=user_id, user_message=body.message,
        tool_names=list(coach_tools_for_skill(selected_skill)),
        has_explicit_materials=bool(manual_ids), has_image=bool(body.image_data),
        has_selected_skill=bool(selected_skill),
        resume=bool(body._resume_source_turn_id),
    )
    logger.info('runtime route source=%s tools=%s auto_rag=%s attempts=%s',
                runtime_route.source, runtime_route.use_tools,
                runtime_route.auto_retrieve, runtime_route.attempts)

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
    )

    note_context_hits = []
    try:
        if runtime_route.auto_retrieve:
            note_context_hits = await search_note_context(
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
        logger.warning("构建笔记上下文失败")
        note_context_hits = []

    # Fetch memory indicators for SSE
    memory_indicators = []
    try:
        memory_indicators = await get_relevant_memories(db, topic=body.message, limit=5, user_id=user_id)
    except Exception:
        memory_indicators = []
    from app.services.coach_chat_store import load_coach_history, prepare_context_window
    history_rows = await load_coach_history(db, user_id, body.conversation_id,
                                            exclude_turn_id=str(body.turn_id))
    messages = [entry.wire() for entry in history_rows]
    from app.services.coach_conversation_search import recent_conversations_block
    recent = ("" if context_builder.source_diagnostics.get("zero_hit") else
              await recent_conversations_block(db, user_id, body.conversation_id))
    if recent:
        system_prompt += '\n[最近其他学习对话]\n' + wrap_untrusted_context(
            '近期对话线索', recent, source='recent_conversations') + '\n[/最近其他学习对话]'
    try:
        from app.services.side_thread_service import build_side_thread_context_block
        side_context = await build_side_thread_context_block(db, int(user_id), body.conversation_id)
        if side_context:
            system_prompt += '\n' + side_context
    except Exception:
        logger.debug("跳过临时概念澄清上下文组装")
    if live_session and session_task:
        minutes = max(0, int((utc_now_db() - live_session.started_at).total_seconds() // 60))
        task_name = session_task.get("title") or ""
        chapter_name = session_task.get("chapter_title") or ""
        material_name = session_task.get("material_title") or ""
        if await user_locale(db, int(user_id)) == "en-US":
            system_prompt += (
                f'\nThe user is studying "{task_name}" (chapter "{chapter_name}", '
                f'material "{material_name}") and has spent {minutes} min on it. '
                'Prefer this chapter when relevant; answer other questions normally.'
            )
        else:
            system_prompt += (
                f'\n用户正在学习任务「{task_name}」（章节「{chapter_name}」，资料「{material_name}」），'
                f'已经学了 {minutes} 分钟。相关时优先结合这一章回答；用户问别的，也照常回答。'
            )
    system_prompt += ('\n需要个人学习数据时优先用只读工具查询，不得编造。'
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
                      '敏感或冲突信息仍需用户确认，绝不替用户编造记忆。')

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
        messages.append({"role": "user", "content": body.message})

    # 获取当前激活的 AI 提供商
    try:
        provider = await AIProviderFactory.create_provider(
            provider_name=body.provider_name,
            model=body.model,
            db=db,
            scenario="chat_main",
            user_id=user_id,
        )
    except Exception as e:
        raise _chat_provider_error(e, creating=True) from None

    # Compute *actual* tool declarations before history compaction; the stream
    # must use this exact capability snapshot, not re-decide the policy later.
    try:
        search_settings = await get_search_settings_dict(db, user_id)
    except Exception as exc:
        logger.warning("读取联网设置失败，改为普通对话: %s", safe_exception_summary(exc))
        search_settings = {"coach_web_search_enabled": False}
    search_allowed = bool(search_settings.get("coach_web_search_enabled", True))
    from app.ai.tool_compat import tool_available
    from app.services.tool_registry import COACH_READ_TOOLS, COACH_DRAFT_TOOLS, COACH_ROADMAP_TOOLS, coach_tools_for_skill
    from app.services.coach_chat_store import plan_context_budget, coach_tool_declarations
    # Only the built-in /roadmap workflow can create a pending route draft;
    # it cannot activate a version. User-defined Skills never gain extra tools.
    enabled_tools = coach_tools_for_skill(selected_skill)
    if body._resume_source_turn_id:
        # Safe resume is a NEW model turn from saved receipts. Forbid ALL
        # side-effect tools, including direct memory, practice, roadmap drafts
        # and write drafts; they are never re-executed automatically.
        enabled_tools = {name: spec for name, spec in enabled_tools.items()
                         if spec.kind == 'read'}
        system_prompt += '\n恢复模式：只允许读取工具；已完成的步骤不得重复写入，待确认草案交还用户手动处理。'
        if body._resume_context_prompt:
            system_prompt += '\n' + body._resume_context_prompt[:6200]
    if not search_allowed:
        enabled_tools.pop('web_search', None)
        enabled_tools.pop('fetch_url', None)
    supports_tools = (
        getattr(provider, 'codec', None) is not None
        and provider.supports_tool_calling()
        and tool_available(provider.api_protocol, getattr(provider, 'base_url', ''), provider.model)
    )
    declarations = coach_tool_declarations(provider, enabled_tools) if supports_tools else []
    system_prompt += '\n' + await _coach_current_time_line(db, user_id, request)
    system_prompt += '\n' + language_instruction(request_locale(request))
    from app.services.coach_persona_service import build_coach_persona_prompt
    persona_prompt = await build_coach_persona_prompt(db, user_id,
        locale=request_locale(request), chat_mode=body.chat_mode or 'normal')
    # Reserve the suffix before budgeting history and extras; finalize places it last.
    system_prompt += persona_prompt
    system_prompt += selected_skill_system_appendix(selected_skill)
    budget_plan = plan_context_budget(provider, system_prompt, messages[-1], tool_declarations=declarations)
    context_builder.token_budget = budget_plan.extras_cap
    context_bundle = context_builder.build()
    extras_tokens = estimate_tokens(context_bundle.render())
    compaction_status: dict = {}
    messages, system_prompt, compacted_messages = await prepare_context_window(
        db, user_id, body.conversation_id, history_rows,
        messages[-1], system_prompt, provider, plan=budget_plan,
        extras_tokens=extras_tokens, compact_status=compaction_status)
    if compacted_messages:
        # The streaming request rolls back its read session before yielding;
        # commit only the successfully generated digest coverage checkpoint.
        await db.commit()
    system_prompt, messages, context_bundle = _finalize_chat_context(
        system_prompt, messages, provider, context_bundle, tool_tokens=budget_plan.tool_tokens,
        persona_prompt=persona_prompt)
    selected_sources = {item.source for item in context_bundle.items}
    note_context_hits = [hit for hit in note_context_hits if f"note:{hit.id}" in selected_sources]
    memory_indicators = [item for item in memory_indicators if f"memory:{item['id']}" in selected_sources]

    # 用于收集完整回复以便保存
    collected_reply = []

    try:
        await db.rollback()
    except Exception as exc:
        logger.warning(
            "释放流式对话请求数据库会话失败: %s",
            safe_exception_summary(exc),
        )

    request_hash = chat_request_hash(body)
    runtime_records: list[dict] = []
    progress = await save_chat_progress(body=body, user_id=user_id, request_hash=request_hash,
                                        context_diagnostics=context_bundle.diagnostics)

    async def durable_chunks(source):
        # Each chunk is committed before it is yielded. The first chunk is
        # immediate; later ones are grouped per flush interval to bound write
        # load, and a deadline releases held text when the provider pauses.
        iterator = source.__aiter__()
        pending: list[str] = []
        pending_chars = 0
        last_flush = 0.0
        next_chunk: Optional[asyncio.Future] = None
        try:
            while True:
                if next_chunk is None:
                    next_chunk = asyncio.ensure_future(iterator.__anext__())
                timeout = None
                if pending:
                    timeout = max(0.0, _PROGRESS_FLUSH_INTERVAL_SECONDS - (time.monotonic() - last_flush))
                done, _ = await asyncio.wait({next_chunk}, timeout=timeout)
                if done:
                    arrived, next_chunk = next_chunk, None
                    try:
                        chunk = arrived.result()
                    except StopAsyncIteration:
                        break
                    if not chunk:
                        continue
                    if isinstance(chunk, dict):
                        if pending:
                            await save_chat_progress(
                                body=body, user_id=user_id, content="".join(collected_reply),
                                request_hash=request_hash,
                            )
                            yield "".join(pending)
                            pending.clear()
                            pending_chars = 0
                        yield chunk
                        continue
                    collected_reply.append(chunk)
                    pending.append(chunk)
                    pending_chars += len(chunk)
                    if (
                        time.monotonic() - last_flush < _PROGRESS_FLUSH_INTERVAL_SECONDS
                        and pending_chars < _PROGRESS_FLUSH_MAX_CHARS
                    ):
                        continue
                await save_chat_progress(body=body, user_id=user_id, content="".join(collected_reply),
                                         request_hash=request_hash)
                yield "".join(pending)
                pending.clear()
                pending_chars = 0
                last_flush = time.monotonic()
            if pending:
                await save_chat_progress(body=body, user_id=user_id, content="".join(collected_reply),
                                         request_hash=request_hash)
                yield "".join(pending)
        finally:
            if next_chunk is not None and not next_chunk.done():
                next_chunk.cancel()

    async def event_stream():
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
            if progress["content"]:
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
        merged_detected = []
        seen_ids = set()
        for item in detected + auto_selected:
            if item["id"] in seen_ids:
                continue
            seen_ids.add(item["id"])
            merged_detected.append(item)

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

        if note_context_hits:
            note_data = json.dumps(
                {
                    "type": "note_context_indicators",
                    "notes": to_note_context_indicators(note_context_hits),
                },
                ensure_ascii=False,
            )
            yield f"data: {note_data}\n\n"

        try:
            # E: the user-level switch is authoritative. Never eagerly search based
            # on message keywords; the model chooses whether to invoke web_search.
            from app.ai.turn_runtime import run_turn
            from app.services.coach_tools import execute_coach_read_tool
            # Do not share a live AsyncSession with concurrently running reads.
            # A separate per-call executor enforces the authenticated owner.
            # Same Runtime decision controls optional RAG and tool access;
            # no second JEV call and all tool validation still uses run_turn.
            use_tools_for_turn = supports_tools and runtime_route.use_tools
            if use_tools_for_turn:
                from app.models.coach import CoachPreference
                tool_round_limit = await db.scalar(select(CoachPreference.max_tool_rounds).where(
                    CoachPreference.user_id == user_id)) or 30
                from app.services.coach_drafts import create_action_draft

                async def dispatch_coach_tool(name, args, *, call_id=None):
                    if name == 'record_practice_result':
                        from app.services.coach_answer_feedback import execute_coach_practice_tool
                        return await execute_coach_practice_tool(
                            user_id, body.conversation_id, str(body.turn_id), args)
                    if name == 'remember':
                        from app.services.coach_remember import remember_direct_statement
                        return await remember_direct_statement(
                            user_id, body.conversation_id, str(body.turn_id), args)
                    if name in COACH_ROADMAP_TOOLS:
                        if not selected_skill or selected_skill.get('id') != 'roadmap':
                            raise ValueError('roadmap_skill_required')
                        from app.services.roadmap_skill_tools import execute_roadmap_skill_tool
                        return await execute_roadmap_skill_tool(user_id, name, args)
                    if name in COACH_DRAFT_TOOLS:
                        if not call_id:
                            raise ValueError('tool_call_id_missing')
                        return await create_action_draft(
                            user_id, body.conversation_id, str(body.turn_id),
                            call_id, name, args)
                    return await execute_coach_read_tool(
                        user_id, name, args, conversation_id=body.conversation_id,
                        search_settings={**search_settings,
                                         'coach_web_search_enabled': search_allowed})

                async def durable_tool_receipt(record: dict):
                    from app.services.coach_chat_store import persist_tool_receipts
                    await persist_tool_receipts(user_id, body.conversation_id,
                                                str(body.turn_id), [record])

                stream = run_turn(
                    provider=provider, messages=messages, system_prompt=system_prompt,
                    user_id=user_id, enabled_tools=enabled_tools,
                    max_rounds=tool_round_limit,
                    execute=dispatch_coach_tool,
                    records=runtime_records, on_tool_receipt=durable_tool_receipt,
                )
            else:
                auto_stream = getattr(provider, "chat_stream_auto_web_search", None)
                if search_allowed and not supports_tools and callable(auto_stream):
                    configure_search = getattr(provider, "configure_web_search", None)
                    if callable(configure_search):
                        configure_search(search_settings, hosted=(
                            _normalize_web_search_mode(search_settings.get("default_mode"))
                            == WEB_SEARCH_MODE_PROVIDER_HOSTED))
                    stream_method = auto_stream
                else:
                    stream_method = provider.chat_stream
                stream = _stream_chat_with_context_retry(
                    stream_method, provider, messages, system_prompt, 0.7)
            await db.rollback()
            async for chunk in durable_chunks(stream):
                if isinstance(chunk, dict):
                    if chunk.get('type') == 'heartbeat':
                        yield ': ping\n\n'
                        continue
                    # Typed process events are never appended to assistant text.
                    if chunk.get('type') == 'loop_stopped':
                        runtime_stop_reason = chunk.get('reason')
                    yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                else:
                    data = json.dumps({"content": chunk}, ensure_ascii=False)
                    yield f"data: {data}\n\n"

            # F3: persist a visible completion notice, including reasoning-only truncation.
            if getattr(provider, "last_response_truncated", False):
                notice = "\n\n⚠️ 回答被截断，可以说「继续」。"
                collected_reply.append(notice)
                await save_chat_progress(
                    body=body, user_id=user_id, content="".join(collected_reply), request_hash=request_hash,
                )
                yield f"data: {json.dumps({'type': 'response_truncated_notice', 'message': notice.strip(), 'content': notice}, ensure_ascii=False)}\n\n"

            # Detect progress feedback before persistence and final success.
            full_reply = "".join(collected_reply)
            if not full_reply.strip():
                raise ValueError("供应商没有返回回复内容，请重试")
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
                await _persist_streamed_chat_turn(
                    body=body,
                    full_reply=full_reply,
                    user_id=user_id,
                )
                from app.services.coach_chat_store import persist_tool_receipts
                await persist_tool_receipts(user_id, body.conversation_id,
                                            str(body.turn_id), runtime_records,
                                            stop_reason=runtime_stop_reason)
            except Exception:
                error_data = json.dumps(
                    {"error": "AI 回复已生成，但消息保存失败。请重试，本次回复未确认持久化。"},
                    ensure_ascii=False,
                )
                yield f"data: {error_data}\n\n"
                return

            finished = True
            # 保存成功后再发送结束标记，避免前端误判为可恢复成功。
            yield "data: [DONE]\n\n"
        except Exception as e:
            failure = classify_ai_failure(e)
            logger.warning(
                "流式 AI 回复失败 conversation_id=%s user_id=%s code=%s status=%s",
                body.conversation_id, user_id, failure.code, failure.upstream_status,
            )
            error_data = json.dumps(
                {"error": f"AI 回复失败：{failure.message}", **failure.metadata()}, ensure_ascii=False,
            )
            yield f"data: {error_data}\n\n"
            return
        finally:
            if not finished:
                # Cancellation cannot erase already emitted content. A hard process
                # exit leaves status=streaming, which history also shows as unfinished.
                with anyio.move_on_after(5, shield=True):
                    try:
                        await save_chat_progress(body=body, user_id=user_id,
                            content="".join(collected_reply), status="interrupted",
                            request_hash=request_hash)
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

    return StreamingResponse(
        execution_event_stream(
            event_stream(), str(body.turn_id), on_metadata_event=record_execution_metadata,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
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
    user_id = int(current_user.id)
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="消息不能为空")
    # Validate owner-scoped Skill before writing chat messages.
    selected_skill = await resolve_chat_skill_for_user(db, user_id, body.skill_id, body.message)

    # Verify conversation ownership if conversation_id is provided
    if body.conversation_id:
        conv_check = await db.execute(
            select(ChatConversation).where(
                ChatConversation.id == body.conversation_id,
                ChatConversation.user_id == user_id,
            )
        )
        if not conv_check.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="对话不存在")

    # 合并手动选择的资料 ID
    manual_ids: List[int] = list(body.material_ids or [])
    if body.material_id and body.material_id not in manual_ids:
        manual_ids.append(body.material_id)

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
        selected_skill=selected_skill,
    )

    note_context_hits = []
    try:
        note_context_hits = await search_note_context(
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
    history_rows = await load_coach_history(db, user_id, body.conversation_id,
                                            exclude_turn_id=str(body.turn_id))
    messages = [entry.wire() for entry in history_rows]
    from app.services.coach_conversation_search import recent_conversations_block
    recent = ("" if context_builder.source_diagnostics.get("zero_hit") else
              await recent_conversations_block(db, user_id, body.conversation_id))
    if recent:
        system_prompt += '\n[最近其他学习对话]\n' + wrap_untrusted_context(
            '近期对话线索', recent, source='recent_conversations')
    messages.append({"role": "user", "content": body.message})

    try:
        provider = await AIProviderFactory.create_provider(
            provider_name=body.provider_name,
            model=body.model,
            db=db,
            scenario="chat_main",
            user_id=user_id,
        )
    except Exception as e:
        raise _chat_provider_error(e, creating=True) from None

    from app.services.coach_chat_store import plan_context_budget
    system_prompt += '\n' + await _coach_current_time_line(db, user_id, request)
    system_prompt += '\n' + language_instruction(request_locale(request))
    from app.services.coach_persona_service import build_coach_persona_prompt
    persona_prompt = await build_coach_persona_prompt(db, user_id,
        locale=request_locale(request), chat_mode=body.chat_mode or 'normal')
    system_prompt += persona_prompt
    system_prompt += selected_skill_system_appendix(selected_skill)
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
        if getattr(provider, "last_response_truncated", False):
            reply += "\n\n⚠️ 回答被截断，可以说「继续」。"
        merged_detected = []
        seen_ids = set()
        for item in detected + auto_selected:
            if item["id"] in seen_ids:
                continue
            seen_ids.add(item["id"])
            merged_detected.append(item)

        return ChatResponse(
            reply=reply,
            detected_materials=merged_detected if merged_detected else None,
        )
    except Exception as e:
        raise _chat_provider_error(e) from None
