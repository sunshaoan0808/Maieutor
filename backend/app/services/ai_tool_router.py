"""Opt-in, owner-scoped JEV intent routing for the chat Runtime.

The route is advisory: the app still controls authorized retrieval sources,
model-provided tool schemas, execution, user confirmation, and output. The
router never performs tools or writes user data. On any uncertainty or failed
attempt it preserves the existing primary-model and RAG pathways.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.factory import AIProviderFactory
from app.models.ai_model_preference import AIToolRouterSetting

log = logging.getLogger(__name__)
ROUTER_ATTEMPTS = 3  # initial request + at most two retries
ROUTER_TIMEOUT = 2.5
MIN_DIRECT_CONFIDENCE = 0.9
MIN_SKIP_RETRIEVAL_CONFIDENCE = 0.95

# These queries explicitly ask for evidence from user sources. A cheap
# classifier without full chat history may not overrule that user instruction.
_EXPLICIT_EVIDENCE = re.compile(
    r'我的|我之前|上次|刚才|继续|按.*(?:资料|文件|文档|笔记|原文)|'
    r'根据.*(?:资料|文件|文档|笔记|原文)|资料库|检索|引用|出处|'
    r'错题|掌握度|学习进度|学习记录|学习计划|课程资料|上传|附件|'
    r'这个|那个|上文|上面|前面|上述|上一轮|刚刚|提到的|它们|'
    r'\b(?:my|mine|previous|earlier|remember|recall|notes?|files?|'
    r'documents?|sources?|citations?|based on|according to|retrieve|search my)\b',
    re.IGNORECASE,
)
_EXPLICIT_TOOLS = re.compile(
    r'帮我(?:查|找|搜|记|写入|保存|创建|添加|删除|修改|更新|设置|安排)|'
    r'查询|检索|搜索|打开|联网|查一下|帮我保存|帮我记录|创建|写入|发起|'
    r'更新.*(?:目标|任务|计划|记忆)|查.*(?:掌握度|进度|记录|资料|笔记)|'
    r'制定|规划|学习计划|复习计划|路线图|安排学习|打卡|日程|'
    r'\b(?:search|look up|find my|save|create|update|delete|add a|fetch|'
    r'record|remember this|check my|browse)\b',
    re.IGNORECASE,
)

_FOLLOWUP = re.compile(r'这个|那个|上文|上面|前面|上述|上一轮|刚刚|提到的|它们|继续|上次|刚才|\b(?:that|previous|earlier|as above|continue|follow up)\b', re.IGNORECASE)


@dataclass(frozen=True)
class RuntimeRouteDecision:
    """Safe defaults keep all existing retrieval/tool capabilities available."""
    use_tools: bool = True
    auto_retrieve: bool = True
    source: str = 'default'
    attempts: int = 0


def _confidence(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value <= 1:
        raise ValueError('invalid_jev_confidence')
    return float(value)


def parse_runtime_route_response(raw: str) -> RuntimeRouteDecision:
    """Parse two independent decisions; old tool-only output is safe to read.

    The only dangerous choices are 'direct' and 'skip', so they require a
    high-confidence assertion. Invalid formats trigger retries and fallback.
    """
    value = json.loads(raw.strip())
    if not isinstance(value, dict):
        raise ValueError('invalid_jev_response')
    if 'tool_route' in value:
        tool_route = value.get('tool_route')
        rag_route = value.get('retrieval_route')
        tool_confidence = value.get('tool_confidence')
        rag_confidence = value.get('retrieval_confidence')
        if rag_route not in ('retrieve', 'skip'):
            raise ValueError('invalid_jev_retrieval_route')
    else:
        # Backward-compatible tool-only replies cannot disable any RAG stage.
        tool_route = value.get('route')
        rag_route = 'retrieve'
        tool_confidence = value.get('confidence', 1) if tool_route == 'tools' else value.get('confidence')
        rag_confidence = 1
    if tool_route not in ('tools', 'direct'):
        raise ValueError('invalid_jev_tool_route')
    tool_score = _confidence(tool_confidence)
    rag_score = _confidence(rag_confidence)
    if tool_route == 'direct' and tool_score < MIN_DIRECT_CONFIDENCE:
        raise ValueError('uncertain_jev_tool_route')
    if rag_route == 'skip' and rag_score < MIN_SKIP_RETRIEVAL_CONFIDENCE:
        raise ValueError('uncertain_jev_retrieval_route')
    return RuntimeRouteDecision(use_tools=tool_route == 'tools',
                                auto_retrieve=rag_route == 'retrieve', source='jev')


def parse_router_response(raw: str) -> bool:
    """Legacy tool-only contract for callers which only need tool intent."""
    return parse_runtime_route_response(raw).use_tools


def _apply_safety_guard(
    decision: RuntimeRouteDecision,
    message: str,
    *,
    has_explicit_materials: bool,
    has_image: bool,
    has_selected_skill: bool,
) -> RuntimeRouteDecision:
    # Explicit attachments are never bypassed by an advisory classifier.
    # Tool-specific Skills, multimodal questions and direct user action
    # requests must retain the full primary-model tool decision.
    use_tools = (decision.use_tools or has_image or has_selected_skill or
                 bool(_EXPLICIT_TOOLS.search(message)) or bool(_FOLLOWUP.search(message)))
    auto_retrieve = (decision.auto_retrieve or has_explicit_materials or has_image or
                     has_selected_skill or bool(_EXPLICIT_EVIDENCE.search(message)))
    return RuntimeRouteDecision(use_tools=use_tools, auto_retrieve=auto_retrieve,
                                source=decision.source, attempts=decision.attempts)


async def route_runtime_capabilities(
    db: AsyncSession,
    *,
    user_id: int,
    user_message: str,
    tool_names: list[str],
    has_explicit_materials: bool = False,
    has_image: bool = False,
    has_selected_skill: bool = False,
    resume: bool = False,
) -> RuntimeRouteDecision:
    """One JEV call decides optional auto-RAG and main-model tool access.

    Fallback: preserve original implicit retrieval and the main model's tool
    loop; no tool or user data writes happen during classification.
    """
    safe = RuntimeRouteDecision()
    message = user_message.strip()
    # Short follow-ups need unavailable history. Resume has its own fixed
    # read-only tool policy; no external router may override either.
    if user_id <= 0 or not message or len(message) < 12 or resume:
        return safe
    config = await db.scalar(select(AIToolRouterSetting).where(
        AIToolRouterSetting.user_id == user_id,
    ))
    if not config or not config.enabled or not config.provider_name or not config.model:
        return safe
    try:
        router = await AIProviderFactory.create_provider(
            provider_name=config.provider_name, model=config.model,
            db=db, user_id=user_id,
        )
    except Exception as exc:
        log.warning('JEV routing unavailable, preserving default runtime (%s)', type(exc).__name__)
        return RuntimeRouteDecision(source='fallback')

    router.max_output_tokens = min(int(getattr(router, 'max_output_tokens', 256) or 256), 256)
    prompt = (
        '你是学习系统的只读意图路由器，不得调用工具、读取数据库或执行任务。'
        '严格只输出 JSON 对象：'
        '{"tool_route":"tools|direct","retrieval_route":"retrieve|skip",'
        '"tool_confidence":0.0,"retrieval_confidence":0.0}。'
        '两个判断互相独立，都可以为需要。'
        'tool_route=tools：需要查找个人数据、联网、工具、操作或新建待确认任务；'
        'direct：不依赖任何工具的纯知识问答。'
        'retrieval_route=retrieve：需要从学习材料、文档、笔记等证据来源获取信息；'
        'skip：纯常识性说明，不需要自动检索任何资料。'
        '遇到不确定、需要个人学习记录、包含引用/回顾/提问上下文时，默认 tools 和 retrieve。'
        '不能猜测任何检索结果或承诺已经执行动作。'
        '可用工具名称：' + ', '.join(tool_names[:45])
    )
    messages = [{'role': 'user', 'content': message[:1800]}]
    for attempt in range(1, ROUTER_ATTEMPTS + 1):
        try:
            response = await asyncio.wait_for(
                router.chat(messages=messages, system_prompt=prompt, temperature=0.0),
                ROUTER_TIMEOUT,
            )
            decision = parse_runtime_route_response(str(response))
            guarded = _apply_safety_guard(decision, message,
                                         has_explicit_materials=has_explicit_materials,
                                         has_image=has_image,
                                         has_selected_skill=has_selected_skill)
            return RuntimeRouteDecision(use_tools=guarded.use_tools,
                                        auto_retrieve=guarded.auto_retrieve,
                                        source='jev', attempts=attempt)
        except Exception as exc:
            if attempt == ROUTER_ATTEMPTS:
                log.warning('JEV route failed after 2 retries; full runtime fallback (%s)', type(exc).__name__)
    return RuntimeRouteDecision(source='fallback', attempts=ROUTER_ATTEMPTS)


async def should_use_primary_tool_loop(
    db: AsyncSession, *, user_id: int, user_message: str, tool_names: list[str],
) -> bool:
    """Compatible facade for older tool-only JEV integration/tests."""
    decision = await route_runtime_capabilities(
        db, user_id=user_id, user_message=user_message, tool_names=tool_names,
    )
    return decision.use_tools
