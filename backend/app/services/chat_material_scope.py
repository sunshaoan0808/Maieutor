"""聊天提示词与资料范围的叶子工具（自 app.routers.chat 拆出，切片 2：纯搬移，行为零变更）。

包含 BASE_SYSTEM_PROMPT / 预算常量、`_looks_like_read_materials_intent`、
`_get_material_briefs`、`_lesson_source_hint`、`_get_recent_material_ids`。
这些函数被 `chat.py` 里的 `_resolve_materials_and_build_prompt` 等调用，
因此仍由 `app.routers.chat` 重新导出，测试的 patch 面保持不变。
"""

from __future__ import annotations

import json
from typing import List, Optional

from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.chat import ChatProjectMaterial, ChatToolCall
from ..models.material import Material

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
