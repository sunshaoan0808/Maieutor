"""High-value learning-priority Coach skill."""
from __future__ import annotations

from app.services.coach_skills.base import CoachSkill, CoachSkillContext, CoachSkillResult, explain_with_context, trim_text


_LABELS = {
    "knowledge_bridge": ("联结两个想法", None),
    "stuck_micro_probe": ("试一道微题", None),
    "momentum_spark": ("换个角度想想", None),
    "review_due": ("开始复习", "/review"),
    "prerequisite_gap": ("查看并补弱", None),
    "targeted_practice": ("查看易错点", None),
    "retrieval_practice": ("查看证据并回忆", None),
}


class LearningPrioritySkill(CoachSkill):
    id = "learning_priority"
    display_name = "认知补弱建议"
    description = "发现高遗忘风险、前置缺口、重复错误或证据不足时，只给出一个可执行学习下一步。"
    trigger_event_types = {"learning.priority_detected"}
    required_context = {"learning", "review"}
    tone_rules = ["先说明为什么值得现在处理", "只给一个最小行动", "不制造紧迫感"]
    safety_rules = ["不自动修改掌握度", "不自动完成复习", "不把间接信号当作已掌握证据"]

    async def generate(self, ctx: CoachSkillContext) -> CoachSkillResult:
        payload = ctx.event.get("payload") or {}
        task_type = str(payload.get("task_type") or "")
        concept_id = int(payload.get("concept_id") or 0)
        concept_name = trim_text(payload.get("concept_name") or "这个知识点", 40) or "这个知识点"
        blocked_name = trim_text(payload.get("blocked_concept_name") or "", 40)
        reason = trim_text(payload.get("reason") or "当前学习证据显示这个知识点值得优先处理。", 260)
        action = trim_text(payload.get("suggested_action") or "先做一次无提示回忆，再根据结果决定是否补学。", 180)
        score = float(payload.get("score") or 0.0)
        forgetting_risk = float(payload.get("forgetting_risk") or 0.0)
        confidence = float(payload.get("confidence") or 0.0)

        if task_type == "knowledge_bridge":
            title = f"「{concept_name}」的一个联结"
            linked = trim_text(payload.get("linked_concept_name") or "之前学过的想法", 40)
            reason = f"最近在学的「{concept_name}」与「{linked}」有一条已确认的关联。"
            action = "如果用同一个例子解释它们，哪里相似、哪里不同？"
        elif task_type == "stuck_micro_probe":
            title = f"换个角度理解「{concept_name}」"
            gap = trim_text(payload.get("gap_excerpt") or "上次的错因", 100)
            reason = f"上次「{concept_name}」的反馈提到：{gap}。"
            action = "只换一个边界条件，你觉得答案会怎样变化？"
        elif task_type == "momentum_spark":
            title = f"沿着「{concept_name}」再想一步"
            reason = f"最近「{concept_name}」的评估取得了{payload.get('score_achieved')}分。"
            action = "如果换一个使用场景，这个想法还能成立吗？"
        elif task_type == "review_due":
            title = f"该复习「{concept_name}」了"
        elif task_type == "prerequisite_gap":
            title = f"先补「{concept_name}」"
        elif task_type == "targeted_practice":
            title = f"修正「{concept_name}」的易错点"
        elif task_type == "retrieval_practice":
            title = f"验证「{concept_name}」是否真的掌握"
        else:
            title = f"优先处理「{concept_name}」"

        label, fixed_route = _LABELS.get(task_type, ("查看学习证据", None))
        route = fixed_route or (
            f"/mastery?view=concepts&concept={concept_id}&practice={task_type}&coach_concept={concept_id}"
            if concept_id > 0 else "/mastery"
        )
        body = f"{reason} {action}".strip()
        signals = [
            f"recommendation_type={task_type or 'unknown'}",
            f"priority_score={score:.3f}",
        ]
        if forgetting_risk > 0:
            signals.append(f"forgetting_risk={forgetting_risk:.3f}")
        if confidence > 0:
            signals.append(f"confidence={confidence:.3f}")
        if blocked_name:
            signals.append(f"blocked_concept={blocked_name}")

        explainability = explain_with_context(
            ctx,
            "基于学习者模型的可解释推荐，并通过主动触达门槛后才生成。",
            signals,
        )
        explainability["learning_recommendation"] = {
            "task_type": task_type,
            "concept_id": concept_id or None,
            "concept_name": concept_name,
            "linked_concept_name": payload.get("linked_concept_name"),
            "gap_excerpt": payload.get("gap_excerpt"),
            "score_achieved": payload.get("score_achieved"),
            "score": round(score, 4),
            "score_components": payload.get("score_components") or {},
            "mastery_estimate": payload.get("mastery_estimate"),
            "confidence": payload.get("confidence"),
            "forgetting_risk": payload.get("forgetting_risk"),
            "blocked_concept_id": payload.get("blocked_concept_id"),
            "blocked_concept_name": payload.get("blocked_concept_name"),
            "goal_id": payload.get("goal_id"),
            "goal_title": payload.get("goal_title"),
            "evidence_ids": list(payload.get("evidence_ids") or [])[:5],
            "model_version": payload.get("recommendation_model_version"),
        }
        explainability["sources"] = payload.get("source_items") or (
            [{"type": "concept", "id": concept_id, "title": concept_name,
              "route": f"/mastery?view=concepts&concept={concept_id}"}] if concept_id else [])

        return CoachSkillResult(
            title=title,
            body=body,
            suggested_action={
                "type": "open_route",
                "label": label,
                "route": route,
                "concept_id": concept_id or None,
                "task_type": task_type or None,
            },
            route=route,
            explainability=explainability,
        )
