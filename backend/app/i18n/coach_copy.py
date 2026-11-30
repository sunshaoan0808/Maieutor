"""Translate rule-generated Coach skills by stable IDs without touching the action contract."""
from __future__ import annotations

from typing import Any
import re

from app.i18n import normalize_locale

ACTION_LABELS = {
    "开始复习": "Start review", "做1条复习": "Review one item", "先做1条复习": "Review one item",
    "查看草案": "View draft", "去写复盘": "Write reflection", "开12分钟": "Start 12 min",
    "10分钟开头": "Start 10 min", "10分钟开始": "Start 10 min", "10分钟启动": "Start 10 min",
    "打开番茄钟": "Open focus timer", "5分钟重启": "Restart for 5 min",
    "联系现实支持": "Contact real-world support",
    "查看并补弱": "Review weak prerequisites", "查看易错点": "Review mistakes",
    "查看证据并回忆": "Review evidence", "查看学习证据": "View learning evidence",
    "先降难度": "Make it easier", "先保证安全": "Prioritize safety",
    "做1句反思": "Reflect in one sentence", "生成最小计划": "Create a small plan",
    "清理最旧的3条到期复习": "Review the three oldest items",
    "10分钟启动：写下今天要学的一个知识点": "Start with one idea for today",
    "先做最小一步": "Take one small step", "先清3条复习": "Review three items",
    "用短专注重启": "Restart with a short focus block", "只做下一步": "Take the next step",
}


_DRAFT_TITLES = {
    "清理最旧的3条到期复习": "Review the three oldest due items",
    "10分钟启动：写下今天要学的一个知识点": "Begin with one concept to study today (10 min)",
}


def localize_coach_draft(skill_id: str, draft: dict[str, Any] | None, locale: str) -> dict[str, Any] | None:
    """Localize system-supplied draft task titles, not the user's existing tasks."""
    if skill_id != 'planning_rescue' or normalize_locale(locale) != 'en-US' or not isinstance(draft, dict):
        return draft
    items = draft.get('items')
    if not isinstance(items, list):
        return draft
    translated = []
    for item in items:
        if not isinstance(item, dict):
            translated.append(item)
            continue
        name = str(item.get('title') or '')
        system_title = _DRAFT_TITLES.get(name)
        if system_title is not None and (item.get('task_type') == 'review' or name.startswith('10分钟启动：')):
            translated.append({**item, 'title': system_title})
        else:
            translated.append(dict(item))
    return {**draft, 'items': translated}


def localize_coach_result(skill_id: str, result: Any, locale: str) -> tuple[str, str, dict[str, Any]]:
    """Render English text, keep user evidence and side-effect-confirmation rules."""
    action = dict(result.suggested_action or {})
    if normalize_locale(locale) != "en-US":
        return result.title, result.body, action

    if isinstance(action.get("label"), str):
        action["label"] = ACTION_LABELS.get(action["label"], action["label"])

    route = action.get("route")
    action_type = action.get("type")
    minutes = int(action.get("minutes") or 10)
    quoted = re.search(r'「([^」]{1,120})」', str(result.body or ''))
    user_task = quoted.group(1) if quoted else None
    title: str
    body: str

    if skill_id == "learning_priority":
        recommendation = (result.explainability or {}).get("learning_recommendation") or {}
        name = str(recommendation.get("concept_name") or "this concept")
        category = str(recommendation.get("task_type") or "")
        if category in {"knowledge_bridge", "stuck_micro_probe", "momentum_spark"}:
            action["label"] = {
                "knowledge_bridge": "Connect the ideas",
                "stuck_micro_probe": "Try a tiny question",
                "momentum_spark": "Explore another angle",
            }[category]
        title = {
            "review_due": f"Time to review {name}",
            "prerequisite_gap": f"Strengthen {name} first",
            "targeted_practice": f"Fix common mistakes in {name}",
            "knowledge_bridge": f"Connect an idea with {name}",
            "stuck_micro_probe": f"Try a tiny question about {name}",
            "momentum_spark": f"Take {name} one step further",
            "retrieval_practice": f"Check your understanding of {name}",
        }.get(category, f"Prioritize {name}")
        # The recommendation producer already generates English if the account
        # uses en-US. If legacy queued copy is Chinese, use a faithful generic
        # description rather than allowing mixed-language system wording.
        body = str(result.body or "")
        if category == "knowledge_bridge":
            linked = str(recommendation.get("linked_concept_name") or "an earlier idea")
            body = f"{name} has a confirmed connection with {linked}. Where do they agree, and where do they differ?"
        elif category == "stuck_micro_probe":
            gap = str(recommendation.get("gap_excerpt") or "a specific gap")[:100]
            body = f"Feedback on {name} mentioned: {gap}. What changes if you adjust just one boundary condition?"
        elif category == "momentum_spark":
            score = recommendation.get("score_achieved")
            body = f"You recently scored {score} on {name}. Would the idea still work in a different setting?"
        # Chinese concept names are user-authored evidence and must not cause
        # an already-English explanation to be replaced with a generic one.
        legacy_phrases = ('的复习已到期', '遗忘风险已达到', '掌握度仅', '过去 7 天内', '用 3 到 5 分钟')
        if any(phrase in body for phrase in legacy_phrases):
            body = f"Learning evidence suggests {name} needs attention. Start with one small practice step."
    elif skill_id == "review_debt_rescue":
        title = "Review the oldest three items"
        signals = (result.explainability or {}).get("signals") or []
        count = next((int(x.split("=", 1)[1]) for x in signals
                      if isinstance(x, str) and x.startswith("due_review_count=") and x.split("=", 1)[1].isdigit()), None)
        body = f"You have {count} due reviews. Start with the oldest three; reduce the backlog gradually." if count is not None else (
            "Start with the three oldest due reviews. You do not need to finish the whole backlog."
        )
    elif skill_id == "minimum_next_step":
        title = "Take just the next step"
        body = (
            "Open Review and complete the oldest due item. Leave the rest for later."
            if route == "/review" else
            (f"Start “{user_task}” with a 10-minute focus block. Reassess after you finish."
             if user_task else "Begin with a single 10-minute focus block. Reassess after you finish.")
        )
    elif skill_id == "restart_after_interruption":
        title = "Restart with a short focus block"
        body = (f"After the interruption, restart “{user_task}” with a 12-minute focus block."
                if user_task else "After an interruption, try one 12-minute focus block to regain momentum, without rushing to catch up.")
    elif skill_id == "low_motivation":
        title = "Start with one small step"
        body = (
            "If starting feels hard, try just one due review and stop if needed."
            if route == "/review" else
            (f"Try “{user_task}” for just 10 minutes. The goal is simply to begin."
             if user_task else "Lower the bar to a 10-minute task. The goal is simply to begin.")
        )
    elif skill_id == "planning_rescue":
        title = "Make a minimal plan"
        body = "Your coach prepared a draft with at most two steps. Review and confirm before adding anything to your daily plan."
    elif skill_id == "reflection_prompt":
        title = "Reflect in one sentence"
        body = (f"After “{user_task}”, write one sentence about the part you found hardest."
                if user_task else "After finishing a session, write one sentence about the part you found hardest.")
    elif skill_id == "frustration_support":
        if action_type == "ask_support":
            title = "Prioritize your safety"
            body = ("This needs real-world support, not another study task. "
                    "Please contact someone you trust or a local emergency support service.")
        else:
            title = "Make the next step easier"
            body = (
                "If the frustration is high, do one small review to rebuild momentum."
                if route == "/review" else
                (f"Try a {minutes}-minute restart for “{user_task}”." if user_task
                 else f"Try a {minutes}-minute restart. Your task can be smaller.")
            )
    else:
        # Unknown/new plugin skill: never invent a translated meaning; preserve
        # its original copy until it has an explicit English rendering.
        return result.title, result.body, action

    # Include verbatim user-authored excerpts with a clear attribution, rather
    # than silently dropping evidence during localization.
    quote = (result.explainability or {}).get("note_quote") or {}
    excerpt = str(quote.get("excerpt") or "").strip() if isinstance(quote, dict) else ""
    if excerpt:
        body += "\n\nFrom your note: " + excerpt[:240]

    return title[:80], body[:500], action
