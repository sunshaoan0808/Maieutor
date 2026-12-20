"""Chat agent tools for read-only learning context lookup."""
from __future__ import annotations

import json

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import selectinload

from app.agents.base import AgentRunContext, AgentResult, BaseAgent
from app.models.goal import Goal, Task
from app.models.material import Material
from app.models.memory import UserMemory
from app.models.question import Question, WrongQuestion
from app.services.behavior_evidence_service import get_behavior_evidence
from app.services.note_retriever import NoteRetriever
from app.services.retrieval_router import RetrievalRouter
from app.utils.utc import utc_now_db, utc_today

CONFIRMED_REVIEW_STATUS = "confirmed"


class ChatAgent(BaseAgent):
    name = "chat"
    display_name = "ChatAgent"
    description = "为对话提供受控 tool-calling 查询笔记、资料和错题"

    async def run(self, ctx: AgentRunContext) -> AgentResult:
        tool = str(ctx.payload.get("tool") or ctx.task or "").strip()
        query = str(ctx.payload.get("query") or "").strip()
        limit = int(ctx.payload.get("limit") or 5)
        data = await self.call_tool(ctx, tool=tool, query=query, limit=limit)
        return AgentResult(
            agent=self.name,
            task=tool or "tool_call",
            status="completed",
            summary=f"工具 {tool or 'unknown'} 返回 {len(data.get('items', []))} 条结果。",
            actions=[],
            data=data,
        )

    async def call_tool(self, ctx: AgentRunContext, tool: str, query: str, limit: int = 5) -> dict:
        limit = max(1, min(10, int(limit or 5)))
        if tool == "search_notes":
            return await self._search_notes(ctx, query, limit)
        if tool == "search_materials":
            return await self._search_materials(ctx, query, limit)
        if tool == "search_wrong_questions":
            return await self._search_wrong_questions(ctx, query, limit)
        if tool == "search_memories":
            return await self._search_memories(ctx, query, limit)
        if tool == "search_concepts":
            return await self._search_concepts(ctx, query, limit)
        if tool == "search_learner_state":
            return await self._search_learner_state(ctx, query, limit)
        if tool == "get_profile":
            return await self._get_profile(ctx)
        if tool == "get_agent_learning_profile":
            return await self._get_agent_learning_profile(ctx)
        if tool == "get_today_tasks":
            return await self._get_today_tasks(ctx, limit)
        if tool == "get_recent_feedback":
            return await self._get_recent_feedback(ctx, limit)
        return {"tool": tool, "items": [], "error": "unsupported_tool"}

    async def _router_search(
        self,
        ctx: AgentRunContext,
        query: str,
        limit: int,
        *,
        tool: str,
        source_type: str,
        route: str,
    ) -> dict:
        response = await RetrievalRouter(ctx.db).search_with_diagnostics(
            query,
            user_id=ctx.user_id,
            source_types=(source_type,),
            top_k=limit,
            project_id=ctx.payload.get('project_id') if source_type in ('material', 'note') else None,
            material_ids=ctx.payload.get('material_ids') if source_type in ('material', 'note') else None,
        )
        hits = response.hits
        if not hits and source_type in response.diagnostics.degraded_sources:
            return {"tool": tool, "query": query, "items": [], "status": "failed", "error": "retrieval_unavailable"}
        items = []
        for hit in hits:
            item = hit.to_dict()
            item.update(
                {
                    "id": hit.source_id,
                    "title": hit.title,
                    "content_preview": hit.excerpt[:240],
                    "route": route,
                }
            )
            if source_type == "memory":
                item.update(
                    {
                        "key": hit.title,
                        "value_preview": hit.excerpt[:240],
                        "locked": hit.metadata.get("locked"),
                        "memory_key": hit.title,
                        "memory_value": hit.excerpt,
                        "category": hit.metadata.get("category"),
                        "confidence": hit.metadata.get("confidence"),
                        "is_locked": hit.metadata.get("locked"),
                        "review_status": hit.metadata.get("review_status"),
                    }
                )
            items.append(item)
        result = {"tool": tool, "query": query, "items": items}
        if source_type in response.diagnostics.degraded_sources:
            result["degraded"] = True
            result["retrieval_mode"] = response.diagnostics.fallback_sources.get(source_type)
        return result

    async def _search_notes(self, ctx: AgentRunContext, query: str, limit: int) -> dict:
        return await self._router_search(
            ctx, query, limit, tool="search_notes", source_type="note", route="/notes"
        )

    async def _search_materials(self, ctx: AgentRunContext, query: str, limit: int) -> dict:
        return await self._router_search(
            ctx, query, limit, tool="search_materials", source_type="material", route="/materials"
        )

    async def _search_wrong_questions(self, ctx: AgentRunContext, query: str, limit: int) -> dict:
        from app.services.wrong_question_detail import build_wrong_question_details

        stmt = select(WrongQuestion, Question).join(
            Question, Question.id == WrongQuestion.question_id
        ).where(
            WrongQuestion.user_id == ctx.user_id, Question.user_id == ctx.user_id
        )
        tokens = [token for token in (query or "").lower().split() if token][:12]
        if tokens:
            searchable = func.lower(
                func.coalesce(Question.content, "") + " " +
                func.coalesce(WrongQuestion.knowledge_point, "") + " " +
                func.coalesce(Question.explanation, "")
            )
            conditions = [searchable.contains(token, autoescape=True) for token in tokens]
            score = case((conditions[0], 1), else_=0)
            for condition in conditions[1:]:
                score = score + case((condition, 1), else_=0)
            stmt = stmt.where(or_(*conditions)).order_by(
                score.desc(), WrongQuestion.id.desc()
            )
        else:
            stmt = stmt.order_by(WrongQuestion.last_wrong_at.desc(), WrongQuestion.id.desc())
        records = (await ctx.db.execute(stmt.limit(limit))).all()
        items = await build_wrong_question_details(ctx.db, ctx.user_id, records)
        for item in items:
            item.update(
                {
                    "content_preview": item["question"][:240],
                    "route": "/wrong-questions",
                }
            )
        return {"tool": "search_wrong_questions", "query": query, "items": items}

    async def _search_memories(self, ctx: AgentRunContext, query: str, limit: int) -> dict:
        return await self._router_search(
            ctx, query, limit, tool="search_memories", source_type="memory", route="/agent"
        )

    async def _search_concepts(self, ctx: AgentRunContext, query: str, limit: int) -> dict:
        return await self._router_search(
            ctx, query, limit, tool="search_concepts", source_type="concept", route="/graph"
        )

    async def _search_learner_state(self, ctx: AgentRunContext, query: str, limit: int) -> dict:
        return await self._router_search(
            ctx,
            query,
            limit,
            tool="search_learner_state",
            source_type="learner_state",
            route="/agent",
        )

    async def _get_profile(self, ctx: AgentRunContext) -> dict:
        report = await get_behavior_evidence(ctx.db, ctx.user_id)
        return {
            "tool": "get_profile",
            "profile": report.model_dump(exclude={"records"}) if report.records else None,
            "evidence_summary": report.model_dump(exclude={"records", "daily"}) if not report.records else None,
            "interpretation": "仅为当前记录的描述性观察；缺失不是零，时段数量不代表效率，不据此推断人格、情绪或掌握度。",
        }

    async def _get_agent_learning_profile(self, ctx: AgentRunContext) -> dict:
        result = await ctx.db.execute(
            select(UserMemory).where(
                UserMemory.user_id == ctx.user_id,
                UserMemory.memory_key == "agent_learning_profile",
                UserMemory.status == "active",
                UserMemory.review_status == CONFIRMED_REVIEW_STATUS,
                or_(UserMemory.expires_at.is_(None), UserMemory.expires_at > utc_now_db()),
            )
        )
        item = result.scalar_one_or_none()
        data = None
        if item:
            try:
                data = json.loads(item.memory_value or "{}")
            except Exception:
                data = {"raw": item.memory_value}
        return {"tool": "get_agent_learning_profile", "profile": data}

    async def _get_recent_feedback(self, ctx: AgentRunContext, limit: int) -> dict:
        result = await ctx.db.execute(
            select(UserMemory)
            .where(
                UserMemory.user_id == ctx.user_id,
                UserMemory.status == "active",
                UserMemory.review_status == CONFIRMED_REVIEW_STATUS,
                or_(UserMemory.expires_at.is_(None), UserMemory.expires_at > utc_now_db()),
                UserMemory.category == "agent_feedback",
            )
            .order_by(UserMemory.last_seen_at.desc(), UserMemory.id.desc())
            .limit(limit)
        )
        items = []
        for row in result.scalars().all():
            try:
                data = json.loads(row.memory_value or "{}")
            except Exception:
                data = {"raw": row.memory_value}
            items.append({
                "id": row.id,
                "action_id": data.get("action_id"),
                "action_type": data.get("action_type"),
                "outcome": data.get("outcome"),
                "reason_code": data.get("reason_code"),
                "notes": data.get("notes"),
                "recorded_at": data.get("recorded_at"),
            })
        return {"tool": "get_recent_feedback", "items": items}

    async def _get_today_tasks(self, ctx: AgentRunContext, limit: int) -> dict:
        today = utc_today()
        result = await ctx.db.execute(
            select(Task)
            .join(Goal, Task.goal_id == Goal.id)
            .where(Goal.user_id == ctx.user_id, Task.planned_date == today)
            .order_by(Task.status.asc(), Task.id.desc())
            .limit(limit)
        )
        return {"tool": "get_today_tasks", "date": today.isoformat(), "items": [
            {"id": task.id, "goal_id": task.goal_id, "title": task.title, "status": task.status, "task_type": task.task_type, "route": "/goals"}
            for task in result.scalars().all()
        ]}
