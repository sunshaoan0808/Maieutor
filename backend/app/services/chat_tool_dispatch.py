"""Tool capability resolution, coach tool dispatch, and durable receipt hooks."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Awaitable, Callable, Optional


@dataclass(frozen=True)
class TurnToolCapabilities:
    """Resolved per-turn tool capabilities and prompt adjustments."""

    search_allowed: bool
    enabled_tools: dict[str, Any]
    supports_tools: bool
    declarations: list[dict[str, Any]]
    system_prompt: str


def lesson_tools(tools: dict[str, Any], policy: dict | None) -> dict[str, Any]:
    """Intersect provider/skill permissions with the resolved lesson, never grant tools."""
    from app.services.tool_registry import SESSION_STATE_TOOLS

    enabled = dict(tools)
    if policy is None:
        return enabled
    move = policy['teaching_move']
    if move in ('independent_check', 'independent_evidence_check', 'pause'):
        return {}
    if policy.get('self_directed'):
        return {name: spec for name, spec in enabled.items() if name in (
            'search_materials', 'read_material', 'read_distilled_knowledge',
            'list_material_images', 'inspect_material_image', 'read_conversation')}
    if policy.get('explanation_only'):
        # No grades, plan drafts or preference writes for a one-off explanation.
        # Preserve primary sources and read-only presentation tools (e.g. mindmap)
        # so the model can still choose to visualize a knowledge structure when helpful.
        enabled = {name: spec for name, spec in enabled.items() if name in (
            'search_materials', 'read_material', 'read_distilled_knowledge',
            'list_material_images', 'inspect_material_image',
            'search_notes', 'search_conversations', 'read_conversation', 'get_tool_result',
            'web_search', 'fetch_url', 'get_anchor_case', 'present_mindmap', *SESSION_STATE_TOOLS)}
        if policy.get('explanation_scope') in ('connect', 'repair', 'deep'):
            enabled.update({name: tools[name] for name in ('trace_concept_graph', 'concept_neighborhood') if name in tools})
    if not policy['allow_questions'] or policy.get('block_questions'):
        enabled.pop('present_question_set', None)
        enabled.pop('plan_targeted_practice', None)
    if move == 'answer_directly' or policy.get('review_reserved'):
        enabled.pop('present_mindmap', None)
    if move == 'answer_directly' or policy.get('demonstration'):
        enabled.pop('record_practice_result', None)
    return enabled


def learner_turn_used(reply: str) -> bool:
    """Check prose and complete option lists, excluding clearly quoted exercises."""
    from app.services.classroom_lesson import reply_requests_answer
    from app.services.question_action import text_card_candidate

    prose = re.sub(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"\n]*"', '引文', reply)
    return reply_requests_answer(prose) or bool(text_card_candidate(prose))


def resolve_turn_tool_capabilities(
    *,
    provider: Any,
    selected_skill: Optional[dict],
    search_settings: Optional[dict],
    request_web_search_enabled: Optional[bool],
    resume_source_turn_id: Optional[str],
    resume_context_prompt: Optional[str],
    system_prompt: str,
    lesson_policy: dict | None = None,
    message: str | None = None,
) -> TurnToolCapabilities:
    """Resolve effective search policy, enabled tools, and provider declarations.

    Tri-state ``request_web_search_enabled`` semantics:
    - ``None``: inherit the user's ``coach_web_search_enabled`` setting (default ``True``).
    - ``False``: explicitly disable web search / URL fetching for this turn.
    - ``True``: allow web search iff the user's ``coach_web_search_enabled`` is ``True``.
    """
    from app.ai.tool_compat import provider_tools_available
    from app.services.coach_chat_store import coach_tool_declarations
    from app.services.tool_registry import SESSION_STATE_TOOLS, coach_tools_for_skill

    global_search_allowed = bool((search_settings or {}).get("coach_web_search_enabled", True))
    search_allowed = global_search_allowed and (request_web_search_enabled is not False)

    # Default main-coach chat (selected_skill is None) and the built-in /roadmap
    # workflow can prepare a pending route draft; never activate a version.
    # User-defined Skills never gain extra write/draft tools.
    enabled_tools = lesson_tools(coach_tools_for_skill(selected_skill, message=message), lesson_policy)
    if lesson_policy and (lesson_policy['teaching_move'] in ('independent_check', 'independent_evidence_check', 'pause')
                          or lesson_policy.get('self_directed')):
        search_allowed = False
    updated_prompt = system_prompt

    if resume_source_turn_id:
        # Safe resume is a NEW model turn from saved receipts. Forbid ALL
        # side-effect tools, including direct memory, practice, roadmap drafts
        # and write drafts; they are never re-executed automatically.
        enabled_tools = {
            name: spec
            for name, spec in enabled_tools.items()
            if spec.kind == "read" and name not in SESSION_STATE_TOOLS
        }
        updated_prompt += (
            "\n恢复模式：只允许读取工具；已完成的步骤不得重复写入，待确认草案交还用户手动处理。"
        )
        if resume_context_prompt:
            updated_prompt += "\n" + resume_context_prompt[:6200]

    if not search_allowed:
        enabled_tools.pop("web_search", None)
        enabled_tools.pop("fetch_url", None)

    if "inspect_material_image" in enabled_tools:
        from app.services.material_image_prompt import MATERIAL_IMAGE_REFERENCE_RULE

        updated_prompt += (
            "\n资料原图有助理解时，先用 inspect_material_image 看清细节，必要时用 crop=[x,y,w,h] 放大；"
            "可用 list_material_images 找原图，绝不编造看不清的细节或图片链接。"
            "整图清晰时直接输出 ![清晰图注](/api/materials/...) 并详细解释。"
            "信息密集时可用 ```figure-explain JSON 代码块拆解，仅含 src、可选 title/caption/material_id、"
            'default_view（"overview" 或 "split"）和 regions：[{"label":"模块","bbox":[x,y,w,h],'
            '"explanation":"解释"}]；bbox 为 0~1 归一化坐标，src 必须是本轮真实存在的 /api/... 链接。'
        )
        updated_prompt += MATERIAL_IMAGE_REFERENCE_RULE

    if enabled_tools:
        updated_prompt += (
            "\n【客观学习事实只读红线】真实发生过的历史番茄钟时长与状态、历史测验与练习得分、"
            "FSRS 复习排程日志、每日学习统计、已完成任务及历史对话原文均为永久只读客观事实，绝不可篡改或伪造。"
            "若用户要求修改或补造（如把 40 分钟专注改成 60 分钟），须礼貌拒绝并引导基于真实记录做复盘。"
        )

    supports_tools = (
        getattr(provider, "codec", None) is not None
        and provider.supports_tool_calling()
        and provider_tools_available(provider)
    )
    declarations = coach_tool_declarations(provider, enabled_tools) if supports_tools else []
    return TurnToolCapabilities(
        search_allowed=search_allowed,
        enabled_tools=enabled_tools,
        supports_tools=supports_tools,
        declarations=declarations,
        system_prompt=updated_prompt,
    )


def build_coach_tool_dispatcher(
    *,
    user_id: int,
    conversation_id: Optional[int],
    turn_id: Any,
    selected_skill: Optional[dict],
    search_settings: Optional[dict],
    search_allowed: bool,
    material_ids: list[int] | None = None,
    primary_supports_images: bool = True,
    primary_provider_name: Optional[str] = None,
    primary_model: Optional[str] = None,
    enabled_tools: dict[str, Any] | None = None,
    loadable_skill_ids: frozenset[str] | None = None,
    question_limit: int | None = None,
    collected_reply: list[str] | None = None,
    session_state_revision: int = 0,
) -> Callable[..., Awaitable[Any]]:
    """Create the owner-scoped tool dispatcher passed into ``run_turn``."""
    from app.services.coach_drafts import create_action_draft
    from app.services.coach_tools import execute_coach_read_tool
    from app.services.tool_registry import COACH_DRAFT_TOOLS, COACH_ROADMAP_TOOLS, SESSION_STATE_TOOLS

    turn_id_str = str(turn_id)
    allowed = frozenset(enabled_tools) if enabled_tools is not None else None
    effective_search_settings = {
        **(search_settings or {}),
        "coach_web_search_enabled": search_allowed,
    }

    async def dispatch_coach_tool(name: str, args: dict, *, call_id: Optional[str] = None):
        nonlocal session_state_revision
        if allowed is not None and name not in allowed:
            raise ValueError('unsupported_tool')
        if name.startswith("mcp__"):
            from app.database import async_session_maker
            from app.services.mcp_client_service import execute_external_mcp_tool

            async with async_session_maker() as db:
                return await execute_external_mcp_tool(db, int(user_id), name, args)
        if name == "load_skill":
            from app.services.chat_skill_registry import BUILTIN_CHAT_SKILLS

            skill_id = str(args.get("skill_id") or "").strip().lower()
            allowed_skills = loadable_skill_ids or frozenset()
            if skill_id not in allowed_skills or skill_id not in BUILTIN_CHAT_SKILLS:
                return {
                    "status": "unavailable",
                    "error": "skill_unavailable",
                    "available_skills": sorted(allowed_skills),
                    "message": f"当前回合不可加载 Skill：{skill_id}",
                }
            skill = BUILTIN_CHAT_SKILLS[skill_id]
            return {
                "status": "loaded",
                "skill_id": skill["id"],
                "name": skill["name"],
                "instructions": skill["instructions"],
                "hint": "请直接在本轮按该 Skill 规范输出内容，不要向用户暴露工具调用过程。",
            }
        if name in SESSION_STATE_TOOLS:
            if selected_skill is not None or not conversation_id or allowed is None:
                raise ValueError('unsupported_tool')
            from app.services.coach_session_state import execute_session_tool

            result = await execute_session_tool(
                user_id, conversation_id, turn_id_str, name, args, call_id=call_id,
                frozen_revision=session_state_revision, material_ids=material_ids,
            )
            # Only a real reread can move the turn's version fence. A conflict
            # receipt and a model-supplied base_revision cannot grant access.
            if name == 'read_session_state' and 'revision' in result:
                session_state_revision = result['revision']
            return result
        if name == "record_practice_result":
            from app.services.coach_answer_feedback import execute_coach_practice_tool

            return await execute_coach_practice_tool(
                user_id, conversation_id, turn_id_str, args
            )
        if name == "remember":
            from app.services.coach_remember import remember_direct_statement

            return await remember_direct_statement(
                user_id, conversation_id, turn_id_str, args
            )
        if name == "present_question_set":
            from app.services.chat_question_sets import create_coach_question_set
            if question_limit is not None and (question_limit <= 0 or len(args.get('questions', ())) > question_limit
                    or (collected_reply and learner_turn_used(''.join(collected_reply)))):
                return {'status': 'disabled', 'error': 'question_budget_exceeded'}
            return await create_coach_question_set(
                user_id, conversation_id, turn_id_str, args
            )
        if name == "present_mindmap":
            from app.services.chat_mindmaps import create_coach_mindmap

            return await create_coach_mindmap(
                user_id, conversation_id, turn_id_str, args
            )
        if name in ("search_persona_quotes", "save_persona_quote"):
            from app.services.coach_persona_quote_service import execute_persona_quote_tool

            return await execute_persona_quote_tool(user_id, name, args)
        if name in ("get_distillation_policy", "update_distillation_policy"):
            from app.services.distillation_policy_service import execute_distillation_policy_tool

            return await execute_distillation_policy_tool(user_id, name, args)
        if name == "read_distilled_knowledge":
            from app.services.material_distillation_service import execute_read_distilled_knowledge_tool

            return await execute_read_distilled_knowledge_tool(user_id, args)
        if name == "plan_targeted_practice":
            from app.database import async_session_maker
            from app.services.targeted_practice_service import plan_targeted_practice

            if question_limit is not None and question_limit <= 0:
                return {"status": "disabled", "error": "question_budget_exceeded", "items": []}
            requested_n = int(args.get("count") or 3)
            if question_limit is not None:
                requested_n = min(requested_n, max(1, int(question_limit)))
            async with async_session_maker() as db:
                plan = await plan_targeted_practice(
                    db,
                    int(user_id),
                    material_id=args.get("material_id"),
                    chapter_id=args.get("chapter_id"),
                    target_goal=str(args.get("target_goal") or ""),
                    count=requested_n,
                    mode="practice",
                    originals_only=bool(args.get("originals_only", False)),
                )
                await db.commit()
            return plan
        if name in ("get_anchor_case", "update_anchor_case"):
            from app.services.anchor_case_service import execute_anchor_case_tool

            return await execute_anchor_case_tool(
                user_id, name, args, conversation_id=conversation_id
            )
        if name == "start_pomodoro":
            from app.services.coach_extended_tools import execute_start_pomodoro_tool

            return await execute_start_pomodoro_tool(user_id, args)
        if name in COACH_ROADMAP_TOOLS:
            is_builtin_roadmap_skill = (
                selected_skill is not None
                and selected_skill.get("id") == "roadmap"
                and selected_skill.get("source") != "custom"
            )
            if selected_skill is not None and not is_builtin_roadmap_skill:
                raise ValueError("roadmap_skill_required")
            from app.services.roadmap_skill_tools import execute_roadmap_skill_tool

            return await execute_roadmap_skill_tool(user_id, name, args)
        if name in COACH_DRAFT_TOOLS:
            if not call_id:
                raise ValueError("tool_call_id_missing")
            return await create_action_draft(
                user_id,
                conversation_id,
                turn_id_str,
                call_id,
                name,
                args,
            )
        return await execute_coach_read_tool(
            user_id,
            name,
            args,
            conversation_id=conversation_id,
            **({'material_ids': material_ids} if name in ('search_materials', 'search_notes') and material_ids is not None else {}),
            search_settings=effective_search_settings,
            primary_supports_images=primary_supports_images,
            primary_provider_name=primary_provider_name,
            primary_model=primary_model,
        )

    return dispatch_coach_tool


def build_durable_tool_receipt(
    *,
    user_id: int,
    conversation_id: Optional[int],
    turn_id: Any,
    collected_reply: Optional[list[str]] = None,
    turn_timeline: Optional[Any] = None,
    request_hash: Optional[str] = None,
    body: Any = None,
    save_progress_fn: Optional[Callable[..., Awaitable[Any]]] = None,
) -> Callable[[dict], Awaitable[None]]:
    """Create the durable receipt callback invoked after each tool execution."""
    turn_id_str = str(turn_id)

    async def durable_tool_receipt(record: dict) -> None:
        from app.services.coach_chat_store import persist_tool_receipts

        await persist_tool_receipts(user_id, conversation_id, turn_id_str, [record])

    return durable_tool_receipt
