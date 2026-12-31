"""Pure helper functions and constants for learning router.

This module contains pure functions and constants extracted from learning.py
that don't depend on FastAPI routing, AsyncSession, or other I/O operations.
"""
import json
import re
from typing import Any, Dict, List

from app.models.material import Material


def _heuristic_profile(material: Material) -> Dict[str, Any]:
    """Heuristically classify a material as textbook or not."""
    title = (material.title or "").lower()
    content = (material.content or "")
    hit_words = ["教材", "课本", "chapter", "章节", "习题", "例题", "高等数学", "微积分"]
    score = 0.0
    for w in hit_words:
        if w in title or w in content[:2000].lower():
            score += 0.1
    score = max(0.0, min(0.95, score))
    is_textbook = score >= 0.35

    return {
        "is_textbook": is_textbook,
        "confidence": round(score, 2),
        "chapters": [],
    }


def _safe_parse_json_list(raw: str) -> List[dict]:
    """Safely parse a JSON list from AI output, handling markdown code fences."""
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text, flags=re.IGNORECASE).strip()
        if text.endswith("```"):
            text = text[:-3].strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and isinstance(obj.get("chapters"), list):
            return obj.get("chapters")
        if isinstance(obj, list):
            return obj
    except Exception:
        return []
    return []


def _fallback_eval(output_text: str) -> dict:
    """Fallback evaluation when AI assessment fails."""
    length = len((output_text or "").strip())
    score = 35
    if length > 120:
        score += 20
    if length > 300:
        score += 20
    if re.search(r"\n\s*[-*]\s+", output_text or ""):
        score += 10
    if re.search(r"(总结|因此|所以|结论)", output_text or ""):
        score += 10
    score = max(0, min(100, score))
    verdict = "通过" if score >= 80 else ("接近通过" if score >= 65 else "需改进")
    return {
        "score": score,
        "strengths": ["内容基本完整" if length > 120 else "已经开始输出"],
        "gaps": ["结构还可更清晰", "建议补充关键术语和例子"] if score < 80 else ["可补充更多案例增强说服力"],
        "next_actions": ["按小标题重写一版", "补充1-2个具体例子", "对照资料修正术语"],
        "verdict": verdict,
    }


def _build_today_mission(
    *,
    due_reviews: list,
    pending_today: list,
    today_pomodoros: list,
    today_minutes: int,
    completed_today_count: int,
) -> dict[str, Any]:
    """Pick one concrete next action so weak learners do not have to triage modules."""
    if due_reviews:
        count = min(len(due_reviews), 3)
        return {
            "kind": "review",
            "title": f"先清理 {count} 条到期复习",
            "reason": "到期复习会快速贬值，先做主动回忆，比继续刷新页面更有效。",
            "cta": "开始复习",
            "route": "/review",
            "estimated_minutes": 10 if count == 1 else 15,
            "active_recall_prompt": "先别看答案，用 30 秒说出你还记得什么；说不出来也算有效暴露薄弱点。",
        }
    if pending_today:
        task = pending_today[0]
        return {
            "kind": "task",
            "title": task.title,
            "reason": "今天只先推进一个任务，完成后再决定要不要继续。",
            "cta": "开始任务",
            "route": "/goals",
            "estimated_minutes": 25,
            "active_recall_prompt": "开始前先写一句：这个任务完成后，我应该能讲清楚什么？",
        }
    if not today_pomodoros:
        return {
            "kind": "focus",
            "title": "先做 10 分钟启动专注",
            "reason": "没有任务也先启动，弱自控场景下，开始比规划更重要。",
            "cta": "打开番茄钟",
            "route": "/pomodoro",
            "estimated_minutes": 10,
            "active_recall_prompt": "只选一个最小动作：读一页、整理一道错题，或复述一个概念。",
        }
    if completed_today_count > 0 or today_minutes > 0:
        return {
            "kind": "reflection",
            "title": "用 5 分钟写今天的费曼复盘",
            "reason": "今天已经有学习行为了，收尾时把知识讲成自己的话，明天才接得上。",
            "cta": "写复盘",
            "route": "/plans",
            "estimated_minutes": 5,
            "active_recall_prompt": "用 3 句话回答：我今天懂了什么？哪里还讲不顺？明天补哪一个缺口？",
        }
    return {
        "kind": "setup",
        "title": "先导入一份资料或 Demo",
        "reason": "还没有可执行的学习对象，先给系统一个材料，它才能生成任务和复习闭环。",
        "cta": "回到学习助手",
        "route": "/",
        "estimated_minutes": 3,
        "active_recall_prompt": "选择一份真正要学的资料，不要先配置系统。",
    }


def _weighted_progress(metrics: list[tuple[float | None, float]]) -> float | None:
    """Calculate weighted progress from metrics with weights.

    Missing evidence must not silently turn another score into the entire result.
    """
    # Missing evidence must not silently turn another score into the entire result.
    active = [(value, weight) for value, weight in metrics if weight > 0]
    if not active or any(value is None for value, _ in active):
        return None
    total = sum(weight for _, weight in active)
    return round(sum(value * (weight / total) for value, weight in active), 1)