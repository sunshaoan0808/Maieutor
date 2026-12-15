"""Today's controls change the kernel input; they never substitute a second decision."""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any
from urllib.parse import quote

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.learning_decision_kernel import project_today_primary_action
from app.services.learning_focus_service import resolve_learning_focus


async def _resolve_task_coach_route(
    db: AsyncSession,
    user_id: int,
    *,
    goal_id: int | None,
    task_title: str,
) -> tuple[str, int | None]:
    """Resolve the best Coach conversation route to continue studying a task."""
    from app.models.chat import ChatConversation, ChatMessage, ChatProjectMaterial
    from app.models.goal import Goal
    from app.services.learning_handoff_service import handoff_material_ids

    msg_activity = (
        select(
            ChatMessage.conversation_id.label("cid"),
            func.max(ChatMessage.created_at).label("last_msg_at"),
        )
        .group_by(ChatMessage.conversation_id)
        .subquery()
    )

    material_ids: list[int] = []
    if goal_id is not None:
        goal = await db.scalar(
            select(Goal).where(Goal.id == goal_id, Goal.user_id == user_id)
        )
        if goal is not None:
            try:
                material_ids = await handoff_material_ids(db, user_id, goal)
            except Exception:
                material_ids = [goal.material_id] if goal.material_id is not None else []

    if material_ids:
        proj_ids = list(
            (
                await db.scalars(
                    select(ChatProjectMaterial.project_id).where(
                        ChatProjectMaterial.material_id.in_(material_ids)
                    )
                )
            ).all()
        )
        match_conds = [ChatConversation.material_id.in_(material_ids)]
        if proj_ids:
            match_conds.append(ChatConversation.project_id.in_(proj_ids))
        matched_cid = await db.scalar(
            select(ChatConversation.id)
            .join(msg_activity, msg_activity.c.cid == ChatConversation.id)
            .where(
                ChatConversation.user_id == user_id,
                ChatConversation.is_archived.is_(False),
                or_(*match_conds),
            )
            .order_by(msg_activity.c.last_msg_at.desc(), ChatConversation.id.desc())
            .limit(1)
        )
        if matched_cid is not None:
            return f"/conversations/{int(matched_cid)}", int(matched_cid)

    # Check recent non-archived conversations with messages: match title keywords first,
    # otherwise fall back to the learner's latest active Coach conversation.
    recent_rows = (
        await db.execute(
            select(ChatConversation.id, ChatConversation.title)
            .join(msg_activity, msg_activity.c.cid == ChatConversation.id)
            .where(
                ChatConversation.user_id == user_id,
                ChatConversation.is_archived.is_(False),
            )
            .order_by(msg_activity.c.last_msg_at.desc(), ChatConversation.id.desc())
            .limit(12)
        )
    ).all()
    if recent_rows:
        tokens = [
            tok.lower()
            for tok in re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", task_title or "", re.I)
            if tok not in {"完成", "学习", "任务", "继续", "章节"}
        ]
        if tokens:
            for cid, ctitle in recent_rows:
                low = (ctitle or "").lower()
                if any(tok in low for tok in tokens):
                    return f"/conversations/{int(cid)}", int(cid)
        if not material_ids:
            latest_cid = int(recent_rows[0][0])
            return f"/conversations/{latest_cid}", latest_cid

    prompt = f"继续学习任务「{task_title}」" if task_title else "继续今天的学习任务"
    return f"/?ask={quote(prompt)}", None


async def resolve_today_primary_action(
    db: AsyncSession, user_id: int, *, now: datetime | None = None,
    available_minutes: int | None = None, exclude_action_id: str | None = None,
    skip_review_today: bool = False, goal_id: int | None = None,
) -> dict[str, Any]:
    if available_minutes is not None and not 0 <= available_minutes <= 1440:
        raise ValueError("available_minutes 必须在 0 到 1440 之间")
    excluded = (exclude_action_id or "").strip() or None
    if excluded and not re.fullmatch(r"(action|micro)-[0-9a-f]{20}", excluded):
        raise ValueError("exclude_action_id 格式无效")
    result = await resolve_learning_focus(
        db, user_id, goal_id=goal_id, now=now, action_only=True, explicit_minutes=available_minutes,
        skip_review_today=skip_review_today, excluded_action_ids=(excluded,) if excluded else (),
    )
    decision = result["_decision"]
    payload = project_today_primary_action(decision, counts=result["counts"])
    action = payload["primary_action"]
    # v1 clients and launch receipts use the domain kind as the reason code.
    action["meta"]["reason_code"] = decision.primary.kind
    if decision.primary.is_micro:
        action["kind"] = "continue_chapter"
    if result["primary_focus"].get("review_group"):
        action["meta"]["review_group"] = result["primary_focus"]["review_group"]
        action["badge"] = result["primary_focus"]["evidence_label"]
    # For routine study tasks ("继续学习"), take the learner back into the main Coach
    # conversation while keeping the standalone practice/submission form one click away.
    if (
        decision.primary.kind in ("continue_task", "prepare_task")
        and isinstance(action.get("route"), str)
        and action["route"].startswith("/practice/")
    ):
        practice_route = action["route"]
        coach_route, conv_id = await _resolve_task_coach_route(
            db,
            user_id,
            goal_id=decision.primary.goal_id,
            task_title=decision.primary.title,
        )
        action["meta"]["practice_route"] = practice_route
        if conv_id is not None:
            action["meta"]["conversation_id"] = conv_id
        action["route"] = coach_route
    brief = result["rolling_brief"]
    fallback = bool(excluded and decision.action_id == excluded)
    note = "当前没有其他合适的替代学习项，仍保留原推荐；原项目未被永久跳过。" if fallback else ""
    parts = []
    if available_minutes is not None:
        parts.append(f"本次限时 {available_minutes} 分钟")
    if skip_review_today:
        parts.append("今日暂不主动复习")
    if excluded:
        parts.append("暂无其他替代项，已保留原推荐" if fallback else "本轮已换一个（原项保留）")
    if goal_id is not None:
        parts.append(f"已限定目标 #{goal_id}")
    summary = " · ".join(parts)
    return {
        **payload,
        "reason": decision.reason + (f"（{note or summary}）" if parts else ""),
        "evidence": {
            "primary_kind": decision.primary.kind, "priority_tier": decision.primary.priority_tier,
            "evidence_label": action["badge"], "rolling_brief_focus": brief["focus"],
            "estimated_minutes": action["estimated_minutes"], "active_directives": result["active_directives"],
            "excluded_reasons": result["excluded_reasons"],
        },
        "rolling_brief": brief,
        "adjustment_applied": {
            "adjusted": bool(parts), "scope": "today" if skip_review_today else "turn" if parts else "default",
            "available_minutes": available_minutes, "excluded_action_id": excluded,
            "skip_review_today": skip_review_today, "goal_id": goal_id,
            "fallback_to_original": fallback, "fallback_note": note, "summary": summary,
        },
    }
